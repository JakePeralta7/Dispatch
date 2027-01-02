# Android toolchain (M0)

Every version lives in `android/gradle/libs.versions.toml` (the single source
of truth). This file records the pins chosen for M0 and why; bumping a pin
means updating both files.

## Build

| Component | Pin | Notes |
| --- | --- | --- |
| Gradle wrapper | 9.8.2 | `gradle/wrapper/gradle-wrapper.properties` |
| Android Gradle Plugin | 9.4.1 | AGP 9 brings built-in Kotlin; no `kotlin-android` plugin is applied |
| Kotlin | 2.4.21 | Compose and kotlinx.serialization compiler plugins use the same version |
| JDK | 17 in CI; Android Studio's bundled JBR (25) or any JDK 17+ locally | `jvmTarget = 17` and Java source/target 17 without `jvmToolchain`, so Gradle runs on the installed JDK and never downloads a toolchain |
| minSdk / targetSdk | 33 / 37 | plan default; minSdk 26 is an open decision |
| compileSdk | 37, minor 1 | needs `platforms;android-37.1`; Compose 1.13 requires 37.1 |

## Libraries (M0 only)

| Library | Pin |
| --- | --- |
| Compose BOM (Compose UI/foundation/material3) | 2026.11.01 |
| Navigation3 (runtime + ui) | 1.2.0 |
| OkHttp (+ MockWebServer for tests) | 5.5.1 |
| kotlinx.serialization | 1.12.0 |
| kotlinx.coroutines | 1.11.0 |
| DataStore preferences | 1.3.0 |
| androidx activity-compose | 1.13.0 |
| androidx lifecycle (runtime/viewmodel compose) | 2.11.0 |
| androidx core-ktx | 1.19.1 |
| ui-components Android tokens/kit | 0.1.0 (`io.github.jakeperalta7.uicomponents:tokens`, `:kit`) | exact `uiKit` pin; catalog `uiKitTokens`/`uiKitKit`; Dispatch keeps its Compose BOM alignment. `:core` consumes `EcosystemTheme`/`Ecosystem*`; Dispatch amber is only `DispatchAccent` (`AccentScale`). |
| JUnit4 / Turbine | 4.13.2 / 1.2.1 |
| Robolectric | 4.18.1 | JVM-only Compose UI/a11y test runner (`testImplementation`; never shipped) |
| androidx.test ext:junit / runner | 1.3.0 / 1.7.0 (instrumented tests) |
| Compose UI test (ui-test-junit4 / ui-test-manifest) | BOM-managed, no separate version | JVM Robolectric UI/a11y tests plus instrumented Setup semantics assertions; manifest-provided test activity |

WorkManager, Glance, Coil, CameraX, Firebase Messaging, zxing, biometric and
browser are intentionally **not** pinned yet: no M0 code uses them, and the
catalog only carries what the build needs. Add each with a one-line
justification when its M1 feature lands.

## SDK strategy

- `minSdk 33`, `targetSdk 37`, `compileSdk 37.1` (plan values).
- Local builds use Android Studio's bundled JBR and the installed Android SDK
  (`ANDROID_HOME`); `scripts/check.sh`/`check.ps1` look for the JBR only when
  `JAVA_HOME` is unset. CI pins Temurin JDK 17. No Gradle toolchain or JDK is
  downloaded.
- Android 37.1 is the compile SDK platform and the development host's
  emulator image; `android-37.0` remains for older checkouts. The scheduled
  instrumented workflow installs the verified
  `system-images;android-37.0;google_apis;x86_64` package: the API 37.1 image
  catalog currently offers only `*_ps16k` variants, while API 37.0 already has
  `SDK_INT = 37` and exercises the same Android 17 local-network policy.
- No Firebase/Google services configuration exists in M0.

## API models and contract guard

The plan allowed either generated Kotlin models from `contracts/openapi-v1.json` or
hand-written DTOs with a contract test. **M0 takes the documented fallback:**

- `:server` DTOs are hand-written and cover exactly the fields the app
  consumes (`model/Models.kt`).
