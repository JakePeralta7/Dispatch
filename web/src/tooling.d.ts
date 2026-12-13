/**
 * Type declarations for the shared Vite tooling factory imports in
 * vite.config.ts / vitest.config.ts. The library ships tooling/*.mjs
 * without declaration files. Exact-path ambient declarations for relative
 * specifiers are not consulted when the .mjs file resolves (TS7016), so a
 * single wildcard declaration covers all three imports; each named export
 * is typed per its real signature in tooling/*.mjs, so argument shapes are
 * checked at call sites.
 *
 * Lives under src/ (not the web/ root) because the Dockerfile copies
 * src/ wholesale but enumerates root files explicitly — a root-level
 * tooling.d.ts is absent in the Docker build and vite.config.ts would
 * fail there with TS7016.
 */

declare module './ui-components/tooling/*.mjs' {
  import type { Plugin } from 'vite';

  export interface ThemeInitPluginOptions {
    storageKey?: string;
    defaultTheme?: 'light' | 'dark' | 'system';
    fileName?: string;
  }

  export function themeInitPlugin(options?: ThemeInitPluginOptions): Plugin;

  export interface SharedIconsPluginOptions {
    iconsDir: string;
    publicDir?: string | false;
    base?: string;
  }

  export function sharedIconsPlugin(options: SharedIconsPluginOptions): Plugin;

  export interface DedupeAlias {
    find: RegExp;
    replacement: string;
  }

  export interface DedupeResolveConfig {
    dedupe: string[];
    alias: DedupeAlias[];
  }

  export const PEER_DEDUPE: string[];

  export function dedupeResolveConfig(nodeModulesDir: string): DedupeResolveConfig;
}
