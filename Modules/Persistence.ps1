Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Creates and returns the application persistence root under APPDATA.
.OUTPUTS
String path to the persistence directory.
#>
function Initialize-PEPersistenceRoot {
    $base = if ($env:APPDATA) { $env:APPDATA } else { Join-Path $HOME 'AppData\Roaming' }
    $root = Join-Path $base 'PSEverything'
    if (-not (Test-Path -LiteralPath $root)) { New-Item -ItemType Directory -Path $root | Out-Null }
    return $root
}

<#
.SYNOPSIS
Returns default application settings.
.OUTPUTS
Hashtable of default settings.
#>
function New-PEDefaultSettings {
    [ordered]@{
        Version = '0.1.0'; Theme = 'Dark'; MaxResults = 10000; DefaultSort = 'relevance'; PreviewDefault = $true
        IncludeHidden = $true; IncludeSystem = $false; FullPath = $false; AutoSaveMinutes = 5; HttpPort = 8765; HttpEnabled = $false
        Drives = @(); ExcludedPaths = @('$Recycle.Bin','System Volume Information','Windows\WinSxS')
        ShowHotkeyHints = $true; IndexRemovable = $false; IndexNetwork = $false
    }
}

<#
.SYNOPSIS
Returns built-in named filters for the sidebar.
.OUTPUTS
Array of filter objects.
#>
function New-PEDefaultFilters {
    @(
        [ordered]@{ Name='Audio'; Query='type:audio' }, [ordered]@{ Name='Video'; Query='type:video' }, [ordered]@{ Name='Images'; Query='type:image' }
        [ordered]@{ Name='Docs'; Query='type:doc' }, [ordered]@{ Name='Code'; Query='type:code' }, [ordered]@{ Name='Exes'; Query='type:exe' }
        [ordered]@{ Name='Archives'; Query='type:archive' }, [ordered]@{ Name='Bookmarks'; Query='type:bookmark' }, [ordered]@{ Name='Recent'; Query='runcount:>0' }
    )
}

<#
.SYNOPSIS
Reads settings from disk or creates defaults.
.PARAMETER Root
Persistence directory.
.OUTPUTS
Hashtable settings object.
#>
function Get-PESettings {
    param([Parameter(Mandatory)][string]$Root)
    $path = Join-Path $Root 'settings.json'
    $defaults = New-PEDefaultSettings
    $loaded = Read-PEJsonFile -Path $path -Default $defaults
    foreach ($key in $defaults.Keys) {
        if (-not $loaded.Contains($key)) { $loaded[$key] = $defaults[$key] }
    }
    Save-PESettings -Root $Root -Settings $loaded
    return $loaded
}

<#
.SYNOPSIS
Writes settings as JSON with resilient directory creation.
.PARAMETER Root
Persistence directory.
.PARAMETER Settings
Settings hashtable to write.
.OUTPUTS
None.
#>
function Save-PESettings {
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][hashtable]$Settings)
    Write-PEJsonFile -Path (Join-Path $Root 'settings.json') -Value $Settings
}

<#
.SYNOPSIS
Reads JSON safely, returning a default value when the file is absent or corrupt.
.PARAMETER Path
JSON file path.
.PARAMETER Default
Fallback value.
.OUTPUTS
Deserialized JSON as PowerShell objects or the default.
#>
function Read-PEJsonFile {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Default)
    if (-not (Test-Path -LiteralPath $Path)) { return $Default }
    try {
        $text = Get-Content -Raw -LiteralPath $Path
        if ([string]::IsNullOrWhiteSpace($text)) { return $Default }
        $obj = $text | ConvertFrom-Json -AsHashtable
        if ($null -eq $obj) { return $Default }
        return $obj
    }
    catch {
        $bad = "$Path.corrupt.$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
        Move-Item -LiteralPath $Path -Destination $bad -Force -ErrorAction SilentlyContinue
        return $Default
    }
}

<#
.SYNOPSIS
Writes JSON atomically by replacing through a temporary file.
.PARAMETER Path
Output JSON path.
.PARAMETER Value
Value to serialize.
.OUTPUTS
None.
#>
function Write-PEJsonFile {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Value)
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    $tmp = "$Path.tmp"
    $Value | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

