#!/usr/bin/env node
/**
 * Installability check for the built web app (runs after `pnpm build`).
 *
 * Asserts the pieces a browser needs to offer "Install" and boot offline:
 * a valid manifest with 192/512/maskable icons whose PNG dimensions match
 * their declared sizes, the shell links in index.html, the service worker
 * and the offline fallback page. This is the repo's dependency-free PWA
 * check (Lighthouse is not part of the toolchain).
 *
 * Usage: pnpm check:pwa
 */
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

const webRoot = path.resolve(import.meta.dirname, '..');
const dist = path.join(webRoot, 'dist');
const problems = [];

function fail(message) {
  problems.push(message);
}

function readText(relative) {
  const file = path.join(dist, relative);
  if (!existsSync(file)) {
    fail(`missing ${relative} in dist/ (run pnpm build first)`);
    return '';
  }
  return readFileSync(file, 'utf8');
}

function pngSize(file) {
  const bytes = readFileSync(file);
  const signature = bytes.subarray(1, 4).toString('latin1');
  if (signature !== 'PNG') fail(`${file} is not a PNG`);
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
}

const rawManifest = readText('manifest.json');
let manifest = {};
if (rawManifest) {
  try {
    manifest = JSON.parse(rawManifest);
  } catch {
    fail('manifest.json is not valid JSON');
  }
}

const requiredStrings = ['name', 'short_name', 'start_url', 'scope', 'display'];
for (const field of requiredStrings) {
  if (typeof manifest[field] !== 'string' || manifest[field] === '') {
    fail(`manifest is missing ${field}`);
  }
}
for (const field of ['theme_color', 'background_color']) {
  if (!/^#[0-9a-f]{6}$/i.test(manifest[field] ?? ''))
    fail(`manifest ${field} must be a hex colour`);
}
if (manifest.display !== 'standalone') fail('manifest display must be standalone');
if (manifest.start_url !== '/' || manifest.scope !== '/') {
  fail('manifest start_url and scope must be /');
}

const icons = Array.isArray(manifest.icons) ? manifest.icons : [];
if (icons.length === 0) fail('manifest has no icons');
for (const icon of icons) {
  if (icon.type !== 'image/png') fail(`icon ${icon.src} must be a PNG`);
  const file = path.join(dist, String(icon.src ?? '').replace(/^\//, ''));
  if (!existsSync(file)) {
    fail(`icon ${icon.src} is not in dist/`);
    continue;
  }
  const [width, height] = String(icon.sizes ?? '')
    .split('x')
    .map(Number);
  const actual = pngSize(file);
  if (actual.width !== width || actual.height !== height) {
    fail(`icon ${icon.src} is ${actual.width}x${actual.height}, declared ${icon.sizes}`);
  }
}
for (const size of ['192x192', '512x512']) {
  if (!icons.some((icon) => icon.sizes === size && (!icon.purpose || icon.purpose === 'any'))) {
    fail(`manifest needs an any-purpose ${size} icon`);
  }
}
if (!icons.some((icon) => icon.purpose === 'maskable')) fail('manifest needs a maskable icon');

const html = readText('index.html');
if (!/rel="manifest"/.test(html)) fail('index.html does not link the manifest');
if (!/name="theme-color"/.test(html)) fail('index.html has no theme-color meta');
if (!/rel="apple-touch-icon"/.test(html)) fail('index.html has no apple-touch-icon');
if (!existsSync(path.join(dist, 'icons', 'apple-touch-icon.png'))) {
  fail('missing icons/apple-touch-icon.png');
}

for (const shortcut of Array.isArray(manifest.shortcuts) ? manifest.shortcuts : []) {
  if (!String(shortcut.url ?? '').startsWith('/')) {
    fail(`shortcut ${shortcut.name ?? '?'} must point at a root-relative app path`);
  }
}

const sw = readText('sw.js');
if (sw) {
  for (const marker of [
    'dispatch-',
    'manifest.json',
    'offline.html',
    "addEventListener('push'",
    "addEventListener('notificationclick'",
  ]) {
    if (!sw.includes(marker)) fail(`sw.js does not reference ${marker}`);
  }
}
readText('offline.html');

if (problems.length > 0) {
  console.error('PWA check failed:');
  for (const problem of problems) console.error(`  - ${problem}`);
  process.exit(1);
}
console.log(
  `PWA check passed (${icons.length} manifest icons, service worker and offline shell present).`,
);
