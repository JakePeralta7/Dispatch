#!/usr/bin/env node
/**
 * Start the real Dispatch backend for the Playwright critical-journey E2E.
 *
 * Playwright's webServer runs this script before the `real` project. It
 * validates the isolated E2E database, starts `python -m app` from the repo
 * root `uv` project (which runs migrations and mounts the built `web/dist`),
 * captures the per-boot first-run setup token into a gitignored state file,
 * and shuts the backend down with the test runner. The setup token and the
 * database URL are never printed.
 */
import { spawn } from 'node:child_process';
import { accessSync, constants, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const webDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = resolve(webDir, '..');
const port = process.env.DISPATCH_E2E_PORT?.trim() || '5318';
const databaseUrl = process.env.DISPATCH_E2E_DATABASE_URL?.trim() || '';
const tokenPath =
  process.env.DISPATCH_E2E_SETUP_TOKEN_FILE?.trim() ||
  join(webDir, 'test-results', 'e2e-state', 'setup-token');

function fail(message) {
  console.error(`[e2e-backend] ${message}`);
  process.exit(1);
}

if (!databaseUrl) {
  fail(
    'DISPATCH_E2E_DATABASE_URL is required and must point at a fresh PostgreSQL 19 database whose name ends in _test.',
  );
}
const databaseMatch = /^postgres(?:ql)?(?:\+[a-z0-9]+)?:\/\/[^/]+\/([^/?#]+)/i.exec(databaseUrl);
const databaseName = databaseMatch ? decodeURIComponent(databaseMatch[1]) : '';
if (!databaseName.endsWith('_test')) {
  fail(
    'DISPATCH_E2E_DATABASE_URL must point at a fresh database whose name ends in _test (never a shared or live database).',
  );
}

try {
  accessSync(join(webDir, 'dist', 'index.html'), constants.R_OK);
} catch {
  fail('web/dist/index.html is missing; run `pnpm build` before the real-backend E2E suite.');
}

rmSync(tokenPath, { force: true });
mkdirSync(dirname(tokenPath), { recursive: true });
const attachmentDir = mkdtempSync(join(tmpdir(), 'dispatch-e2e-attachments-'));

let setupToken = null;
let stopping = false;
let child = null;

function cleanup() {
  rmSync(attachmentDir, { recursive: true, force: true });
  rmSync(tokenPath, { force: true });
  if (child !== null && child.exitCode === null) {
    child.kill('SIGTERM');
  }
}

function forwardLine(line) {
  const tokenMatch = /setup_token=([A-Za-z0-9_-]+)/.exec(line);
  if (tokenMatch !== null && setupToken === null) {
    setupToken = tokenMatch[1];
    writeFileSync(tokenPath, `${setupToken}\n`, { mode: 0o600 });
    console.error('[e2e-backend] Captured the first-run setup token for the E2E journey');
  }
  const redacted = line.replace(/setup_token=\S+/g, 'setup_token=<redacted>');
  if (redacted.trim() !== '') {
    console.error(`[backend] ${redacted}`);
  }
}

function teeLines(stream) {
  let buffer = '';
  stream.setEncoding('utf8');
  stream.on('data', (chunk) => {
    buffer += chunk;
    let newline = buffer.indexOf('\n');
    while (newline !== -1) {
      forwardLine(buffer.slice(0, newline).replace(/\r$/, ''));
      buffer = buffer.slice(newline + 1);
      newline = buffer.indexOf('\n');
    }
  });
  stream.on('end', () => {
    if (buffer !== '') forwardLine(buffer);
  });
}

function shutdown(code = 0) {
  if (stopping) return;
  stopping = true;
  cleanup();
  // Give uvicorn a moment to exit cleanly, then reap it so no backend leaks
  // past Playwright's webServer teardown.
  const timer = setTimeout(() => {
    if (child !== null && child.exitCode === null) child.kill('SIGKILL');
    process.exit(code);
  }, 5_000);
  timer.unref();
}

process.on('SIGTERM', () => shutdown(0));
process.on('SIGINT', () => shutdown(0));

child = spawn('uv', ['run', '--project', repoRoot, 'python', '-m', 'app'], {
  cwd: webDir,
  env: {
    ...process.env,
    DATABASE_URL: databaseUrl,
    DISPATCH_BIND_HOST: '127.0.0.1',
    DISPATCH_BIND_PORT: port,
    DISPATCH_ATTACHMENT_DIR: attachmentDir,
    DISPATCH_WEBHOOKS_ENABLED: 'false',
  },
  stdio: ['ignore', 'pipe', 'pipe'],
});
child.on('error', (error) => {
  cleanup();
  console.error(`[e2e-backend] Could not start uv/python -m app: ${error.message}`);
  process.exit(1);
});
child.on('exit', (code) => {
  if (stopping) {
    process.exit(0);
  }
  cleanup();
  console.error(`[e2e-backend] Backend exited unexpectedly with code ${code ?? 'unknown'}`);
  process.exit(code && code > 0 ? code : 1);
});
teeLines(child.stdout);
teeLines(child.stderr);

function delay(milliseconds) {
  return new Promise((resolveDelay) => setTimeout(resolveDelay, milliseconds));
}

async function waitForReady() {
  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`backend exited before becoming ready (code ${child.exitCode})`);
    }
    try {
      const response = await fetch(`http://127.0.0.1:${port}/api/v1/healthz`, {
        signal: AbortSignal.timeout(2_000),
      });
      if (response.ok) return;
    } catch {
      // Server not listening yet; keep polling until the deadline.
    }
    await delay(250);
  }
  throw new Error('backend did not become ready within 120s');
}

try {
  await waitForReady();
  if (setupToken === null) {
    throw new Error(
      'the E2E database is not fresh: first-run setup is already complete, so no setup token was minted (use a fresh *_test database)',
    );
  }
} catch (error) {
  cleanup();
  console.error(`[e2e-backend] ${error.message}`);
  process.exit(1);
}
