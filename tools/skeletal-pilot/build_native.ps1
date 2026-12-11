# 可复现构建骨骼光栅化 DLL。溯源记录见 spine-animation-stash/animation-plan.md。
# 用法：powershell -File tools/skeletal-pilot/build_native.ps1 [-Install]
#   默认输出到 spine-animation-stash/native-build/out/；-Install 才覆写顶层已验收产物。
param([switch]$Install)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stash = Join-Path (Split-Path -Parent $repo) 'spine-animation-stash'
$zig = Join-Path $stash 'native-tools\ziglang\zig.exe'
$out = Join-Path $stash 'native-build\out'
$tmp = Join-Path $out 'tmp'
New-Item -ItemType Directory $tmp -Force | Out-Null

# 构建缓存与临时文件全部指向工作区，避免污染系统目录。
$env:TEMP = $tmp
$env:TMP = $tmp
$env:ZIG_GLOBAL_CACHE_DIR = Join-Path $tmp 'zig-cache'

$dll = Join-Path $out 'skeletal_pixels_v2.dll'
& $zig cc -O3 -ffp-contract=off -shared (Join-Path $repo 'game\skeletal_pixels.c') -o $dll
if ($LASTEXITCODE) { throw "zig cc exited $LASTEXITCODE" }

Get-FileHash $dll -Algorithm SHA256 | Format-List Hash, Path
if ($Install) {
    Copy-Item $dll (Join-Path $stash 'skeletal_pixels_v2.dll') -Force
}