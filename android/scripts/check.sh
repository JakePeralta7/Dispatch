#!/usr/bin/env bash
# The one Android check: build every module, run Android lint and JVM unit
# tests (which include the OpenAPI contract guard and the Robolectric Compose
# accessibility gate), and compile-gate the instrumented androidTest sources
# (connected tests run on the dedicated-device weekly/manual policy instead).
#   scripts/check.sh                    # everything (CI)
#   scripts/check.sh :feature:tasks      # one module (+ what it depends on)
#
# Environment: ANDROID_HOME or ANDROID_SDK_ROOT must point at an Android SDK
# with platforms;android-37.1 and build-tools;37.0.0. JAVA_HOME is honored when
# set; otherwise this script prefers Android Studio's bundled JBR, then `java`
# on PATH. The build compiles to JVM target 17 without a Gradle toolchain, so
# the JDK that runs Gradle is never downloaded or auto-provisioned.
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
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      # Windows path for the JVM, MSYS path for the existence check.
      if [[ -x "/c/Program Files/Android/Android Studio/jbr/bin/java" ]]; then
        export JAVA_HOME='C:\Program Files\Android\Android Studio\jbr'
      fi
      ;;
    Darwin)
      studio_jbr="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
      if [[ -x "$studio_jbr/bin/java" ]]; then export JAVA_HOME="$studio_jbr"; fi
      ;;
    *)
      for studio_jbr in /opt/android-studio/jbr /usr/local/android-studio/jbr "$HOME/android-studio/jbr"; do
        if [[ -x "$studio_jbr/bin/java" ]]; then
          export JAVA_HOME="$studio_jbr"
          break
        fi
      done
      ;;
  esac
fi
if [[ -z "${JAVA_HOME:-}" ]] && ! command -v java >/dev/null 2>&1; then
  echo "No JDK found: set JAVA_HOME (JDK 17+), install Android Studio, or put java on PATH." >&2
  exit 1
fi

if [[ $# -gt 0 ]]; then
  tasks=()
  for module in "$@"; do
    tasks+=(
      "$module:assembleDebug"
      "$module:assembleDebugAndroidTest"
      "$module:lintDebug"
      "$module:testDebugUnitTest"
    )
  done
  exec ./gradlew "${tasks[@]}"
fi
exec ./gradlew assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest
