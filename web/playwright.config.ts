import { createHostPlaywrightConfig } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { defineConfig } from '@playwright/test';

/**
 * Playwright responsive verification (T74-D) for the Dispatch web app.
 *
 * Two Chromium projects mirror the ui-components pilot naming: a 1280px
 * desktop project and a 320px mobile project (the Wave 4 narrow-width
 * gate). The spec mocks every /api/v1 response via page.route, so the
 * run needs no backend; the Vite dev server is started by webServer
 * (dedicated port 5317, never reused - parallel sessions share this host).
 * Screenshots land in test-results/320/ (gitignored evidence, listed in
 * the task report).
 *
 * The shared factory (EAB-46) supplies the config shell; Dispatch keeps
 * only its port, project presets and webServer command. Real-backend specs
 * live under e2e/real/ and run with playwright.real.config.ts.
 */
export default defineConfig(
  createHostPlaywrightConfig({
    baseURL: 'http://127.0.0.1:5317',
    projects: ['desktop', 'tablet', 'mobile'],
    webServer: {
      command: 'pnpm exec vite --port 5317 --strictPort --host 127.0.0.1',
      url: 'http://127.0.0.1:5317/',
      reuseExistingServer: false,
      timeout: 60_000,
    },
    overrides: {
      testIgnore: ['**/real/**'],
    },
  }),
);