- `OpenApiContractTest` (a normal JVM unit test) reads the committed
  `contracts/openapi-v1.json` and `contract/consumed-api.json` and fails if a consumed
  path, schema or property disappeared, or if a sanitized fixture uses an
  undeclared property. Fixtures are also decoded into the DTOs.
- The Android CI job is path-filtered on `contracts/openapi-v1.json` as well as
  `android/**`, so a server contract change cannot silently skip the guard.

Generation can replace this later without touching the HTTP layer.

## Test stack

JUnit4 + kotlinx-coroutines-test + Turbine on the JVM; MockWebServer for wire
tests; JVM tests use the in-memory `TokenStore` fake from `:core` testFixtures.

Android Keystore is exercised by the instrumented
`SealedTokenStoreInstrumentedTest` (`:core:connectedDebugAndroidTest` on a
device/emulator: seal/unseal, opaque noBackup file, corrupt-file recovery,
per-server isolation, StrictMode main-thread check). Compose UI tests also
exist as instrumented tests: `SetupScreenTest` (`:feature:auth`) asserts the
guided Setup semantics (the screen is FLAG_SECURE, so screenshots cannot cover
it) and `LocalNetworkAccessTest` (`:app`) documents Android 17's local-network
permission behavior.

### Accessibility and screenshot gate (M5)

The M5 gap (Android CI only ran plain JVM tests, the instrumented tests were
not gated at all and there was no automated Compose accessibility evidence) is
closed by two layers:

- **JVM Robolectric Compose gate (runs in PR CI):** `Robolectric 4.18.1` and
  `compose-ui-test-junit4` are test-only dependencies wired by the convention
  plugins (`testOptions.unitTests.isIncludeAndroidResources = true`).
  `testDebugUnitTest` in `android/scripts/check.sh` therefore runs
  `DispatchDomainUiTest`, `SetupScreenUiTest`, `HomeScreenUiTest`,
  `TaskScreensUiTest` and `AdaptiveShellUiTest` on every Android change. They
  assert user-visible text, content descriptions, roles/click labels and live
  regions (error banner assertive, refresh failure assertive), merged/cleared
  semantics, 48 dp touch targets, 200% font-scale reflow driven by
  `LocalDensity.fontScale` (not fixed widths), compact/expanded shell layout
  and Setup's `FLAG_SECURE`. No custom semantics exposing colors or fonts are
  added to production UI. The minimal screenshot check captures the task
  detail root with `captureToImage` and asserts light/dark renders differ (a
  render smoke test, not a committed golden image); unrendered `@Preview`s
  remain a recorded limitation.
- **Instrumented test policy:** regular PR CI compiles the `androidTest`
  sources through `android/scripts/check.sh` (`assembleDebugAndroidTest`) so
  they cannot rot, but does not run `connectedDebugAndroidTest`: connected
  tests need a dedicated device/emulator and Gradle reinstalls the debug app
  (wiping app data/Keystore-sealed tokens). The explicitly scheduled
  [`.github/workflows/android-instrumented.yml`](../../.github/workflows/android-instrumented.yml)
  runs `:core:connectedDebugAndroidTest`,
  `:feature:auth:connectedDebugAndroidTest` and
  `:app:connectedDebugAndroidTest` weekly on main (Monday 04:17 UTC) and on
  manual dispatch on a fresh ephemeral API 37 emulator; never on a device
  holding data you care about.

## UI stack and platform behavior

- `:core` consumes the shared ui-components Android design system from Maven
  Central (`io.github.jakeperalta7.uicomponents:tokens|kit:0.1.0`, exact pin
  `uiKit` in `gradle/libs.versions.toml`). `EcosystemTheme` supplies the
  light/dark/high-contrast palettes, complete M3 scheme (`surfaceTint`
  transparent, no dynamic colour), type scale, shapes/spacing and generic
  primitives; the thin `DispatchTheme` wrapper only passes `DispatchAccent`
  (`AccentScale`, mirrored from `web/src/accent.css`) as the app's amber
  override. Dispatch keeps app/domain icons (`DispatchIcons`) and domain
  composites (`StatusChip`, `PriorityBadge`, `DueLabel`, `TagChip`,
  `FeatureUnavailable`, `StatusDot`, `DiagnosticRow`), all strings/resources,
  screens, navigation, ViewModels and security/logging/network/session logic.
  `:app` owns the adaptive shell (bottom bar below 840 dp, rail from 840 dp)
  around the unchanged Navigation3 routes.
