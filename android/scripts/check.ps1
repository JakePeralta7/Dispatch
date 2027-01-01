# Windows convenience wrapper around scripts/check.sh (CI uses the bash script).
# Honors JAVA_HOME/ANDROID_HOME; otherwise uses Android Studio's bundled JBR and
# the default SDK location. No JDK is downloaded.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not $env:ANDROID_HOME) {
    $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
    if (Test-Path $sdk) { $env:ANDROID_HOME = $sdk }
}
if (-not $env:ANDROID_HOME) { throw 'ANDROID_HOME is not set and no SDK was found at %LOCALAPPDATA%\Android\Sdk' }

if (-not $env:JAVA_HOME) {
    $studioJbr = Join-Path $env:ProgramFiles 'Android\Android Studio\jbr'
    if (Test-Path (Join-Path $studioJbr 'bin\java.exe')) { $env:JAVA_HOME = $studioJbr }
}
if (-not $env:JAVA_HOME -and -not (Get-Command java -ErrorAction SilentlyContinue)) {
    throw 'No JDK found: set JAVA_HOME (JDK 17+), install Android Studio, or put java on PATH'
}

& "$PWD\gradlew.bat" assembleDebug assembleDebugAndroidTest lintDebug testDebugUnitTest
exit $LASTEXITCODE
