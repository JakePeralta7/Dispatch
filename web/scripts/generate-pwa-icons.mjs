#!/usr/bin/env node
/**
 * Regenerate the installable PWA icons from the shared logo-mark.svg.
 *
 * The mark comes from the `web/icons` submodule (never copied into public/:
 * check:icons rejects local SVGs there), is rendered on the Dispatch dark
 * surface with the signal-amber stroke, and is screenshotted at each size
 * with Playwright Chromium. Outputs land in web/public/icons/ and are
 * committed; rerun only when the brand mark or palette changes.
 *
 * Usage (from web/, with the submodule and Playwright browsers installed):
 *   node scripts/generate-pwa-icons.mjs
 */
import { mkdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium } from '@playwright/test';

const webRoot = path.resolve(import.meta.dirname, '..');
const markPath = path.join(webRoot, 'icons', 'logo-mark.svg');
const outDir = path.join(webRoot, 'public', 'icons');

// Same values as the manifest: dark app surface + signal amber.
const BACKGROUND = '#0e1013';
const FOREGROUND = '#f9b823';

const TARGETS = [
  { file: 'pwa-192.png', size: 192, padding: 0.16 },
  { file: 'pwa-512.png', size: 512, padding: 0.16 },
  // Maskable icons keep the mark inside the safe zone the OS may crop to.
  { file: 'pwa-maskable-512.png', size: 512, padding: 0.24 },
  // iOS ignores the manifest icons for the home screen.
  { file: 'apple-touch-icon.png', size: 180, padding: 0.18 },
];

const mark = await readFile(markPath, 'utf8');
await mkdir(outDir, { recursive: true });

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  for (const target of TARGETS) {
    const inner = Math.round(target.size * (1 - target.padding * 2));
    await page.setViewportSize({ width: target.size, height: target.size });
    await page.setContent(`<!doctype html>
      <style>
        html, body { margin: 0; height: 100%; background: ${BACKGROUND}; }
        body { display: flex; align-items: center; justify-content: center; }
        svg { width: ${inner}px; height: ${inner}px; color: ${FOREGROUND}; }
      </style>
      ${mark}`);
    await page.screenshot({ path: path.join(outDir, target.file) });
    console.log(`wrote public/icons/${target.file} (${target.size}x${target.size})`);
  }
} finally {
  await browser.close();
}