- Expected token-truth visual deltas versus the copied Dispatch values:
  display/brand 28 -> 24 sp, titleLarge 20 -> 18 sp, labelMedium 12 -> 13 sp,
  monoSmall 11 -> 12 sp, monoMedium 12 -> 13 sp, labelSmall 11 -> 12 sp,
  sheet radius 16 -> 14 dp; chip vertical padding 3 -> 4 dp; `FilterPill`
  enforces a 48 dp minimum height; the settings chevron shrinks 18 -> 16 dp
  (row icons stay 20 dp); high-contrast/danger tones use the shared generic
  token transformation. Section headers are rendered verbatim by the kit, so
  callers pass already-uppercased localized titles to keep all-caps styling.
- **Local kit development:** `-PuseLocalKit` enables a strictly opt-in
  composite substitution of `:kit`/`:tokens` from a local
  `ui-components/android` checkout (`settings.gradle.kts` checks
  `../ui-components/android` plus the worktree candidates, or pass
  `-PlocalKitDir=<path>`). Never enabled by default and never passed in CI;
  the default build resolves the pinned Central artifacts. Example:
  `./gradlew -PuseLocalKit assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest`.
- **Dependency verification (follow-up, not yet committed):** `0.1.0` is
  published on Maven Central (ui-components `android-v0.1.0` at `e625d1f`;
  release key `D029DB1C1A45D41AECB9B583BB64C3F5CD029787`, signing subkey
  `7E900E149F82FEF29A2CB793CBDD775D0B1E9FB5`), but the verification
  metadata/keyring bootstrap is deferred to a follow-up task. The default build
  resolves the pinned signed Central artifacts without committed metadata.
  Bootstrap `gradle/verification-metadata.xml` + `gradle/verification-keyring.keys`
  with
  `./gradlew --write-verification-metadata sha256,pgp --export-keys assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest`
  (resolving tasks, not `help`, so the Android compile/test/lint classpaths
  are captured), add
  `<trusted-key id="D029DB1C1A45D41AECB9B583BB64C3F5CD029787" group="io.github.jakeperalta7.uicomponents"/>`
  (version stripped) and `<trusted-artifacts>` for sources/javadoc, and keep
  `--dependency-verification` enabled in CI (never `off`).
- Edge-to-edge (`enableEdgeToEdge()`), `safeDrawing` and IME insets, plus
  `values`/`values-night` window themes and system bar icon appearance.
- Android 17 local network: `ACCESS_LOCAL_NETWORK` is declared and Setup
  offers a contextual request. Measured on the API 37.1 emulator (2026-12-23)
  with the permission denied: loopback TCP works and `10.0.2.2` TCP is not
  refused by the platform (a closed port times out). The declaration stays
  for builds that enforce the documented runtime permission, and a denied
  LAN socket is mapped to a typed transport error instead of a crash.

## Localisation (M0)

English-only. Composables read per-module `strings.xml`, and token-shape
errors are carried as a `TokenValidationError` enum mapped to core string
resources at the UI edge (`TokenFormat.validationError` ->
`messageRes()`), as are Setup failures that are not server text
(`SetupFailure.ServerTooOld`/`SaveFailed`).

Documented exceptions that still produce English text outside resources until
M1: `ApiError.userMessage()` (`:server`, shown in banners), realtime failure
reasons in `RealtimeClient`, and the fallback messages in the Home, Tasks and
Setup ViewModels. They are user-safe by contract (no token, URL or task text)
but not localisable.

Navigation transitions are Compose/Material animations and therefore already
follow the platform animator duration scale; `LocalReduceMotion` additionally
stops the infinite skeleton pulse.

## Lint

Android Lint with `abortOnError = true`; version-availability checks are
disabled because the catalog is pinned deliberately; `MissingTranslation` is a
warning (English-only in M0). ktlint/detekt are not added in M0.
