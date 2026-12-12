# Build two PyInstaller onedir probe packages for the monster/6 hit2 pilot:
# baseline (old hit2 PNGs) vs pilot (PNGs excluded, vendored rig + export).
# Stash root: SKELETAL_STASH env, else <repo parent>/spine-animation-stash.
# Each EXE run's stdout JSON is archived as <variant>.result.json.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stash = if ($env:SKELETAL_STASH) { $env:SKELETAL_STASH } else { Join-Path (Split-Path -Parent $repo) 'spine-animation-stash' }
$python = Join-Path $repo '.venv/Scripts/python.exe'
$probes = Join-Path $stash 'probes'
$null = New-Item -ItemType Directory -Path $probes -Force
$work = Join-Path $probes ('windows-probe-monster-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$null = New-Item -ItemType Directory $work
$pilotAssets = Join-Path $work 'pilot-assets'
# 怪物/动作可经 PROBE_MONSTER 覆盖（默认 6/hit2）。
$monster = if ($env:PROBE_MONSTER) { $env:PROBE_MONSTER } else { '6' }
$action = if ($env:PROBE_ACTION) { $env:PROBE_ACTION } else { 'hit2' }
$base = "monster${monster}_${action}"
$excluded = Join-Path $repo "assets/sprites/monster/$monster/$action"
robocopy (Join-Path $repo 'assets') $pilotAssets /E /XD $excluded /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw "Robocopy exited $LASTEXITCODE" }
if (Test-Path (Join-Path $pilotAssets "sprites/monster/$monster/$action")) {
    throw 'Excluded sprites unexpectedly copied'
}
$payload = Join-Path $work 'payload'
$runtime = Join-Path $payload 'runtime'
$null = New-Item -ItemType Directory $runtime -Force
Copy-Item -LiteralPath (Join-Path $repo 'third_party/rigby2d/rigby2d') -Destination $runtime -Recurse
foreach ($license in @('LICENSE-APACHE', 'LICENSE-MIT', 'THIRD_PARTY_NOTICES.md')) {
    Copy-Item -LiteralPath (Join-Path $repo "third_party/rigby2d/$license") -Destination $payload
}
Copy-Item -LiteralPath (Join-Path $stash 'skeletal_pixels_v2.dll') -Destination $payload
$export = if ($env:PROBE_EXPORT) { (Resolve-Path -LiteralPath $env:PROBE_EXPORT).Path } else { Join-Path $stash 'monster-pilot/experiments/export' }
foreach ($ext in @('json', 'atlas', 'png')) {
    Copy-Item -LiteralPath (Join-Path $export "$base.$ext") -Destination $payload
}
$cfgSource = if ($env:PROBE_CFG) {
    (Resolve-Path -LiteralPath $env:PROBE_CFG).Path
} elseif ($monster -eq '6') {
    Join-Path $stash 'monster-pilot/experiments/monster-pilot.json'
} else {
    Join-Path $stash "monster-pilot/experiments/monster-pilot-$monster.json"
}
$config = Get-Content -LiteralPath $cfgSource -Raw | ConvertFrom-Json
$config.runtime = 'runtime'
$config.library = 'skeletal_pixels_v2.dll'
$config.skeleton = "$base.json"
$config.atlas = "$base.atlas"
$config | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $payload 'monster-pilot.json') -Encoding utf8

if ($config.clip -ne "monster/$monster/$action") { throw 'Config mismatch' }
$scene = Join-Path $work 'scene.json'
@{monster=[int]$monster; action=$action} | ConvertTo-Json | Set-Content $scene -Encoding utf8
foreach ($variant in @('baseline', 'pilot')) {
    $stage = Join-Path $work $variant
    $null = New-Item -ItemType Directory $stage
    $assets = Join-Path $repo 'assets'
    if ($variant -eq 'pilot') { $assets = $pilotAssets }
    $buildArgs = @(
        '-m', 'PyInstaller', '--noconfirm', '--console', '--log-level', 'WARN',
        '--name', 'probe', '--contents-directory', '.', '--paths', $repo,
        '--distpath', $stage, '--workpath', (Join-Path $stage 'build'), '--specpath', $stage,
        '--exclude-module', 'numpy', '--exclude-module', 'yaml',
        '--add-data', "$scene;.", '--add-data', "$assets;assets", '--add-data', "$(Join-Path $repo 'data');data"
    )
    if ($variant -eq 'pilot') { $buildArgs += @('--add-data', "$payload;pilot") }
    $buildArgs += Join-Path $PSScriptRoot 'probe_monster.py'
    & $python @buildArgs
    if ($LASTEXITCODE) { throw "$variant build exited $LASTEXITCODE" }
    $exe = Join-Path $stage 'probe/probe.exe'
    $packagedOld = Test-Path (Join-Path $stage "probe/assets/sprites/monster/$monster/$action/frame_000.png")
    if ($packagedOld -ne ($variant -eq 'baseline')) { throw 'Unexpected packaged PNG state' }
    $lines = @(& $exe)
    if ($LASTEXITCODE) { throw "$variant probe exited $LASTEXITCODE" }
    $result = $lines[-1] | ConvertFrom-Json
    if ($result.monster -ne $monster -or $result.action -ne $action) { throw 'Scene mismatch' }
    $lines[-1] | Set-Content (Join-Path $stage ($variant + '.result.json')) -Encoding utf8
    $zip = Join-Path $stage 'probe.zip'
    & $python -m zipfile -c $zip (Join-Path $stage 'probe')
    if ($LASTEXITCODE) { throw "$variant ZIP exited $LASTEXITCODE" }
    "$variant compressed_bytes=$((Get-Item -LiteralPath $zip).Length)"
}
"work=$work"
