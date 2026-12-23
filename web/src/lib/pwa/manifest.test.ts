import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { webRoot } from '../../test/webRoot';

const root = webRoot();
const publicDir = path.join(root, 'public');

interface ManifestIcon {
  src: string;
  sizes: string;
  type?: string;
  purpose?: string;
}

interface Manifest {
  name?: string;
  short_name?: string;
  start_url?: string;
  scope?: string;
  display?: string;
  background_color?: string;
  theme_color?: string;
  icons?: ManifestIcon[];
  launch_handler?: { client_mode?: string };
  shortcuts?: { name?: string; url?: string }[];
}

const manifest = JSON.parse(
  readFileSync(path.join(publicDir, 'manifest.json'), 'utf8'),
) as Manifest;

/** Width/height from the PNG IHDR chunk. */
function pngSize(file: string): { width: number; height: number } {
  const bytes = readFileSync(file);
  expect(bytes.subarray(1, 4).toString('latin1')).toBe('PNG');
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
}

function listFiles(directory: string): string[] {
  return readdirSync(directory).flatMap((entry) => {
    const full = path.join(directory, entry);
    return statSync(full).isDirectory() ? listFiles(full) : [full];
  });
}

describe('installable PWA surface', () => {
  it('declares the manifest identity, scope and display', () => {
    expect(manifest.name).toBe('Dispatch');
    expect(manifest.short_name).toBe('Dispatch');
    expect(manifest.start_url).toBe('/');
    expect(manifest.scope).toBe('/');
    expect(manifest.display).toBe('standalone');
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/i);
  });

  it('keeps shortcuts and launch handling inside the app scope', () => {
    expect(manifest.launch_handler?.client_mode).toBe('focus-existing');
    const shortcuts = manifest.shortcuts ?? [];
    expect(shortcuts.map((shortcut) => shortcut.url)).toEqual(
      expect.arrayContaining(['/my-tasks', '/inbox', '/approvals']),
    );
    for (const shortcut of shortcuts) {
      expect(shortcut.name).toBeTruthy();
      expect(shortcut.url).toMatch(/^\/[a-z-]*$/);
    }
  });

  it('ships 192 and 512 any-purpose icons plus a maskable 512', () => {
    const icons = manifest.icons ?? [];
    expect(icons.map((icon) => icon.sizes)).toEqual(expect.arrayContaining(['192x192', '512x512']));
    expect(icons.some((icon) => icon.purpose === 'maskable' && icon.sizes === '512x512')).toBe(
      true,
    );

    for (const icon of icons) {
      expect(icon.type).toBe('image/png');
      const file = path.join(publicDir, icon.src.replace(/^\//, ''));
      const [width, height] = icon.sizes.split('x').map(Number);
      expect(pngSize(file)).toEqual({ width, height });
    }
  });

  it('links the manifest, theme colour and iOS metadata from index.html', () => {
    const html = readFileSync(path.join(root, 'index.html'), 'utf8');
    expect(html).toContain('rel="manifest"');
    expect(html).toContain('name="theme-color"');
    expect(html).toContain('rel="apple-touch-icon"');
    expect(html).toContain('apple-mobile-web-app-capable');
  });

  it('keeps the manifest colours in sync with the index.html theme-color metas', () => {
    const html = readFileSync(path.join(root, 'index.html'), 'utf8');
    const themeColors = [...html.matchAll(/name="theme-color" content="(#[0-9a-f]{6})"/gi)].map(
      (match) => match[1]?.toLowerCase(),
    );
    expect(themeColors).toContain(manifest.theme_color?.toLowerCase());
    expect(themeColors).toContain(manifest.background_color?.toLowerCase());
  });

  it('reminds you to regenerate icons when the shared mark changes', () => {
    // Regenerate with: node scripts/generate-pwa-icons.mjs, then update this
    // hash. It catches a logo-mark bump that silently leaves stale PNGs.
    // Hash the LF-normalised text: the icons submodule is checked out with
    // CRLF on Windows (core.autocrlf) but LF on CI, and only the mark's
    // content should matter, not the checkout's line endings.
    const LOGO_MARK_SHA256 = '069a6ffa66854a30300ea99007dce5be59350d59b6ebb4ebc54b6412038c9483';
    const mark = readFileSync(path.join(root, 'icons', 'logo-mark.svg'), 'utf8').replace(
      /\r\n/g,
      '\n',
    );
    expect(createHash('sha256').update(mark).digest('hex')).toBe(LOGO_MARK_SHA256);
  });

  it('ships an apple touch icon', () => {
    expect(pngSize(path.join(publicDir, 'icons', 'apple-touch-icon.png'))).toEqual({
      width: 180,
      height: 180,
    });
  });

  it('keeps SVG assets out of public/ (shared icons come from the icons submodule)', () => {
    const svgs = listFiles(publicDir).filter((file) => file.endsWith('.svg'));
    expect(svgs).toEqual([]);
  });
});
