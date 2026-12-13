import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

const uiSource = fileURLToPath(new URL('./ui-components/src', import.meta.url));

// Mirrors `vite.config.ts`: tests use the same `@ui` regex alias as the app
// rather than inventing a second scheme.
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: [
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
