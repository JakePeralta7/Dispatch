#!/usr/bin/env node
/**
 * Verifies that shared icon names used by src/icons.ts exist in the
 * `web/icons` submodule, and that no local SVG assets live in `public/`
 * (shared icons are emitted by the sharedIcons Vite plugin instead).
 *
 * Run with `pnpm check:icons`.
 */
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const iconsDir = join(root, 'icons');
const publicDir = join(root, 'public');
const iconsSource = readFileSync(join(root, 'src', 'icons.ts'), 'utf8');

const errors = [];
const onDisk = new Set(
  readdirSync(iconsDir)
    .filter((file) => file.endsWith('.svg'))
    .map((file) => file.slice(0, -4)),
);

// Accept either quote style: the file is formatted by Biome (single quotes).
const matches = [...iconsSource.matchAll(/\bconst\s+\w+\s*=\s*['"]([^'"]+\.svg)['"]/g)];
if (matches.length === 0) {
  errors.push('no icon constants matched in src/icons.ts');
}
for (const match of matches) {
  const name = match[1].slice(0, -4);
  if (!onDisk.has(name)) errors.push(`missing shared icon: ${match[1]}`);
}

function walk(dir) {
  if (!existsSync(dir)) return;
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) {
      walk(path);
    } else if (path.endsWith('.svg')) {
      errors.push(`local SVG asset is not allowed: ${path.slice(root.length)}`);
    }
  }
}

walk(publicDir);

if (errors.length) {
  console.error('Icon check failed:');
  for (const error of errors) console.error(`  - ${error}`);
  process.exit(1);
}

console.log(`Icon check passed (${onDisk.size} shared icons).`);
