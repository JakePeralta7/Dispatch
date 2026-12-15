#!/usr/bin/env node
/**
 * Fails when the entry (main) chunk grows past its budget, so code-splitting
 * cannot silently regress. Run `pnpm build` first, then `pnpm check:bundle`.
 * The budget is the measured post-split main chunk (685.95 kB, 2026-12-15)
 * plus ~15% headroom (685.95 * 1.15 = 788.84, rounded up to the nearest
 * 5 kB per the Gateway convention = 790 kB). Re-measured 2026-12-15 after
 * the T54 RHF pilot was lazy-split (fix round: the subtask form's
 * react-hook-form+zod chunk, 125.29 kB, loads on drawer open behind a
 * static shell fallback in the entry chunk): entry 690.72 kB * 1.15 =
 * 794.33, rounded up to the nearest 5 kB = 795 kB; override with
 * MAIN_CHUNK_BUDGET_KB when deliberately re-baselining.
 */
import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const webRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const distDir = join(webRoot, 'dist');
const indexHtml = join(distDir, 'index.html');
const budgetRaw = process.env.MAIN_CHUNK_BUDGET_KB;
const budgetKb = budgetRaw ? Number(budgetRaw) : 795;
if (!Number.isFinite(budgetKb) || budgetKb <= 0) {
  console.error(
    `Bundle check failed: MAIN_CHUNK_BUDGET_KB must be a positive number, got ${JSON.stringify(budgetRaw)}.`,
  );
  process.exit(1);
}

if (!existsSync(indexHtml)) {
  console.error('Bundle check failed: dist/index.html not found. Run `pnpm build` first.');
  process.exit(1);
}

const html = readFileSync(indexHtml, 'utf8');
const scriptTags = html.match(/<script[^>]*>/g) ?? [];
const entryTag = scriptTags.find((tag) => tag.includes('type="module"') && tag.includes('.js'));
const src = entryTag?.match(/src="([^"]+)"/)?.[1];

if (!src) {
  console.error('Bundle check failed: no module entry script found in dist/index.html.');
  process.exit(1);
}

// Dispatch builds with base "/", so the entry src is "/assets/..." while
// the file on disk is dist/assets/...; strip only the leading slash
// (Gateway form; Plogger additionally strips its "/ui/" base prefix).
const entryPath = join(distDir, src.replace(/^\//, ''));
if (!existsSync(entryPath)) {
  console.error(`Bundle check failed: entry chunk ${src} does not exist on disk.`);
  process.exit(1);
}

const sizeKb = statSync(entryPath).size / 1000;
console.log(`Main chunk ${src}: ${sizeKb.toFixed(2)} kB (budget ${budgetKb} kB).`);
if (sizeKb > budgetKb) {
  console.error(
    `Bundle check failed: main chunk ${sizeKb.toFixed(2)} kB exceeds budget ${budgetKb} kB. ` +
      'Code-split heavy sections (see the React.lazy editor seam in src/components/RichTextEditor.tsx) or re-baseline deliberately.',
  );
  process.exit(1);
}
