import { createHostPlaywrightConfig } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { defineConfig } from '@playwright/test';

/**
 * Real-backend critical-journey Playwright project.
 *
 * Unlike playwright.config.ts (the mocked API suite served by Vite on 5317),
 * this project runs against `python -m app` on 5318, serving the built SPA
 * from web/dist and backed by real PostgreSQL 19. start-e2e-backend.mjs
 * validates DISPATCH_E2E_DATABASE_URL (fresh *_test database), starts the
 * backend and captures the per-boot first-run setup token.
 *
 * Run `pnpm build` first, then `pnpm run test:e2e:real`.
 */
export default defineConfig(
  createHostPlaywrightConfig({
    baseURL: 'http://127.0.0.1:5318',
    projects: ['desktop'],
    testDir: './e2e/real',
    timeout: 90_000,
    webServer: {
      command: 'node scripts/start-e2e-backend.mjs',
      url: 'http://127.0.0.1:5318/api/v1/healthz',
      reuseExistingServer: false,
      timeout: 120_000,
    },
  }),
);
