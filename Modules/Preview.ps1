Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Builds a preview for a selected entry.
.PARAMETER Entry
Index entry.
.PARAMETER MaxLines
Maximum output lines.
.PARAMETER Width
Preview width.
.OUTPUTS
Preview text.
#>
function Get-PEPreview {
    param($Entry, [int]$MaxLines = 20, [int]$Width = 40)
    try {
        if ($Entry.IsDirectory) { return Get-PEFolderPreview -Path $Entry.FullPath -MaxLines $MaxLines }
        if (-not (Test-Path -LiteralPath $Entry.FullPath)) { return 'Missing path' }
        $fi = [IO.FileInfo]::new($Entry.FullPath)
        $meta = "Name: $($fi.Name)`nSize: $($fi.Length)`nModified: $($fi.LastWriteTime)`n"
        if ($fi.Extension.ToLowerInvariant() -in @('.png','.jpg','.jpeg','.gif','.bmp')) { return $meta + (Get-PEImageMetadata -Path $fi.FullName) }
        if ($fi.Length -le 1MB -and $fi.Extension.ToLowerInvariant() -in @('.ps1','.json','.md','.csv','.txt','.xml','.yaml','.yml','.log')) {
            $lines = Get-Content -LiteralPath $fi.FullName -TotalCount ([Math]::Max(1,$MaxLines-3)) -ErrorAction Stop
            return $meta + (($lines | ForEach-Object { ConvertTo-PEHighlightedPreviewLine -Line $_ -Extension $fi.Extension }) -join "`n")
        }
        return $meta + (Get-PEHexPreview -Path $fi.FullName)
    }
    catch { return "Preview error: $($_.Exception.Message)" }
}

<#
.SYNOPSIS
Returns folder count and size preview.
.PARAMETER Path
Folder path.
.PARAMETER MaxLines
Maximum lines.
.OUTPUTS
Preview text.
#>
function Get-PEFolderPreview {
    param([string]$Path, [int]$MaxLines)
    $items = @(Get-ChildItem -LiteralPath $Path -Force -ErrorAction SilentlyContinue | Select-Object -First ([Math]::Max(1,$MaxLines-4)))
    $files = @($items | Where-Object { -not $_.PSIsContainer })
    $dirs = @($items | Where-Object { $_.PSIsContainer })
    "Folder: $Path`nChildren sampled: $($items.Count)`nFolders: $($dirs.Count) Files: $($files.Count)`n" + (($items | ForEach-Object { $_.Name }) -join "`n")
}

<#
.SYNOPSIS
Returns first 256 bytes as hex.
.PARAMETER Path
File path.
.OUTPUTS
Hex preview text.
#>
function Get-PEHexPreview {
    param([string]$Path)
    $bytes = [IO.File]::ReadAllBytes($Path) | Select-Object -First 256
    $rows = [System.Collections.Generic.List[string]]::new()
    for ($i=0; $i -lt $bytes.Count; $i += 16) {
        $slice = @($bytes[$i..([Math]::Min($i+15,$bytes.Count-1))])
        $rows.Add(('{0:X8}  {1}' -f $i, (($slice | ForEach-Object { '{0:X2}' -f $_ }) -join ' ')))
    }
    return $rows -join "`n"
}

<#
.SYNOPSIS
Reads basic image dimensions when System.Drawing is available.
.PARAMETER Path
Image path.
.OUTPUTS
Metadata text.
#>
function Get-PEImageMetadata {
    param([string]$Path)
    try {
        Add-Type -AssemblyName System.Drawing.Common -ErrorAction SilentlyContinue
        $img = [Drawing.Image]::FromFile($Path)
        try { return "Image: $($img.Width)x$($img.Height)`nPixelFormat: $($img.PixelFormat)" }
        finally { $img.Dispose() }
    } catch { return 'Image metadata unavailable in this PowerShell host' }
}

<#
.SYNOPSIS
Adds simple text tags for highlighted preview categories.
.PARAMETER Line
Source line.
.PARAMETER Extension
File extension.
.OUTPUTS
Preview line.
#>
function ConvertTo-PEHighlightedPreviewLine {
    param([string]$Line, [string]$Extension)
    switch ($Extension.ToLowerInvariant()) {
        '.ps1' { if ($Line -match '^\s*(function|param|if|foreach|try|catch)') { return 'PS> ' + $Line }; return $Line }
        '.json' { return $Line -replace '("[^"]+"\s*:)', 'KEY:$1' }
        '.md' { if ($Line.StartsWith('#')) { return 'MD> ' + $Line }; return $Line }
        '.csv' { return $Line -replace ',', ' | ' }
        default { return $Line }
    }
}
