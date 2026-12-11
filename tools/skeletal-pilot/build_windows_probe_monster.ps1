# Build two PyInstaller onedir probe packages for the monster/6 hit2 pilot:
# baseline (old hit2 PNGs) vs pilot (PNGs excluded, vendored rig + export).
# Stash root: SKELETAL_STASH env, else <repo parent>/spine-animation-stash.
# Each EXE run's stdout JSON is archived as <variant>.result.json.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stash = if ($env:SKELETAL_STASH) { $env:SKELETAL_STASH } else { Join-Path (Split-Path -Parent $repo) 'spine-animation-stash' }
$python = Join-Path $repo '.venv/Scripts/python.exe'
$work = Join-Path $stash ('windows-probe-monster-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$null = New-Item -ItemType Directory $work
$pilotAssets = Join-Path $work 'pilot-assets'
# 怪物/动作可经 PROBE_MONSTER 覆盖（默认 6/hit2）。
$monster = if ($env:PROBE_MONSTER) { $env:PROBE_MONSTER } else { '6' }
$action = 'hit2'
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
$export = Join-Path $stash 'monster-pilot/export'
foreach ($ext in @('json', 'atlas', 'png')) {
    Copy-Item -LiteralPath (Join-Path $export "$base.$ext") -Destination $payload
}
$cfgSource = if ($monster -eq '6') {
    Join-Path $stash 'monster-pilot/monster-pilot.json'
} else {
    Join-Path $stash "monster-pilot/monster-pilot-$monster.json"
}
$config = Get-Content -LiteralPath $cfgSource -Raw | ConvertFrom-Json
$config.runtime = 'runtime'
$config.library = 'skeletal_pixels_v2.dll'
$config.skeleton = "$base.json"
$config.atlas = "$base.atlas"
$config | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $payload 'monster-pilot.json') -Encoding utf8

$env:PROBE_MONSTER = $monster
$env:PROBE_ACTION = $action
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
        '--add-data', "$assets;assets", '--add-data', "$(Join-Path $repo 'data');data"
    )
    if ($variant -eq 'pilot') { $buildArgs += @('--add-data', "$payload;pilot") }
    $buildArgs += Join-Path $PSScriptRoot 'probe_monster.py'
    & $python @buildArgs
    if ($LASTEXITCODE) { throw "$variant build exited $LASTEXITCODE" }
    $exe = Join-Path $stage 'probe/probe.exe'
    $packagedOld = Test-Path (Join-Path $stage "probe/assets/sprites/monster/$monster/$action/frame_000.png")
    if ($packagedOld -ne ($variant -eq 'baseline')) { throw 'Unexpected packaged PNG state' }
    & $exe | Tee-Object -FilePath (Join-Path $stage ($variant + '.result.json'))
    if ($LASTEXITCODE) { throw "$variant probe exited $LASTEXITCODE" }
    $zip = Join-Path $stage 'probe.zip'
    & $python -m zipfile -c $zip (Join-Path $stage 'probe')
    if ($LASTEXITCODE) { throw "$variant ZIP exited $LASTEXITCODE" }
    "$variant compressed_bytes=$((Get-Item -LiteralPath $zip).Length)"
}