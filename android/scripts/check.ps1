# Windows convenience wrapper around scripts/check.sh (CI uses the bash script).
# Honors JAVA_HOME/ANDROID_HOME; fills them from the usual local locations.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not $env:ANDROID_HOME) {
    $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
    if (Test-Path $sdk) { $env:ANDROID_HOME = $sdk }
}
if (-not $env:ANDROID_HOME) { throw 'ANDROID_HOME is not set and no SDK was found at %LOCALAPPDATA%\Android\Sdk' }

if (-not $env:JAVA_HOME) {
    $jdk = Get-ChildItem (Join-Path $env:USERPROFILE '.gradle\jdks') -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName 'bin\java.exe') } |
        Select-Object -First 1
    if ($jdk) { $env:JAVA_HOME = $jdk.FullName }
}
if (-not $env:JAVA_HOME -and -not (Get-Command java -ErrorAction SilentlyContinue)) {
    throw 'No JDK found: set JAVA_HOME (JDK 17+) or put java on PATH'
}

& "$PWD\gradlew.bat" assembleDebug lintDebug testDebugUnitTest
exit $LASTEXITCODE
