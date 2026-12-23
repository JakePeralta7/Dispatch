# Dispatch Android (native, Android-only)

Kotlin + Jetpack Compose + Material 3 client for a self-hosted Dispatch
server. Lives in the Dispatch monorepo because it consumes the same
`/api/v1` contract and the committed `web/openapi.json` as the web app,
the Python client and the MCP server.

**Status: M0 (first runnable slice), UI redesigned.** Read-only project/task
browsing plus manual server setup and a realtime activity proof. The app uses a
Dispatch design system (semantic tokens, complete light/dark/high-contrast
schemes, 48 dp targets), an adaptive shell (bottom bar, navigation rail from
840 dp) and redesigned Setup, Projects, task list, task detail and Settings
screens. Inbox, approvals, search and system integration are honest
"Coming in M1" surfaces.

## Requirements

- JDK 17+ (CI pins 17; locally `scripts/check.sh`/`check.ps1` use Android
  Studio's bundled JBR when `JAVA_HOME` is unset; Gradle compiles to JVM 17).
- Android SDK with `platforms;android-37.1` and `build-tools;37.0.0`
  (`ANDROID_HOME` or `ANDROID_SDK_ROOT`).
- Android device/emulator API 33+.

## Build and check

```bash
# Linux/macOS/Git Bash (canonical, same command CI runs)
export ANDROID_HOME="$HOME/Android/Sdk"   # or ANDROID_SDK_ROOT
android/scripts/check.sh                  # assembleDebug + lintDebug + testDebugUnitTest

# Windows PowerShell convenience wrapper (fills ANDROID_HOME/JAVA_HOME from
# %LOCALAPPDATA%\Android\Sdk and ~/.gradle/jdks when unset)
android/scripts/check.ps1

# Install on a connected device/emulator
cd android && ./gradlew :app:installDebug
```

A single module: `android/scripts/check.sh :feature:tasks`.

Instrumented Keystore test (needs a device/emulator):
`cd android && ./gradlew :core:connectedDebugAndroidTest`.

Instrumented UI tests (device/emulator): `:feature:auth:connectedDebugAndroidTest`
asserts the Setup screen's semantics (it is FLAG_SECURE, so screenshots cannot
cover it) and `:app:connectedDebugAndroidTest` documents Android 17's
local-network permission behavior. Note that Gradle reinstalls the app for
connected tests, so use a dedicated test device, not one holding data you care
about.

The one Gradle task that must stay green before review:
`assembleDebug lintDebug testDebugUnitTest`.

## Module graph (fixed in `settings.gradle.kts`)

```
:app -> every feature, :core, :server, :devtools
:feature:* -> :core, :server        (no feature-to-feature edges; :app navigates)
:server -> :core
:devtools -> :core, :server
:core -> nothing
```

`android/build-logic` holds the convention plugins
(`dispatch.android.library`, `.feature`, `.application`).

## UI architecture

- `:core` owns the design system: `DispatchTheme` (light/dark/high-contrast,
  dynamic colour deliberately off so the amber identity survives), semantic
  colour roles beyond Material's, the type scale (system sans; mono only for
  keys, counts, hosts and versions), shape/spacing tokens, hand-built 24 dp
  icons and shared primitives (`DispatchScaffold`, top bar, chips, rows,
  states, fields, buttons).
- `:app` owns the adaptive shell: `NavigationBar` below 840 dp and
  `NavigationRail` from 840 dp around the Navigation3 host. Route keys and the
  entry-scoped ViewModel stores are unchanged by the shell.
- Edge-to-edge: `enableEdgeToEdge()` in `MainActivity`, `safeDrawing`/IME
  insets in screens, and `values`/`values-night` window themes for the cold
  start background and system bar icon appearance.
- New UI copy lives in each module's `strings.xml` (plurals for counts);
  English-only in M0. A few pre-existing non-UI messages are still plain
  English - see the localisation exceptions in `docs/toolchain.md`.

## Connecting

1. Start Dispatch (local compose stack). From an Android emulator the host is
   `10.0.2.2`, e.g. `http://10.0.2.2:8888` (the compose override stack) or
   `http://10.0.2.2:8080` (default bind). If the stack is published on host
   loopback only, forward it instead: `adb reverse tcp:8888 tcp:8888` and use
   `http://127.0.0.1:8888` in the app.
2. In the Dispatch web UI, create an API token in Settings -> API tokens.
   Token management is session-only and the token is shown once.
3. In the app, paste the server URL and the `dsp_` token and press
   **Test connection** (calls `GET /api/v1/healthz` then `GET /api/v1/auth/me`),
   then **Save and continue**.

The token is sealed with an AndroidKeyStore AES-256-GCM key under
`noBackupFilesDir/tokens/`; server metadata lives in DataStore. Backup and
device transfer are disabled. The token-entry screen sets `FLAG_SECURE`, and
the app never logs tokens, server URLs or task text.

`/auth/me` returns identity only - it does not expose token scopes in M0, so
the setup screen points at the web token page instead of inventing them.

## Cleartext / private networks

The manifest permits cleartext (Android cannot express address ranges), but
an OkHttp interceptor and the URL parser allow `http://` only for
private/lab hosts: RFC1918, loopback, link-local, CGNAT/Tailscale
`100.64/10`, IPv6 ULA/link-local, `.local`, `.ts.net`, `.home.arpa`,
`.internal`, `.lan`, `.netbird.*`. Any other host must use HTTPS. No
certificate pinning; self-signed CA setup is documented as an M1 decision.
The emulator's `10.0.2.2` is RFC1918, so plain HTTP works there.

Android 17 (target 37) declares `ACCESS_LOCAL_NETWORK` and Setup offers a
contextual explanation/request for it, because Android documents the runtime
permission for local-network access. Measured on the API 37.1 emulator:
loopback and `10.0.2.2` TCP both work while the permission is denied, so the
prompt never blocks M0; keep the declaration for builds that enforce it.

## No push in M0

There is no Firebase project, `google-services.json`, FCM dependency or push
permission in this slice. Push (behind a `PushTokenProvider` interface with
an inert no-push flavor) is M1.

## M0 vs M1

- **M0 (this slice):** manual setup, sealed token storage, typed REST client
  (`healthz`, `auth/me`, projects, task list, task detail), WS ticket +
  Origin + subscribe + activity handling, adaptive shell, project/task/detail
  screens, a real Settings screen (server identity, versions, sign-out with
  confirmation, debug Devtools), JVM tests, CI job, emulator smoke.
- **M1:** My Tasks fan-out, inbox, approvals read-only, search, comments and
  version-checked edits, offline cache + safe write queue, FCM push and deep
  links, settings/server switch, instrumented tests.
- **Deliberately not here:** approval decisions (until server step-up
  enforcement), destructive offline writes, OIDC in-app, admin surfaces,
  widgets, iOS.

## Open decisions (from the plan)

`minSdk 33` vs 26, APK-only vs Google Play internal, direct FCM vs E2EE relay,
self-signed TLS/user-CA policy, final module list. M0 pins the plan's
defaults: minSdk 33, Android-only, FCM behind an interface in M1.

## Documentation

- [`docs/toolchain.md`](docs/toolchain.md) - exact versions and model strategy.
- Dispatch `AGENTS.md` / `README.md` - how this subproject fits the monorepo.
