import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';
import { createHostVitestConfig } from './ui-components/tooling/vitest.mjs';

// Mirrors vite.config.ts: tests use the same '@ui' regex alias and peer
// dedupe as the app build, via the shared ui-components Vitest fragment.
// The fragment defaults are exactly this host's previous test options
// (jsdom, src/test/setup.ts, src test glob, restore/clear mocks).
export default defineConfig(
  createHostVitestConfig({
    plugins: [...react()],
    aliasStyle: 'regex',
  }),
);
