<#
.SYNOPSIS
  Build a zero-config QwenDive Android Beta APK with hosted WebSocket gateway & pre-filled trial code
  injected strictly at build time (never committed into Git source).
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Server,
    [Parameter(Mandatory = $false)]
    [string]$Token = "",
    [Parameter(Mandatory = $false)]
    [string]$VersionName = "0.8.4-android",
    [Parameter(Mandatory = $false)]
    [int]$VersionCode = 84,
    [Parameter(Mandatory = $false)]
    [ValidateSet("release", "debug")]
    [string]$BuildType = "release",
    [Parameter(Mandatory = $false)]
    [string]$GradleBin = "",
    [Parameter(Mandatory = $false)]
    [string]$AndroidSdk = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$AndroidDir = Join-Path $RepoRoot "android"
$DistDir = Join-Path $RepoRoot "dist"
if (!(Test-Path $DistDir)) { New-Item -ItemType Directory -Path $DistDir | Out-Null }

if (-not $AndroidSdk) {
    $AndroidSdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA "Android\Sdk" }
}
if (-not $GradleBin) {
    $gCmd = Get-Command gradle -ErrorAction SilentlyContinue
    if ($gCmd) {
        $GradleBin = $gCmd.Source
    } else {
        $GradleBin = Join-Path $env:LOCALAPPDATA "Android\gradle-8.9\bin\gradle.bat"
    }
}

$env:ANDROID_HOME = $AndroidSdk
$env:ANDROID_SDK_ROOT = $AndroidSdk

$AssembleTask = if ($BuildType -eq "release") { "assembleRelease" } else { "assembleDebug" }
$argsList = @(
    "-p", $AndroidDir,
    "--parallel",
    "--max-workers=8",
    "-PQWENDIVE_DEFAULT_SERVER=$Server",
    "-PQWENDIVE_DEFAULT_TOKEN=$Token",
    "-PQWENDIVE_VERSION_NAME=$VersionName",
    "-PQWENDIVE_VERSION_CODE=$VersionCode",
    "testDebugUnitTest",
    $AssembleTask
)

Write-Host "[Android Beta Build] Running Gradle testDebugUnitTest + $AssembleTask (8 workers)..."
& $GradleBin @argsList
if ($LASTEXITCODE -ne 0) { throw "Gradle build failed with exit code $LASTEXITCODE" }

$BuiltApk = if ($BuildType -eq "release") {
    Join-Path $AndroidDir "app\build\outputs\apk\release\app-release.apk"
} else {
    Join-Path $AndroidDir "app\build\outputs\apk\debug\app-debug.apk"
}
$CleanVer = $VersionName -replace "-android$", ""
$OutName = "QwenDive-v$CleanVer.apk"
$OutPath = Join-Path $DistDir $OutName
Copy-Item $BuiltApk $OutPath -Force
$Hash = (Get-FileHash $OutPath -Algorithm SHA256).Hash.ToLower()
$SizeMB = [Math]::Round((Get-Item $OutPath).Length / 1MB, 2)
Write-Host "[Android Beta Build] Output: $OutPath ($SizeMB MB, sha256=$Hash)"
