# AGENTS.md - Dispatch Android (`android/`)

Guidance for agents working on the native Android client (Kotlin + Jetpack
Compose, Android-only). The nearest `AGENTS.md` governs; root
[`../AGENTS.md`](../AGENTS.md) holds repo-wide rules, and longer docs live in
[`../docs/android/README.md`](../docs/android/README.md) and
[`../docs/android/toolchain.md`](../docs/android/toolchain.md) (moved out of
`android/docs/` per the docs convention).

## Module graph and settings rules

The module list and dependency direction are **fixed** in
`android/settings.gradle.kts` for M0 (mirrored in comments there, the
subproject README and `docs/android/toolchain.md`). Do not add/remove/rename
modules or add feature-to-feature edges without a dedicated task:

```text
:app -> every feature, :core, :server, :devtools
:feature:* -> :core, :server        (no feature-to-feature edges; :app navigates)
:server -> :core
:devtools -> :core, :server
:core -> nothing
```

`android/build-logic` holds the convention plugins
(`dispatch.android.library`, `.feature`, `.application`); module build files
apply them rather than duplicating Android configuration. `:core` consumes the
shared `ui-components` Android design system from Maven Central (exact
`uiKit = "0.1.0"` pin in `gradle/libs.versions.toml` for `tokens` and `kit`;
release `android-v0.1.0`, ui-components `e625d1f`). Never copy the design
system or tokens into `:core`; Dispatch keeps only app/domain icons
(`DispatchIcons`) and domain composites.

## Commands and environment

- One check (canonical, same command CI runs): `android/scripts/check.sh`
  from the repo root or `scripts/check.sh` from `android/`; it runs
  `assembleDebug`, `lintDebug`, `testDebugUnitTest` (JVM tests include the
  OpenAPI contract guard and the Robolectric Compose accessibility gate) and
  `assembleDebugAndroidTest` (compile-gates the instrumented suites). Single
  module: `android/scripts/check.sh :feature:tasks`. Windows wrapper:
  `android/scripts/check.ps1`.
- Requirements: JDK 17+ (`JAVA_HOME`, or Android Studio's bundled JBR when
  unset; CI uses Temurin 17) and an Android SDK with
  `platforms;android-37.1` and `build-tools;37.0.0` via
  `ANDROID_HOME`/`ANDROID_SDK_ROOT`. No Gradle toolchain or JDK download;
  `jvmTarget`/source/target are 17. Wrapper: Gradle 9.8.2; AGP 9.4.1.
- Build/install debug: `cd android && ./gradlew :app:installDebug`.
- Instrumented tests need a dedicated device/emulator (Gradle reinstalls the
  app): `:core:connectedDebugAndroidTest` (Keystore),
  `:feature:auth:connectedDebugAndroidTest` (Setup semantics, FLAG_SECURE) and
  `:app:connectedDebugAndroidTest` (Android 17 local-network permission).
  Regular PR CI compile-gates them via `assembleDebugAndroidTest`; they run
  weekly on main and on manual dispatch in
  `.github/workflows/android-instrumented.yml` on a fresh API 37 emulator (the
  explicit scheduled policy in `docs/android/toolchain.md`). Never run them
  against a device holding data you care about.
- Never enable offline dependencies or drop `--dependency-verification`;
  dependency-verification metadata/keyring bootstrap is a tracked follow-up
  (see `docs/android/toolchain.md`).

## Local kit development (`-PuseLocalKit`)

`-PuseLocalKit` is a **strictly opt-in, local-only** composite substitution in
`settings.gradle.kts` for iterating against a local `ui-components/android`
checkout. It resolves `../ui-components/android` and worktree candidates, or
an explicit `-PlocalKitDir=<path>`; it is never enabled by default and must
never be passed in CI. The default build resolves the published Maven Central
`tokens`/`kit` artifacts at exact `uiKit` `0.1.0`. Example:
`cd android && ./gradlew -PuseLocalKit assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest`.

## OpenAPI contract guard

`:server` DTOs are hand-written (`model/Models.kt`; the documented M0
fallback to generated Kotlin models). `OpenApiContractTest` (a normal JVM
unit test) reads the committed canonical
[`contracts/openapi-v1.json`](../contracts/openapi-v1.json) plus
`contract/consumed-api.json`, fails if a consumed endpoint/schema/property
disappears or a sanitized fixture uses an undeclared property, and decodes
fixtures into the DTOs. A server contract change must update Android DTOs and
fixtures in the same change. The Android CI job is path-filtered on
`android/**` and `contracts/openapi-v1.json`, and `tools/verify.py` mirrors it
(explicit skip exit code 2 when no Android SDK is configured; never a silent
pass).

## Security/behavior rules

- The app consumes `/api/v1` REST/WebSocket only: no server code, no database
  access, no shared session cookie. API tokens are created in the web UI and
  sealed with an AndroidKeyStore AES-256-GCM key under
  `noBackupFilesDir/tokens/`; server metadata lives in DataStore. Backup/device
  transfer are disabled. The token-entry screen is `FLAG_SECURE`; never log
  tokens, server URLs or task text.
- Cleartext HTTP is allowed only for private/lab hosts (RFC1918, loopback,
  link-local, CGNAT/Tailscale `100.64/10`, IPv6 ULA/link-local, `.local`,
  `.ts.net`, `.home.arpa`, `.internal`, `.lan`, `.netbird.*`); other hosts
  require HTTPS. No Firebase/FCM or push configuration exists in M0.
- Strings live in per-module `strings.xml` (English-only in M0); document any
  localisation exception in `docs/android/toolchain.md`.

## Docs and release

- Package-local [`../README.md`](../README.md) is the quickstart and API
  overview; [`../docs/android/toolchain.md`](../docs/android/toolchain.md)
  holds exact pins, model strategy, localisation exceptions and deferred
  dependency verification. Update both in the same change when commands,
  pins or module rules change.
- Nothing is published from this subproject today; the ui-components
  `0.1.0` artifacts are the only released dependency pin.
