import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { dedupeResolveConfig } from './ui-components/tooling/dedupe.mjs';
import { sharedIconsPlugin } from './ui-components/tooling/shared-icons.mjs';
import { themeInitPlugin } from './ui-components/tooling/theme-init.mjs';

const iconsDir = fileURLToPath(new URL('./icons', import.meta.url));
const publicDir = fileURLToPath(new URL('./public', import.meta.url));
const uiSource = fileURLToPath(new URL('./ui-components/src', import.meta.url));
const peerResolve = dedupeResolveConfig(fileURLToPath(new URL('./node_modules', import.meta.url)));

export default defineConfig({
  base: '/',
  plugins: [
    sharedIconsPlugin({ iconsDir, publicDir, base: '/' }),
    themeInitPlugin({ storageKey: 'ui-components:theme' }),
    react(),
    tailwindcss(),
  ],
  publicDir: 'public',
  resolve: {
    dedupe: peerResolve.dedupe,
    // Merge the peer-dedupe (react/react-dom) aliases with the host's @ui
    // regex aliases below, so '@ui/...' subpath imports keep resolving into
    // the submodule source tree (the production build is the proof).
    alias: [
      ...peerResolve.alias,
      // Regex deep-import alias: '@ui' is the barrel, '@ui/...' maps into
      // the submodule source tree.
      { find: /^@ui$/, replacement: `${uiSource}/index.ts` },
      { find: /^@ui\//, replacement: `${uiSource}/` },
    ],
  },
  server: {
    port: 5173,
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
});
