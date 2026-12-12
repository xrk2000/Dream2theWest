#requires -Version 7.2
# Default to a read-only inventory. -Archives selects verified duplicate trees
# instead of caches. Run only while builds, tests and packaged probes are idle.
[CmdletBinding()]
param([switch]$Apply, [switch]$Archives)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$workspace = Split-Path -Parent $repo
$stash = Join-Path $workspace 'spine-animation-stash'
if (-not (Test-Path -LiteralPath (Join-Path $repo 'game/app.py') -PathType Leaf)) {
    throw 'Run the version of this script inside the game repository.'
}

function Assert-LocalPath([string]$Path) {
    $absolute = [IO.Path]::GetFullPath($Path)
    if (-not $absolute.StartsWith($workspace + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Outside workspace: $absolute"
    }
    $item = Get-Item -LiteralPath $absolute -Force
    while ($item) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link: $item" }
        if ($item.FullName.Equals($workspace, [StringComparison]::OrdinalIgnoreCase)) { return }
        $item = if ($item -is [IO.DirectoryInfo]) { $item.Parent } else { $item.Directory }
    }
    throw "Unresolved parent: $absolute"
}

function Get-CheckedTree([string]$Path) {
    Assert-LocalPath $Path
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push([IO.DirectoryInfo]::new($Path))
    $files = [Collections.Generic.List[IO.FileInfo]]::new()
    while ($pending.Count) {
        foreach ($entry in $pending.Pop().EnumerateFileSystemInfos()) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link: $entry" }
            if ($entry -is [IO.DirectoryInfo]) { $pending.Push($entry) }
            else { $files.Add($entry) }
        }
    }
    return ,$files
}

function Test-ArchiveCopy($Files, $Path, $Archive, $Prefix) {
    if (-not (Test-Path -LiteralPath $Archive -PathType Leaf)) { return $false }
    Assert-LocalPath $Archive
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $names = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($entry in $zip.Entries) {
            if ($entry.Name -and $entry.FullName.StartsWith($Prefix)) {
                if (-not $names.Add($entry.FullName)) { return $false }
            }
        }
        if (-not $names.Count -or $names.Count -ne $Files.Count) { return $false }
        foreach ($file in $Files) {
            $name = $Prefix + [IO.Path]::GetRelativePath($Path, $file.FullName).Replace('\','/')
            $entry = $zip.GetEntry($name)
            if (-not $entry -or $entry.Length -ne $file.Length) { return $false }
            $stored = $entry.Open()
            try { $expected = [Security.Cryptography.SHA256]::HashData($stored) }
            finally { $stored.Dispose() }
            $disk = $file.OpenRead()
            try { $actual = [Security.Cryptography.SHA256]::HashData($disk) }
            finally { $disk.Dispose() }
            if ([Convert]::ToHexString($expected) -ne [Convert]::ToHexString($actual)) {
                return $false
            }
        }
        return $true
    } finally { $zip.Dispose() }
}

function Invoke-TreeCleanup([string]$Path, [string]$Archive, [string]$Prefix) {
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) { return }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if ($resolved -ne [IO.Path]::GetFullPath($Path)) { throw "Unexpected path: $resolved" }
    $files = Get-CheckedTree $resolved
    $bytes = 0L
    foreach ($file in $files) { $bytes += $file.Length }
    $action = 'Preview'
    if ($Archive -and -not (Test-ArchiveCopy $files $resolved $Archive $Prefix)) {
        $action = 'Keep-Unverified'
    } elseif ($Apply) {
        Assert-LocalPath $resolved
        Remove-Item -LiteralPath $resolved -Recurse -Force
        $action = 'Removed'
    }
    [pscustomobject]@{ Action=$action; Files=$files.Count; Bytes=$bytes
        Tree=[IO.Path]::GetRelativePath($workspace,$resolved) }
}

if ($Archives) {
    if (Get-Process -Name probe,pyinstaller -ErrorAction SilentlyContinue) { throw 'Probe or build active' }
    $probes = Join-Path $stash 'probes'
    if (Test-Path -LiteralPath $probes) {
        Assert-LocalPath $probes
        foreach ($run in Get-ChildItem -LiteralPath $probes -Directory) {
            if ($run.Name -notmatch '^windows-probe-(monster-)?\d{8}-\d{6}$') { continue }
            foreach ($variant in 'baseline','pilot') {
                $stage = Join-Path $run.FullName $variant
                Invoke-TreeCleanup (Join-Path $stage 'probe') (Join-Path $stage 'probe.zip') 'probe/'
            }
            Invoke-TreeCleanup (Join-Path $run.FullName 'pilot-assets') (Join-Path $run.FullName 'pilot/probe.zip') 'probe/assets/'
        }
    }
    $build = Join-Path $repo 'build'
    if (Test-Path -LiteralPath $build) {
        Assert-LocalPath $build
        foreach ($run in Get-ChildItem -LiteralPath $build -Directory) {
            if ($run.Name -notmatch '^skeletal-\d{8}-\d{6}$') { continue }
            $zip = Join-Path $repo "dist/$($run.Name)/zmxy1_pygame.zip"
            Invoke-TreeCleanup (Join-Path $run.FullName 'assets') $zip 'zmxy1_pygame/assets/'
        }
    }
} else {
    foreach ($relative in @('__pycache__','game/__pycache__','game/stages/__pycache__',
        'tests/__pycache__','tools/skeletal-pilot/__pycache__','tools/swf_rig/__pycache__',
        'third_party/rigby2d/rigby2d/__pycache__','.skeletal-test-cache','.pytest_cache')) {
        Invoke-TreeCleanup (Join-Path $repo $relative)
    }
    foreach ($relative in @('monster-pilot/batch1/__pycache__','zig-cache',
        'native-build/global-cache','native-build/local-cache','native-build/out/tmp/zig-cache',
        'native-build/recheck/zig-cache')) {
        Invoke-TreeCleanup (Join-Path $stash $relative)
    }
}
