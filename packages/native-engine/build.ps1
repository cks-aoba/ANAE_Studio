# ANAE native engine · reproducible build (M2.5-05a, distribution step M2.5-05b)
#
# Builds the Windows native runner/self-check, the Windows shared library used by
# the M2.5-06 Python ctypes binding, and the wasm32-wasi engine used by the
# Chrome AudioWorklet host. All binaries go to
#   work/m2-5-native-engine/build/
# The M2.5-05b distribution step also copies THIRD_PARTY_NOTICES.md next to the
# binaries and records its SHA-256 (skipped with a recorded note when the file
# does not exist yet).
# Intermediates and the Zig cache go to the shared local area
#   .migration-local/build/native-engine
#
# Pinned dependencies (see README.md §1). Set ANAE_ZIG and ANAE_MINIAUDIO_DIR to
# use a different checkout; the default keeps the workspace copy this project was
# developed against, so existing machines keep working without a change.
#   Zig 0.15.2:        $env:ANAE_ZIG           = path to zig.exe
#   miniaudio 0.11.26: $env:ANAE_MINIAUDIO_DIR = directory with miniaudio.h/.c
#
# Run from anywhere:
#   powershell -File packages/native-engine/build.ps1
$ErrorActionPreference = 'Continue'  # native stderr is a normal diagnostic on Windows PowerShell 5.1
$PSNativeCommandUseErrorActionPreference = $false

$here = $PSScriptRoot
$repo = (Resolve-Path (Join-Path $here '..\..')).Path
$workspace = (Resolve-Path (Join-Path $repo '..')).Path
$nativeDsp = Join-Path $workspace 'anae-m2-5-native-dsp'
$zig = if ($env:ANAE_ZIG) { $env:ANAE_ZIG } else { Join-Path $nativeDsp '.m25-local\zig-wheel\ziglang\zig.exe' }
$miniaudio = if ($env:ANAE_MINIAUDIO_DIR) { $env:ANAE_MINIAUDIO_DIR } else { Join-Path $nativeDsp '.m25-local\miniaudio' }
$source = Join-Path $here 'src'
$include = Join-Path $here 'include'

$buildDir = Join-Path $repo 'work\m2-5-native-engine\build'
$objDir = Join-Path $repo '.migration-local\build\native-engine'
$logDir = Join-Path $repo 'work\m2-5-native-engine\logs'
New-Item -ItemType Directory -Force -Path $buildDir, $objDir, $logDir | Out-Null
$env:ZIG_GLOBAL_CACHE_DIR = Join-Path $repo '.migration-local\zig-cache'

