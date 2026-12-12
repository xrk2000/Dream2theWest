param([Parameter(Mandatory)][string]$ReleaseDir)
$ErrorActionPreference='Stop'
$d=(Resolve-Path -LiteralPath $ReleaseDir).Path
$exe="$d/zmxy1_pygame/zmxy1_pygame.exe"
$old = @($env:PATH, $env:PYTHONHOME, $env:PYTHONPATH, $env:PYTHONNOUSERSITE)
try {
$env:PATH="$env:SystemRoot\system32;$env:SystemRoot"
$env:PYTHONHOME=$null
$env:PYTHONPATH=$null
$env:PYTHONNOUSERSITE="1"
foreach($case in 'menu','battle','chapter','equipment') {
 $opts=@('--headless','--no-audio','--screenshot',('"' + "$d/$case.png" + '"'))
 if ($case -eq 'menu') { $opts+=@('--no-loading','--seconds','0.25') }
 if ($case -eq 'battle') { $opts+=@('--battle','--level-id','1-3','--level','30','--warp','4008','--demo','--seconds','10','--loading') }
 if ($case -eq 'chapter') { $opts+=@('--battle','--level-id','3-1','--demo','--seconds','2','--no-loading') }
 if ($case -eq 'equipment') { $opts=@('--loading','--check-equipment',('"' + "$d/equipment.json" + '"')) }
 $p=Start-Process -FilePath $exe -ArgumentList $opts -WorkingDirectory $d -WindowStyle Hidden -PassThru
 if (!$p.WaitForExit(45000)) {throw "timeout $case"}
 if($p.ExitCode -ne 0){ throw "$case exited $($p.ExitCode)" }
 if ($case -eq 'equipment') {
    $result = Get-Content -LiteralPath "$d/equipment.json" -Raw | ConvertFrom-Json
    if ($result.rig -ne 'monster/6/hit2' -or $result.changes.Count -ne 4) { throw 'Equipment check failed' }
    Get-Item "$d/equipment.json" | Select-Object Name,Length
 } else {
    Get-Item "$d/$case.png" | Select-Object Name,Length
 }
}
} finally {
 $env:PATH, $env:PYTHONHOME, $env:PYTHONPATH, $env:PYTHONNOUSERSITE = $old
}
