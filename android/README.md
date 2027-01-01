# Dispatch Android (native, Android-only)

Kotlin + Jetpack Compose + Material 3 client for a self-hosted Dispatch
server. Lives in the Dispatch monorepo because it consumes the same
`/api/v1` contract and the committed `contracts/openapi-v1.json` as the web app,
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
android/scripts/check.sh                  # assembleDebug + lintDebug + testDebugUnitTest + assembleDebugAndroidTest

# Windows PowerShell convenience wrapper (fills ANDROID_HOME/JAVA_HOME from
# %LOCALAPPDATA%\Android\Sdk and ~/.gradle/jdks when unset)
android/scripts/check.ps1

# Install on a connected device/emulator
cd android && ./gradlew :app:installDebug
```

A single module: `android/scripts/check.sh :feature:tasks`.

JVM tests include the OpenAPI contract guard and Robolectric-backed Compose
UI/accessibility tests (`DispatchDomainUiTest`, `SetupScreenUiTest`,
`HomeScreenUiTest`, `TaskScreensUiTest`, `AdaptiveShellUiTest`); they run in
CI with no emulator. See the M5 accessibility/screenshot gate notes in
[`docs/android/toolchain.md`](../docs/android/toolchain.md).

Instrumented Keystore test (needs a dedicated device/emulator):
`cd android && ./gradlew :core:connectedDebugAndroidTest`.

Instrumented UI tests (device/emulator): `:feature:auth:connectedDebugAndroidTest`
asserts the Setup screen's semantics (it is FLAG_SECURE, so screenshots cannot
cover it) and `:app:connectedDebugAndroidTest` documents Android 17's
local-network permission behavior. Regular PR CI compiles these `androidTest`
sources via `assembleDebugAndroidTest`; they run weekly on main (Monday 04:17
UTC) and on manual dispatch in `.github/workflows/android-instrumented.yml` on
an ephemeral API 37 emulator. Never run connected tests on a device holding data
you care about: Gradle reinstalls the app and wipes app data.

The one Gradle task that must stay green before review:
`assembleDebug lintDebug testDebugUnitTest assembleDebugAndroidTest`.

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

- `:core` consumes the shared `ui-components` Android design system
  (`io.github.jakeperalta7.uicomponents:tokens` and `:kit`, pinned in
  `gradle/libs.versions.toml` as `uiKitTokens`/`uiKitKit` at the exact
  `uiKit` version). `EcosystemTheme` (applied through the thin
  `DispatchTheme` wrapper) provides the tokens, light/dark/high-contrast
  palettes, Material 3 scheme, type scale, shapes, spacing, system bars and
  generic primitives (`Ecosystem*`). Dispatch supplies its amber identity
  solely as the `DispatchAccent` `AccentScale`; no Dispatch colour/token or
  generic primitive is copied into `:core`. App/domain icons
  (`DispatchIcons`) and domain composites (`StatusChip`, `PriorityBadge`,
  `DueLabel`, `TagChip`, `FeatureUnavailable`, `StatusDot`, `DiagnosticRow`)
  stay app-owned, as do all strings/resources, screens, navigation,
  ViewModels and security/logging/network/session behaviour.
- `:app` owns the adaptive shell: `NavigationBar` below 840 dp and
  `NavigationRail` from 840 dp around the Navigation3 host. Route keys and the
  entry-scoped ViewModel stores are unchanged by the shell.
- Edge-to-edge: `enableEdgeToEdge()` in `MainActivity`, `safeDrawing`/IME
  insets in screens, and `values`/`values-night` window themes for the cold
  start background and system bar icon appearance.
- New UI copy lives in each module's `strings.xml` (plurals for counts);
  English-only in M0. A few pre-existing non-UI messages are still plain
  English - see the localisation exceptions in
  [`docs/android/toolchain.md`](../docs/android/toolchain.md).

### Shared design kit

- **Exact pin:** `uiKit = "0.1.0"` in `gradle/libs.versions.toml` feeds
  `uiKitTokens` (`io.github.jakeperalta7.uicomponents:tokens`) and `uiKitKit`
  (`io.github.jakeperalta7.uicomponents:kit`); both are `api` dependencies of
  `:core`. Dispatch keeps its Compose BOM (2026.11.01) to align the kit's
  explicit Compose versions. The release path resolves the published Maven
  Central artifacts; the default build does not include the local checkout.
  Release `android-v0.1.0` (ui-components `e625d1f`, Central deployment
  `17cc6c14-8240-4db9-9dbf-fc9ac9291b8a`) is published; release PGP key
  primary fingerprint `D029DB1C1A45D41AECB9B583BB64C3F5CD029787` (signing
  subkey `7E900E149F82FEF29A2CB793CBDD775D0B1E9FB5`). All `:tokens`/`:kit`
  0.1.0 artifacts, checksums and `.asc` signatures verified anonymously from
  Maven Central.
- **Local development override (`-PuseLocalKit`):** strictly opt-in composite
  substitution in `settings.gradle.kts` for iterating against a local
  `ui-components/android` checkout. Never enabled by default and never passed
  in CI. It resolves `../ui-components/android`, then the worktree candidates
  (`../../` and `../../../ui-components/android`), or an explicit
  `-PlocalKitDir=<path to ui-components/android>`:

  ```bash
  # Run from android/ in the main checkout or a worktree
  ./gradlew -PuseLocalKit assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest
  ./gradlew -PuseLocalKit -PlocalKitDir=/path/to/ui-components/android \
    assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest
  ```

- **Token-truth visual deltas:** consuming the shared token scale replaces the
  old copied Dispatch values: display/brand 28 -> 24 sp, titleLarge 20 -> 18 sp,
  labelMedium 12 -> 13 sp, monoSmall 11 -> 12 sp, monoMedium 12 -> 13 sp,
  labelSmall 11 -> 12 sp, and sheet radius 16 -> 14 dp. Shared primitives also
  change chip vertical padding 3 -> 4 dp, enforce a 48 dp minimum height on
  filter pills, and shrink the settings chevron 18 -> 16 dp (row icons stay
  20 dp). High-contrast and danger tones now use the shared generic token
  transformation instead of Dispatch's hand-tuned overrides. Section headers
  render text verbatim in the kit, so Dispatch passes already-uppercased
  localized titles to keep the all-caps styling.
- **Dependency verification (follow-up, not yet committed):** `0.1.0` is
  published and signed, but `gradle/verification-metadata.xml` and
  `gradle/verification-keyring.keys` are deferred to a follow-up task, so the
  default build currently resolves the pinned Maven Central artifacts without
  committed verification metadata. Bootstrap from Android Studio's JBR/SDK
  with the gate tasks (not `help`):

  ```bash
  cd android
  ./gradlew --write-verification-metadata sha256,pgp --export-keys \
    assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest
  ```

  Review the bootstrapped entries (never trust repositories blindly), commit
  both files, add
  `<trusted-key id="D029DB1C1A45D41AECB9B583BB64C3F5CD029787" group="io.github.jakeperalta7.uicomponents"/>`
  (version stripped) plus `<trusted-artifacts>` for sources/javadoc artifacts,
  and keep `--dependency-verification` enabled (never `off`) in CI. The local
  composite remains configuration-isolated for `-PuseLocalKit` development.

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
  links, settings/server switch. Instrumented tests stay on the dedicated-device
  weekly/manual policy while JVM Robolectric Compose/a11y coverage runs in PR CI.
- **Deliberately not here:** approval decisions (until server step-up
  enforcement), destructive offline writes, OIDC in-app, admin surfaces,
  widgets, iOS.

## Open decisions (from the plan)

`minSdk 33` vs 26, APK-only vs Google Play internal, direct FCM vs E2EE relay,
self-signed TLS/user-CA policy, final module list. M0 pins the plan's
defaults: minSdk 33, Android-only, FCM behind an interface in M1.

## Documentation

- [`docs/android/toolchain.md`](../docs/android/toolchain.md) - exact versions and model strategy.
- Dispatch `docs/` ([index](../docs/README.md)) - shared subproject documentation and operations runbooks.
- Dispatch `AGENTS.md` / `README.md` - how this subproject fits the monorepo.