<#
.SYNOPSIS
Writes binary index caches per drive using BinaryWriter.
.PARAMETER Root
Persistence directory.
.PARAMETER Entries
Index entries to persist.
.OUTPUTS
None.
#>
function Write-PEIndexCaches {
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)]$Entries)
    $groups = @($Entries) | Where-Object { $_.Drive } | Group-Object Drive
    foreach ($g in $groups) {
        $driveName = ($g.Name -replace '[^\w]', '_').Trim('_')
        if (-not $driveName) { $driveName = 'root' }
        $path = Join-Path $Root ("index_{0}.bin" -f $driveName)
        $tmp = "$path.tmp"
        $fs = [IO.File]::Open($tmp, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $bw = [IO.BinaryWriter]::new($fs, [Text.Encoding]::UTF8, $true)
            $bw.Write([int]1)
            $bw.Write([int]$g.Group.Count)
            foreach ($e in $g.Group) {
                $bw.Write([string]$e.Id); $bw.Write([string]$e.FullPath); $bw.Write([string]$e.Name); $bw.Write([string]$e.ParentPath)
                $bw.Write([int64]$e.Size); $bw.Write([int64]$e.DateModified.ToBinary()); $bw.Write([int64]$e.DateCreated.ToBinary()); $bw.Write([int64]$e.DateAccessed.ToBinary())
                $bw.Write([int]$e.Attributes); $bw.Write([bool]$e.IsDirectory); $bw.Write([string]$e.Extension); $bw.Write([int]$e.ChildCount); $bw.Write([int]$e.RunCount); $bw.Write([string]$e.Drive); $bw.Write([int]$e.Depth)
            }
            $bw.Dispose()
        }
        finally { $fs.Dispose() }
        Move-Item -LiteralPath $tmp -Destination $path -Force
    }
}

<#
.SYNOPSIS
Reads all binary index caches from the persistence root.
.PARAMETER Root
Persistence directory.
.OUTPUTS
Index entry objects.
#>
function Read-PEIndexCaches {
    param([Parameter(Mandatory)][string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { return @() }
    $files = @(Get-ChildItem -LiteralPath $Root -Filter 'index_*.bin' -File -ErrorAction SilentlyContinue)
    foreach ($file in $files) {
        try {
            $fs = [IO.File]::Open($file.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
            try {
                $br = [IO.BinaryReader]::new($fs, [Text.Encoding]::UTF8, $true)
                $version = $br.ReadInt32()
                if ($version -ne 1) { throw "Unsupported index cache version $version" }
                $count = $br.ReadInt32()
                for ($i = 0; $i -lt $count; $i++) {
                    [pscustomobject]@{
                        Id=$br.ReadString(); FullPath=$br.ReadString(); Name=$br.ReadString(); ParentPath=$br.ReadString(); Size=$br.ReadInt64()
                        DateModified=[datetime]::FromBinary($br.ReadInt64()); DateCreated=[datetime]::FromBinary($br.ReadInt64()); DateAccessed=[datetime]::FromBinary($br.ReadInt64())
                        Attributes=[IO.FileAttributes]$br.ReadInt32(); IsDirectory=$br.ReadBoolean(); Extension=$br.ReadString(); ChildCount=$br.ReadInt32()
                        RunCount=$br.ReadInt32(); Drive=$br.ReadString(); Depth=$br.ReadInt32()
                    }
                }
                $br.Dispose()
            }
            finally { $fs.Dispose() }
        }
        catch {
            Move-Item -LiteralPath $file.FullName -Destination "$($file.FullName).corrupt.$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())" -Force -ErrorAction SilentlyContinue
        }
    }
}

<#
.SYNOPSIS
Removes binary index cache files from the persistence root.
.PARAMETER Root
Persistence directory.
.OUTPUTS
None.
#>
function Clear-PEIndexCaches {
    param([Parameter(Mandatory)][string]$Root)
    Get-ChildItem -LiteralPath $Root -Filter 'index_*.bin' -File -ErrorAction SilentlyContinue | Remove-Item -Force
}
