#!/usr/bin/env bash
# The one Android check: build every module, run Android lint and JVM unit
# tests (which include the OpenAPI contract guard).
#   scripts/check.sh                    # everything (CI)
#   scripts/check.sh :feature:tasks      # one module (+ what it depends on)
#
# Environment: ANDROID_HOME or ANDROID_SDK_ROOT must point at an Android SDK
# with platforms;android-37 (minor 0) and build-tools;37.0.0. JAVA_HOME must be
# a JDK 17+; when unset this script falls back to a Gradle-provisioned JDK if
# one exists, then to `java` on PATH.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -z "${ANDROID_HOME:-}" && -n "${ANDROID_SDK_ROOT:-}" ]]; then
  export ANDROID_HOME="$ANDROID_SDK_ROOT"
fi
if [[ -z "${ANDROID_HOME:-}" ]]; then
  echo "ANDROID_HOME (or ANDROID_SDK_ROOT) is not set; cannot run the Android checks." >&2
  exit 1
fi

if [[ -z "${JAVA_HOME:-}" ]]; then
  for candidate in "$HOME"/.gradle/jdks/*/; do
    if [[ -x "$candidate/bin/java" ]]; then
      export JAVA_HOME="$candidate"
      break
    fi
  done
fi
if [[ -z "${JAVA_HOME:-}" ]] && ! command -v java >/dev/null 2>&1; then
  echo "No JDK found: set JAVA_HOME (JDK 17+) or put java on PATH." >&2
  exit 1
fi

if [[ $# -gt 0 ]]; then
  tasks=()
  for module in "$@"; do
    tasks+=("$module:assembleDebug" "$module:lintDebug" "$module:testDebugUnitTest")
  done
  exec ./gradlew "${tasks[@]}"
fi
exec ./gradlew assembleDebug lintDebug testDebugUnitTest
