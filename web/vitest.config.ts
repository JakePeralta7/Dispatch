import { fileURLToPath } from 'node:url';
import { createHostVitestConfig } from '@jakeperalta7/ui-components/tooling/vitest.mjs';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

const webDir = (p: string) => fileURLToPath(new URL(p, import.meta.url));

// Mirrors vite.config.ts: tests use the same '@ui' regex alias and peer
// dedupe as the app build, via the shared ui-components Vitest fragment.
// The fragment defaults are exactly this host's previous test options
// (jsdom, src/test/setup.ts, src test glob, restore/clear mocks); uiSource
// and nodeModulesDir are explicit for the registry package layout.
export default defineConfig(
  createHostVitestConfig({
    plugins: [...react()],
    aliasStyle: 'regex',
    uiSource: webDir('./node_modules/@jakeperalta7/ui-components/src'),
    nodeModulesDir: webDir('./node_modules'),
  }),
);
