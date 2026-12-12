# Three windowed probe runs per variant stage dir; saves the stdout JSON of each
# as window{1,2,3}.json beside the exe (migration.py gate input).
#
# Robustness (2026-12-12 review):
#  - `@(& $exe --window)` forces an array so a single-line JSON (welcome message
#    disabled) is not mistaken for a char array; empty output is a hard error.
#  - All three runs are collected and validated (window=true, variant matches the
#    stage dir, identical scene identity) BEFORE anything is written, so a partial
#    or mixed old/new set never reaches the gate.
#  - Stale window*.json (incl. legacy hyphenated window-1.json) are removed just
#    before writing, so a re-run in the same dir cannot leave >3 samples.
# Usage: .\run_windows.ps1 -Stage <dir> [-Times 3]
param(
    [Parameter(Mandatory = $true)][string]$Stage,
    [int]$Times = 3
)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $Stage 'probe/probe.exe'
if (-not (Test-Path $exe)) { throw "Missing $exe" }
$variant = (Get-Item $Stage).Name   # 'baseline' or 'pilot'

$parsed = @()
$raw = @()
for ($i = 1; $i -le $Times; $i++) {
    $lines = @(& $exe --window)
    if ($LASTEXITCODE) { throw "window run $i exited $LASTEXITCODE" }
    if ($lines.Count -eq 0) { throw "window run $i produced no output" }
    $json = $lines[-1]
    $result = $json | ConvertFrom-Json
    if ($result.window -ne $true) { throw "window run $i not a window report" }
    if ($result.variant -ne $variant) {
        throw "window run $i variant '$($result.variant)' != stage '$variant'"
    }
    $parsed += $result
    $raw += $json
    "window$i p95=$($result.p95_frame_ms) peak=$($result.peak_working_set_bytes)"
}

# 三轮齐备且场景一致才落盘。
$ident = $parsed | ForEach-Object { "$($_.monster)/$($_.action)/$($_.frames)" } |
    Select-Object -Unique
if (@($ident).Count -ne 1) { throw "window runs have inconsistent scene identity" }

Get-ChildItem -LiteralPath $Stage -Filter 'window*.json' -File | Remove-Item -Force
for ($i = 0; $i -lt $raw.Count; $i++) {
    $raw[$i] | Set-Content (Join-Path $Stage "window$($i + 1).json") -Encoding utf8
}
"wrote $($raw.Count) window reports to $Stage (variant=$variant)"