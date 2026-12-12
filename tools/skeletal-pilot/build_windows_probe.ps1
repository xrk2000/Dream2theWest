# Build two PyInstaller onedir probe packages: baseline (old PNGs) vs the
# skeletal pilot (old jump2 PNGs excluded, replacement assets + runtime + DLL).
# Stash root: SKELETAL_STASH env var, else <repo parent>/spine-animation-stash.
# Each EXE run's stdout JSON is archived as <variant>.result.json (P4).
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stash = if ($env:SKELETAL_STASH) { $env:SKELETAL_STASH } else { Join-Path (Split-Path -Parent $repo) 'spine-animation-stash' }
$python = Join-Path $repo '.venv/Scripts/python.exe'
$probes = Join-Path $stash 'probes'
$null = New-Item -ItemType Directory -Path $probes -Force
$work = Join-Path $probes ('windows-probe-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$null = New-Item -ItemType Directory $work
$pilotAssets = Join-Path $work 'pilot-assets'
$oldFrames = Join-Path $repo 'assets/sprites/wukong/jump2'
robocopy (Join-Path $repo 'assets') $pilotAssets /E /XD $oldFrames /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw "Robocopy exited $LASTEXITCODE" }
if (Test-Path (Join-Path $pilotAssets 'sprites/wukong/jump2')) {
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
$sourcePilot = Join-Path $stash 'original-pilot'
foreach ($file in @('after.json', 'after.atlas', 'after.png')) {
    Copy-Item -LiteralPath (Join-Path $sourcePilot $file) -Destination $payload
}
$config = Get-Content -LiteralPath (Join-Path $sourcePilot 'game-pilot.json') -Raw | ConvertFrom-Json
$config.runtime = 'runtime'
$config.library = 'skeletal_pixels_v2.dll'
$config | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $payload 'game-pilot.json') -Encoding utf8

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
    $buildArgs += Join-Path $PSScriptRoot 'windows_release_probe.py'
    & $python @buildArgs
    if ($LASTEXITCODE) { throw "$variant build exited $LASTEXITCODE" }
    $exe = Join-Path $stage 'probe/probe.exe'
    $packagedOld = Test-Path (Join-Path $stage 'probe/assets/sprites/wukong/jump2/frame_000.png')
    if ($packagedOld -ne ($variant -eq 'baseline')) { throw 'Unexpected packaged PNG state' }
    & $exe | Tee-Object -FilePath (Join-Path $stage ($variant + '.result.json'))
    if ($LASTEXITCODE) { throw "$variant probe exited $LASTEXITCODE" }
    $zip = Join-Path $stage 'probe.zip'
    & $python -m zipfile -c $zip (Join-Path $stage 'probe')
    if ($LASTEXITCODE) { throw "$variant ZIP exited $LASTEXITCODE" }
    "$variant compressed_bytes=$((Get-Item -LiteralPath $zip).Length)"
}