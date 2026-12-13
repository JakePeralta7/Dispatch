import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';
import { dedupeResolveConfig } from './ui-components/tooling/dedupe.mjs';

const uiSource = fileURLToPath(new URL('./ui-components/src', import.meta.url));
const peerResolve = dedupeResolveConfig(fileURLToPath(new URL('./node_modules', import.meta.url)));

// Mirrors vite.config.ts: tests use the same '@ui' regex alias as the app
// rather than inventing a second scheme, and the same peer dedupe.
export default defineConfig({
  plugins: [react()],
  resolve: {
    // 'sonner' is added host-side for the same reason as in vite.config.ts:
    // the library PEER_DEDUPE omits it, so the submodule's own copy would
    // bundle beside the host's. Tracked for an upstream PEER_DEDUPE fix.
    dedupe: ['sonner', ...peerResolve.dedupe],
    alias: [
      ...peerResolve.alias,
      { find: /^@ui$/, replacement: `${uiSource}/index.ts` },
      { find: /^@ui\//, replacement: `${uiSource}/` },
    ],
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    restoreMocks: true,
    clearMocks: true,
  },
});
