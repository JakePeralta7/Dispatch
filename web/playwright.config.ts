import { defineConfig } from '@playwright/test';

/**
 * Playwright responsive verification (T74-D) for the Dispatch web app.
 *
 * Two Chromium projects mirror the ui-components pilot naming: a 1280px
 * desktop project and a 320px mobile project (the Wave 4 narrow-width
 * gate). The spec mocks every /api/v1 response via page.route, so the
 * run needs no backend; the Vite dev server is started by webServer
 * (dedicated port 5317, never reused — parallel sessions share this host).
 * Screenshots land in test-results/320/ (gitignored evidence, listed in
 * the task report).
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: 'list',
  outputDir: 'test-results',
  expect: { timeout: 10_000 },
  use: {
    baseURL: 'http://127.0.0.1:5317',
    deviceScaleFactor: 1,
    locale: 'en-US',
    timezoneId: 'UTC',
    reducedMotion: 'reduce',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium-desktop',
      use: { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 },
    },
    {
      name: 'chromium-tablet-768',
      use: { viewport: { width: 768, height: 1024 }, deviceScaleFactor: 1 },
    },
    {
      name: 'chromium-mobile-320',
      use: {
        viewport: { width: 320, height: 568 },
        deviceScaleFactor: 1,
        hasTouch: true,
        isMobile: true,
      },
    },
  ],
  webServer: {
    command: 'pnpm exec vite --port 5317 --strictPort --host 127.0.0.1',
    url: 'http://127.0.0.1:5317/',
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
