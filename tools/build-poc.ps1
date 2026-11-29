param(
    [Parameter(Mandatory=$true)][string]$SdkPath,
    [Parameter(Mandatory=$true)][string]$NdkPath,
    [Parameter(Mandatory=$true)][string]$CMakePath,
    [Parameter(Mandatory=$true)][string]$GradlePath,
    [switch]$Offline
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$sdk = (Resolve-Path -LiteralPath $SdkPath).Path
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$cmake = (Resolve-Path -LiteralPath $CMakePath).Path
$gradle = (Resolve-Path -LiteralPath $GradlePath).Path
$cmakeDirectory = Split-Path -Parent (Split-Path -Parent $cmake)
$ninja = Join-Path (Split-Path -Parent $cmake) 'ninja.exe'
$sdkProperty = $sdk.Replace('\','/').Replace(':','\:')
$cmakeProperty = $cmakeDirectory.Replace('\','/').Replace(':','\:')
Set-Content -LiteralPath (Join-Path $projectRoot 'local.properties') -Value "sdk.dir=$sdkProperty`ncmake.dir=$cmakeProperty" -Encoding ascii
$previousNdk = $env:ANDROID_NDK_HOME
try {
    $env:ANDROID_NDK_HOME = $ndk
    Push-Location $projectRoot
    $buildArgs = @('--no-daemon', ':app:assembleDebug', ':app:lintDebug')
    if ($Offline) { $buildArgs += '--offline' }
    & $gradle @buildArgs
    if ($LASTEXITCODE -ne 0) { throw 'Android build or lint failed' }
    & $cmake -S native -B build/recorder -G Ninja "-DCMAKE_MAKE_PROGRAM=$ninja" "-DCMAKE_TOOLCHAIN_FILE=$ndk/build/cmake/android.toolchain.cmake" -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-29 -DANDROID_STL=c++_static
    if ($LASTEXITCODE -ne 0) { throw 'Recorder configuration failed' }
    & $cmake --build build/recorder --target gameecho-record
    if ($LASTEXITCODE -ne 0) { throw 'Recorder build failed' }
    Get-FileHash -Algorithm SHA256 -LiteralPath 'app/build/outputs/apk/debug/app-debug.apk','build/recorder/gameecho-record'
} finally {
    Pop-Location
    $env:ANDROID_NDK_HOME = $previousNdk
}
