# Dispatch Android client

`android/` is the native Android client (Kotlin + Jetpack Compose,
Android-only, minSdk 33). It talks to the same `/api/v1` REST and WebSocket
API as the web app and is built with a fixed Gradle module graph (`:app`,
`:core`, `:server`, `:feature:*`, `:devtools`) documented in
[`../../android/README.md`](../../android/README.md) and checked by
`android/scripts/check.sh`.

The M0 slice covers manual server setup (URL + `dsp_` API token, sealed with
Android Keystore), project and task browsing, and realtime activity hints;
push, inbox, approvals, search and offline support are M1. API tokens are
created from the web UI (Settings -> API tokens, session-only) and the
token-entry screen is `FLAG_SECURE`. Cleartext HTTP is allowed only for
private/lab hosts, so an emulator can reach the compose stack at
`http://10.0.2.2:8888` (or `:8080`).

The Android CI job is path-filtered on `android/**` and
`contracts/openapi-v1.json` and runs `android/scripts/check.sh`
(`assembleDebug`, `lintDebug`, `testDebugUnitTest`, including an OpenAPI
contract guard and the JVM Robolectric Compose accessibility gate, plus
`assembleDebugAndroidTest` to compile-gate the instrumented suites). The
weekly/manual `.github/workflows/android-instrumented.yml` schedule is the
explicit dedicated-emulator policy for `connectedDebugAndroidTest` (see
[`toolchain.md`](toolchain.md)). No Firebase configuration exists in M0.

- Toolchain and pins: [`toolchain.md`](toolchain.md)
- Subproject README: [`../../android/README.md`](../../android/README.md)
- Package-local agent guide: [`../../android/AGENTS.md`](../../android/AGENTS.md)