if (-not (Test-Path -LiteralPath $zig)) {
    throw ("Zig 0.15.2 was not found at $zig. Download the 0.15.2 Windows x86_64 " +
           "archive from https://ziglang.org/download/ , unpack it, and set " +
           "`$env:ANAE_ZIG to the zig.exe path (see packages/native-engine/README.md §1).")
}
if (-not (Test-Path -LiteralPath (Join-Path $miniaudio 'miniaudio.h'))) {
    throw ("miniaudio 0.11.26 was not found at $miniaudio. Fetch miniaudio.h and " +
           "miniaudio.c at commit 877ea4a7c2601c7b0f2a44e83dfac42e6470fea6 and set " +
           "`$env:ANAE_MINIAUDIO_DIR to that directory (see packages/native-engine/README.md §1).")
}
if (-not (Test-Path -LiteralPath (Join-Path $miniaudio 'miniaudio.c'))) {
    throw "miniaudio.c is missing at $miniaudio (expected the 2-line implementation wrapper)."
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$log = Join-Path $logDir "windows-native-build-$stamp.log"
$zigVersion = (& $zig version | Select-Object -First 1)

$defs = @('-DMA_NO_DEVICE_IO', '-DMA_NO_ENCODING', '-DMA_NO_DECODING', '-DMA_NO_ENGINE', '-DMA_NO_RESOURCE_MANAGER')

function Run([string]$label, [string[]]$argv) {
    "[$label] zig $($argv -join ' ')" | Tee-Object -FilePath $log -Append
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $output = & $zig @argv 2>&1
    $code = $LASTEXITCODE
    $watch.Stop()
    $output | Tee-Object -FilePath $log -Append
    "[$label] exit=$code elapsedMs=$($watch.ElapsedMilliseconds)" | Tee-Object -FilePath $log -Append
    if ($code -ne 0) { throw "$label failed with exit code $code" }
}

"# ANAE native engine build" | Tee-Object -FilePath $log
"timestamp=$(Get-Date -Format o) host=$([System.Environment]::MachineName) os=$([System.Environment]::OSVersion.VersionString)" | Tee-Object -FilePath $log -Append
"zig=$zigVersion node=$(node --version) repo=$repo" | Tee-Object -FilePath $log -Append
"miniaudio=$miniaudio" | Tee-Object -FilePath $log -Append

$winCc = @('-target', 'x86_64-windows-gnu', '-O2') + $defs
$winCxx = @('c++', '-target', 'x86_64-windows-gnu', '-std=c++20', '-O2') + $defs + @("-I$miniaudio", "-I$include")
$wasmDefs = $defs + @('-DMA_NO_THREADING')
$wasmCc = @('-target', 'wasm32-wasi', '-O2') + $wasmDefs
$wasmCxx = @('c++', '-target', 'wasm32-wasi', '-std=c++20', '-O2', '-fno-exceptions') + $wasmDefs + @("-I$miniaudio", "-I$include")

# 1) Windows objects.
Run 'miniaudio-win-o' (@('cc') + $winCc + @('-c', (Join-Path $miniaudio 'miniaudio.c'), '-o', (Join-Path $objDir 'miniaudio-win.o')))
Run 'engine-win-o' ($winCxx + @('-c', (Join-Path $source 'engine.cpp'), '-o', (Join-Path $objDir 'engine-win.o')))
Run 'engine-dll-o' ($winCxx + @('-DANE_BUILD_DLL', '-c', (Join-Path $source 'engine.cpp'), '-o', (Join-Path $objDir 'engine-dll.o')))
Run 'main-win-o' ($winCxx + @('-c', (Join-Path $source 'main.cpp'), '-o', (Join-Path $objDir 'main-win.o')))
Run 'selfcheck-win-o' ($winCxx + @('-c', (Join-Path $source 'selfcheck.cpp'), '-o', (Join-Path $objDir 'selfcheck-win.o')))

$miniaudioWin = Join-Path $objDir 'miniaudio-win.o'
$engineWin = Join-Path $objDir 'engine-win.o'
Run 'anae-native-run-exe' (@('c++', '-target', 'x86_64-windows-gnu', '-std=c++20', '-O2') + $defs + @(
    (Join-Path $objDir 'main-win.o'), $engineWin, $miniaudioWin,
    '-o', (Join-Path $buildDir 'anae-native-run.exe')))
Run 'anae-selfcheck-exe' (@('c++', '-target', 'x86_64-windows-gnu', '-std=c++20', '-O2') + $defs + @(
    (Join-Path $objDir 'selfcheck-win.o'), $engineWin, $miniaudioWin,
    '-o', (Join-Path $buildDir 'anae-selfcheck.exe')))
# Windows shared library for M2.5-06: exports the five contract functions plus
# the additive diagnostics (see include/anae_native.h). -DANE_BUILD_DLL makes
# ANE_EXPORT expand to __declspec(dllexport).
Run 'anae-native-dll' (@('c++', '-shared', '-target', 'x86_64-windows-gnu', '-std=c++20', '-O2') + $defs + @(
    (Join-Path $objDir 'engine-dll.o'), $miniaudioWin,
    '-o', (Join-Path $buildDir 'anae-native.dll')))

# 2) wasm32-wasi objects (-DMA_NO_THREADING, no C++ exceptions, no block timing:
#    the AudioWorklet host measures wall time itself).
Run 'miniaudio-wasm-o' (@('cc') + $wasmCc + @('-c', (Join-Path $miniaudio 'miniaudio.c'), '-o', (Join-Path $objDir 'miniaudio-wasm.o')))
Run 'engine-wasm-o' ($wasmCxx + @('-DANE_ENGINE_NO_TIMING', '-c', (Join-Path $source 'engine.cpp'), '-o', (Join-Path $objDir 'engine-wasm.o')))
Run 'main-wasm-o' ($wasmCxx + @('-DANE_ENGINE_NO_TIMING', '-c', (Join-Path $source 'main.cpp'), '-o', (Join-Path $objDir 'main-wasm.o')))

$miniaudioWasm = Join-Path $objDir 'miniaudio-wasm.o'
$engineWasm = Join-Path $objDir 'engine-wasm.o'
# Reactor module for AudioWorklet: exports the C ABI, no _start, memory exported.
Run 'anae-native-wasm' (@('c++', '-target', 'wasm32-wasi', '-std=c++20', '-O2', '-fno-exceptions') + $wasmDefs + @(
    '-DANE_ENGINE_NO_TIMING', '-mexec-model=reactor', $engineWasm, $miniaudioWasm,
    '-o', (Join-Path $buildDir 'anae-native.wasm'), '-Wl,--export-memory'))
# WASI command-module runner (Node/WASI or a WASI runtime executes main()).
Run 'anae-native-run-wasm' (@('c++', '-target', 'wasm32-wasi', '-std=c++20', '-O2', '-fno-exceptions') + $wasmDefs + @(
    '-DANE_ENGINE_NO_TIMING', (Join-Path $objDir 'main-wasm.o'), $engineWasm, $miniaudioWasm,
    '-o', (Join-Path $buildDir 'anae-native-run.wasm')))

# 3) Fingerprints.
$artifacts = @()
foreach ($name in @('anae-native-run.exe', 'anae-selfcheck.exe', 'anae-native.wasm', 'anae-native-run.wasm', 'anae-native.dll')) {
    $path = Join-Path $buildDir $name
    $file = Get-Item -LiteralPath $path
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
    $artifacts += [ordered]@{ name = $name; bytes = $file.Length; sha256 = $hash }
}
# 3b) Distribution notices (M2.5-05b): ship the third-party notices next to the
#     binaries and fingerprint them. The file is owned by the distribution/
#     licensing side; if it is not present yet the build succeeds and build.json
#     records that the copy was skipped.
$noticesSource = Join-Path $here 'THIRD_PARTY_NOTICES.md'
$notices = [ordered]@{
    name = 'THIRD_PARTY_NOTICES.md'
    present = $false
    source = 'packages/native-engine/THIRD_PARTY_NOTICES.md'
}
if (Test-Path -LiteralPath $noticesSource) {
    $noticesTarget = Join-Path $buildDir 'THIRD_PARTY_NOTICES.md'
    Copy-Item -LiteralPath $noticesSource -Destination $noticesTarget -Force
    $noticesFile = Get-Item -LiteralPath $noticesTarget
    $noticesHash = (Get-FileHash -LiteralPath $noticesTarget -Algorithm SHA256).Hash.ToLowerInvariant()
    $notices.present = $true
    $notices.bytes = $noticesFile.Length
    $notices.sha256 = $noticesHash
    "notices {0} {1} bytes sha256={2}" -f $notices.name, $notices.bytes, $notices.sha256 | Tee-Object -FilePath $log -Append
} else {
    "notices skipped: $noticesSource does not exist" | Tee-Object -FilePath $log -Append
}
$buildInfo = [ordered]@{
    schemaVersion = 'anae-native-build/1'
    generatedAt = (Get-Date -Format o)
    host = [System.Environment]::MachineName
    os = [System.Environment]::OSVersion.VersionString
    zig = $zigVersion
    miniaudio = '0.11.26'
    exports = @(
        'ane_engine_create', 'ane_engine_render', 'ane_engine_swap', 'ane_engine_stats', 'ane_engine_destroy',
        'ane_engine_last_error', 'ane_alloc', 'ane_free', 'ane_engine_render_allocations', 'ane_engine_plan_info'
    )
    flags = [ordered]@{
        common = $defs
        wasm = $wasmDefs
        wasmExtra = @('-fno-exceptions', '-DANE_ENGINE_NO_TIMING', '-mexec-model=reactor')
        dllExtra = @('-shared', '-DANE_BUILD_DLL')
    }
    artifacts = $artifacts
    thirdPartyNotices = $notices
}
$buildInfo | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $buildDir 'build.json') -Encoding utf8

"--- sha256 ---" | Tee-Object -FilePath $log -Append
foreach ($artifact in $artifacts) {
    "{0}  {1}  {2}" -f $artifact.sha256, $artifact.bytes, $artifact.name | Tee-Object -FilePath $log -Append
}
foreach ($artifact in $artifacts) {
    "{0}  {1}  {2}" -f $artifact.sha256, $artifact.bytes, $artifact.name
}
"build log: $log"
