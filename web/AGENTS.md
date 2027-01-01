# AGENTS.md - Dispatch web (`web/`)

Guidance for agents working on the React SPA. The nearest `AGENTS.md` governs;
root [`../AGENTS.md`](../AGENTS.md) holds repo-wide rules and
[`../docs/README.md`](../docs/README.md) indexes longer documentation.

## Commands

Run from `web/` (pnpm version pinned by `packageManager`, currently
`pnpm@12.21.0`):

- Install: `pnpm install --frozen-lockfile` (lockfile `pnpm-lock.yaml` is
  committed; never hand-edit).
- Contract types: `pnpm run gen:api` regenerates the committed
  `contracts/openapi-v1.json` via `uv run --project .. python -m app
  export-openapi` and regenerates `src/api/schema.d.ts` with
  `pnpm --filter dispatch-gen-api exec openapi-typescript
  ../../contracts/openapi-v1.json -o ../src/api/schema.d.ts`.
  `pnpm run check:api` runs `gen:api` and verifies the result with
  `git diff --exit-code -- ../contracts/openapi-v1.json
  src/api/schema.d.ts` plus query-key ownership
  (`@jakeperalta7/ui-components/tooling/check-query-keys.mjs --owner
  src/api/queryKeys.ts`). **Never hand-edit `src/api/schema.d.ts`** or
  duplicate the contract; regenerate from the canonical
  `contracts/openapi-v1.json` in the same change as any contract/consumer
  update.
- Types: `pnpm typecheck` (`tsc -b`).
- Lint/format: `pnpm run lint` (Biome check); `pnpm run format` writes.
- Unit/component tests: `pnpm test` (Vitest, jsdom), `pnpm run test:watch`.
- E2E: `pnpm run test:e2e` runs the mocked Playwright projects under
  `web/e2e/` against the Vite dev server on 5317 (no backend needed);
  `pnpm run test:e2e:320` targets the 320px mobile project.
  `pnpm run test:e2e:real` runs the mock-free critical journey under
  `web/e2e/real/` against `python -m app` serving `web/dist` on 5318 and real
  PostgreSQL 19 (`DISPATCH_E2E_DATABASE_URL` must be a fresh `*_test`
  database; `web/scripts/start-e2e-backend.mjs` captures the per-boot setup
  token). Build first with `pnpm build`; `pnpm exec playwright install
  chromium` installs the browser locally. Do not point destructive flows at
  data you care about.
- Build: `pnpm build` (`tsc -b && vite build`; output `web/dist/` is ignored
  and served by the backend when present).
- PWA/bundle/design checks: `pnpm run check:pwa`
  (`scripts/check-pwa.mjs`), `pnpm run check:bundle`
  (`@jakeperalta7/ui-components/scripts/check-bundle.mjs --budget 555`),
  `pnpm run check:icons` (shared icon check with `--no-favicon`),
  `pnpm run check:tokens`, `pnpm run check:contrast` (checks
  `src/accent.css`).

`tools/verify.py` / CI run `check:api`, `typecheck`, `lint`, `test`, `build`,
`check:pwa`, `check:bundle`, `check:icons`, `check:tokens` and
`check:contrast` in that order (see `.github/workflows/ci.yml` and
[`../docs/development.md`](../docs/development.md)).

## Tooling and shared UI integration

- `@jakeperalta7/ui-components` is an exact-pinned published package
  (`2.5.2`; no local copy). `tsconfig.json` extends the package's
  `tooling/tsconfig.base.json` and `biome.json` extends
  `@jakeperalta7/ui-components/tooling/biome.base.json`. Host-specific
  compiler options stay in `web/tsconfig.json` (including the `@ui` alias and
  the package's `lib/*`/`test/*` path mappings).
- Biome deviations from the base that are deliberate and must stay recorded:
  `noLabelWithoutControl` keeps the `Input` component option;
  `useOptionalChain` stays `error`; `useExhaustiveDependencies` stays `error`
  (the base sets `warn`). Biome excludes `dist`, `node_modules`, `icons`,
  `coverage`, `test-results`, `playwright-report`, `public` and the generated
  `src/api/schema.d.ts` (strict JSON has no comments, so deviations live here).
- `web/icons` is a git submodule (documented exception to "no submodule
  copies"; see root `AGENTS.md`). The `sharedIcons` Vite plugin emits only
  `*.svg` files from `web/icons` into `dist/`; keep `public/` SVG-free
  (`check:icons --no-favicon` enforces the stricter public-dir rule). Do not
  vendor or replace the submodule without a separate decision.
- UI primitives/tokens come from the published `ui-components` package, never
  copied into `web/`. Frontend contract tests consume the shared fixtures and
  suite (`@jakeperalta7/ui-components/test/errorEnvelopes` and `.../http-conformance`)
  instead of local copies; host-specific policy cases stay in host tests.
- TanStack Query + react-router-dom v7 are deliberate choices; the fetch
  client throws `ApiError` from the canonical problem+json envelope (`fields`
  derived from `errors`) and retries once on `403` + `csrf_invalid` after
  refreshing the CSRF cookie. See [`../docs/conventions.md`](../docs/conventions.md).
- PWA: `public/sw.js` is a classic worker with no bundler step. Bump
  `CACHE_VERSION` whenever caching rules change; the TanStack QueryClient uses
  `networkMode: 'always'` so the service-worker cache and offline write queue
  make the offline decisions. See [`../docs/pwa.md`](../docs/pwa.md).

## Layout pointers

- `src/` application source; generated API types in `src/api/schema.d.ts`
  (do not edit); query keys in `src/api/queryKeys.ts`. Generated feature
  metadata in `src/features/automation-metadata.generated.ts` and
  `src/features/dashboard-widget-metadata.generated.ts` is rendered from the
  backend registries by `uv run python tools/generate_ui_metadata.py`; never
  hand-edit it.
- `e2e/` Playwright tests; `scripts/` host checks/icon generator;
  `gen-api/` pinned `openapi-typescript` workspace package;
  `public/` static assets (manifest, `sw.js`, `offline.html`, generated PNG
  icons; no SVG); `icons/` submodule.
- `web/dist/`, coverage, test results and caches are build artifacts; never
  commit them.
