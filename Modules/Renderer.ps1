Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Creates a double-buffer renderer.
.PARAMETER Width
Console width.
.PARAMETER Height
Console height.
.PARAMETER Theme
Active theme hashtable.
.OUTPUTS
Renderer hashtable.
#>
function New-PERenderer {
    param([int]$Width, [int]$Height, [hashtable]$Theme)
    $r = [ordered]@{ Width=$Width; Height=$Height; Current=$null; Pending=$null; Theme=$Theme; Force=$true; LastDiffCount=0 }
    $r.Current = New-PEBuffer -Width $Width -Height $Height -Style $Theme.Normal
    $r.Pending = New-PEBuffer -Width $Width -Height $Height -Style $Theme.Normal
    return $r
}

<#
.SYNOPSIS
Creates a buffer of cell records with character and style.
.PARAMETER Width
Buffer width.
.PARAMETER Height
Buffer height.
.PARAMETER Style
Initial style.
.OUTPUTS
Cell array.
#>
function New-PEBuffer {
    param([int]$Width, [int]$Height, [string]$Style)
    $cells = New-Object 'object[]' $Height
    for ($y=0; $y -lt $Height; $y++) {
        $cells[$y] = New-Object 'object[]' $Width
        for ($x=0; $x -lt $Width; $x++) { $cells[$y][$x] = @{ Ch=' '; Style=$Style } }
    }
    return $cells
}

<#
.SYNOPSIS
Resizes renderer buffers when console dimensions change.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER Width
New width.
.PARAMETER Height
New height.
.OUTPUTS
None.
#>
function Resize-PERenderer {
    param([hashtable]$Renderer, [int]$Width, [int]$Height)
    if ($Renderer.Width -eq $Width -and $Renderer.Height -eq $Height) { return }
    $Renderer.Width = [Math]::Max(20,$Width); $Renderer.Height = [Math]::Max(8,$Height)
    $Renderer.Current = New-PEBuffer -Width $Renderer.Width -Height $Renderer.Height -Style $Renderer.Theme.Normal
    $Renderer.Pending = New-PEBuffer -Width $Renderer.Width -Height $Renderer.Height -Style $Renderer.Theme.Normal
    $Renderer.Force = $true
}

<#
.SYNOPSIS
Clears the pending buffer.
.PARAMETER Renderer
Renderer hashtable.
.OUTPUTS
None.
#>
function Clear-PERenderBuffer {
    param([hashtable]$Renderer)
    for ($y=0; $y -lt $Renderer.Height; $y++) { for ($x=0; $x -lt $Renderer.Width; $x++) { $Renderer.Pending[$y][$x]['Ch']=' '; $Renderer.Pending[$y][$x]['Style']=$Renderer.Theme.Normal } }
}

<#
.SYNOPSIS
Writes styled text into the pending buffer.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER X
Column.
.PARAMETER Y
Row.
.PARAMETER Text
Text to write.
.PARAMETER Style
ANSI style.
.OUTPUTS
None.
#>
function Set-PECellText {
    param([hashtable]$Renderer, [int]$X, [int]$Y, [string]$Text, [string]$Style)
    if ($Y -lt 0 -or $Y -ge $Renderer.Height) { return }
    for ($i=0; $i -lt $Text.Length; $i++) {
        $xx = $X + $i
        if ($xx -ge 0 -and $xx -lt $Renderer.Width) { $Renderer.Pending[$Y][$xx]['Ch'] = [string]$Text[$i]; $Renderer.Pending[$Y][$xx]['Style'] = $Style }
    }
}

<#
.SYNOPSIS
Draws a box border in the pending buffer.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER X
Left.
.PARAMETER Y
Top.
.PARAMETER W
Width.
.PARAMETER H
Height.
.PARAMETER Box
Box drawing character map.
.PARAMETER Style
ANSI style.
.OUTPUTS
None.
#>
function Add-PEBox {
    param([hashtable]$Renderer, [int]$X, [int]$Y, [int]$W, [int]$H, [hashtable]$Box, [string]$Style)
    if ($W -lt 2 -or $H -lt 2) { return }
    Set-PECellText $Renderer $X $Y $Box.TL $Style; Set-PECellText $Renderer ($X+$W-1) $Y $Box.TR $Style
    Set-PECellText $Renderer $X ($Y+$H-1) $Box.BL $Style; Set-PECellText $Renderer ($X+$W-1) ($Y+$H-1) $Box.BR $Style
    for ($i=1; $i -lt $W-1; $i++) { Set-PECellText $Renderer ($X+$i) $Y $Box.H $Style; Set-PECellText $Renderer ($X+$i) ($Y+$H-1) $Box.H $Style }
    for ($j=1; $j -lt $H-1; $j++) { Set-PECellText $Renderer $X ($Y+$j) $Box.V $Style; Set-PECellText $Renderer ($X+$W-1) ($Y+$j) $Box.V $Style }
}

<#
.SYNOPSIS
Compares current and pending buffers and returns changed cells.
.PARAMETER Renderer
Renderer hashtable.
.OUTPUTS
Array of changed cell records.
#>
function Compare-PERenderBuffers {
    param([hashtable]$Renderer)
    $diff = [System.Collections.Generic.List[object]]::new()
    for ($y=0; $y -lt $Renderer.Height; $y++) {
        for ($x=0; $x -lt $Renderer.Width; $x++) {
            $a = $Renderer.Current[$y][$x]; $b = $Renderer.Pending[$y][$x]
            if ($Renderer.Force -or $a['Ch'] -ne $b['Ch'] -or $a['Style'] -ne $b['Style']) { $diff.Add([pscustomobject]@{ X=$x; Y=$y; Ch=$b['Ch']; Style=$b['Style'] }) }
        }
    }
    return @($diff)
}

<#
.SYNOPSIS
Renders a complete application frame into the pending buffer and optionally flushes changed cells.
.PARAMETER State
Application state.
.PARAMETER NoFlush
Build frame without writing to console.
.OUTPUTS
None.
#>
function Invoke-PERenderFrame {
    param([hashtable]$State, [switch]$NoFlush)
    $r = $State.Renderer
    if (-not $r) { return }
    if (-not $NoFlush) {
        $w = [Console]::WindowWidth; $h = [Console]::WindowHeight
        Resize-PERenderer -Renderer $r -Width $w -Height $h
    }
    $r.Theme = $State.Theme
    Clear-PERenderBuffer -Renderer $r
    $tab = $State.Tabs[$State.ActiveTab]
    $w = $r.Width; $h = $r.Height; $theme = $State.Theme; $box = $State.Box
    $previewW = if ($tab.Preview) { [Math]::Max(24, [int]($w * 0.30)) } else { 0 }
    $sideW = 12; $statusY = $h - 1; $searchY = 1; $bodyY = 3; $bodyH = $h - 4; $resultX = $sideW; $resultW = $w - $sideW - $previewW
    Add-PETabBar -Renderer $r -State $State
    Set-PECellText $r 0 $searchY (' Query: ' + $tab.Query) $theme.Normal
    $ind = @(); if ($tab.Regex) { $ind += '[REGEX]' }; if ($tab.Case) { $ind += '[CASE]' }; $ind += "[$($tab.Total)]"
    Set-PECellText $r ([Math]::Max(0,$w - (($ind -join ' ').Length) - 1)) $searchY ($ind -join ' ') $theme.Match
    Add-PEBox $r 0 $bodyY $sideW $bodyH $box $theme.Border
    Add-PEFilterSidebar -Renderer $r -State $State -X 1 -Y ($bodyY+1) -H ($bodyH-2)
    Add-PEBox $r $resultX $bodyY $resultW $bodyH $box $theme.Border
    Add-PEResultsPane -Renderer $r -State $State -X ($resultX+1) -Y ($bodyY+1) -W ($resultW-2) -H ($bodyH-2)
    if ($previewW -gt 0) {
        Add-PEBox $r ($w-$previewW) $bodyY $previewW $bodyH $box $theme.Border
        Add-PEPreviewPane -Renderer $r -State $State -X ($w-$previewW+1) -Y ($bodyY+1) -W ($previewW-2) -H ($bodyH-2)
    }
    Add-PEStatusBar -Renderer $r -State $State -Y $statusY
    [Console]::Title = "PSEverything - $($tab.Query) - $($tab.Total) results"
    if (-not $NoFlush) { Flush-PERenderer -Renderer $r }
}

<#
.SYNOPSIS
Draws the tab bar.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Add-PETabBar {
    param([hashtable]$Renderer, [hashtable]$State)
    $x = 0
    for ($i=0; $i -lt [Math]::Min(9,$State.Tabs.Count); $i++) {
        $t = $State.Tabs[$i]
        $title = if ($t.Query) { $t.Query.Substring(0,[Math]::Min(15,$t.Query.Length)) } else { 'New Search' }
        if ($t.Modified) { $title += '*' }
        $label = " Alt+$($i+1) $title "
        $style = if ($i -eq $State.ActiveTab) { $State.Theme.Active } else { $State.Theme.Dim }
        Set-PECellText $Renderer $x 0 $label $style
        $x += $label.Length
    }
}

<#
.SYNOPSIS
Draws filter names in the sidebar.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER State
Application state.
.PARAMETER X
Left.
.PARAMETER Y
Top.
.PARAMETER H
Height.
.OUTPUTS
None.
#>
function Add-PEFilterSidebar {
    param([hashtable]$Renderer, [hashtable]$State, [int]$X, [int]$Y, [int]$H)
    $names = @('Audio','Video','Images','Docs','Code','Exes','Archives','Bookmarks','Recent')
    for ($i=0; $i -lt [Math]::Min($names.Count,$H); $i++) { Set-PECellText $Renderer $X ($Y+$i) ($names[$i].PadRight(10).Substring(0,10)) $State.Theme.Dim }
}

<#
.SYNOPSIS
Draws the result table with dynamic columns and highlighting.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER State
Application state.
.PARAMETER X
Left.
.PARAMETER Y
Top.
.PARAMETER W
Width.
.PARAMETER H
Height.
.OUTPUTS
None.
#>
function Add-PEResultsPane {
    param([hashtable]$Renderer, [hashtable]$State, [int]$X, [int]$Y, [int]$W, [int]$H)
    $tab = $State.Tabs[$State.ActiveTab]
    $nameW = [Math]::Max(12,[int]($W*0.32)); $sizeW = 10; $dateW = 19; $pathW = [Math]::Max(8,$W-$nameW-$sizeW-$dateW-3)
    Set-PECellText $Renderer $X $Y (("{0,-$nameW} {1,-$pathW} {2,10} {3,-19}" -f 'Name','Path','Size','Date Modified').Substring(0,[Math]::Min($W, $nameW+$pathW+$sizeW+$dateW+3))) $State.Theme.Border
    $rows = [Math]::Max(0,$H-1)
    for ($i=0; $i -lt [Math]::Min($rows,$tab.Results.Count); $i++) {
        $entry = $tab.Results[$i]
        $style = if ($i -eq $tab.Selected) { $State.Theme.Reverse } elseif ($entry.IsDirectory) { $State.Theme.Folder } elseif ($entry.Extension -in @('.exe','.cmd','.bat','.ps1','.msi')) { $State.Theme.Exe } else { $State.Theme.Normal }
        $name = if ($entry.IsDirectory) { '[DIR] ' + $entry.Name } else { $entry.Name }
        $line = "{0,-$nameW} {1,-$pathW} {2,10} {3,-19}" -f (Limit-PEText $name $nameW), (Limit-PEText $entry.ParentPath $pathW), (Format-PESize $entry.Size), $entry.DateModified.ToString('yyyy-MM-dd HH:mm')
        Set-PECellText $Renderer $X ($Y+1+$i) (Limit-PEText $line $W) $style
    }
}

<#
.SYNOPSIS
Draws preview text for the selected result.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER State
Application state.
.PARAMETER X
Left.
.PARAMETER Y
Top.
.PARAMETER W
Width.
.PARAMETER H
Height.
.OUTPUTS
None.
#>
function Add-PEPreviewPane {
    param([hashtable]$Renderer, [hashtable]$State, [int]$X, [int]$Y, [int]$W, [int]$H)
    $tab = $State.Tabs[$State.ActiveTab]
    if ($tab.Results.Count -eq 0) { return }
    $text = Get-PEPreview -Entry $tab.Results[$tab.Selected] -MaxLines $H -Width $W
    $lines = @($text -split "`r?`n")
    for ($i=0; $i -lt [Math]::Min($H,$lines.Count); $i++) { Set-PECellText $Renderer $X ($Y+$i) (Limit-PEText $lines[$i] $W) $State.Theme.Dim }
}

<#
.SYNOPSIS
Draws the status bar with counts and modes.
.PARAMETER Renderer
Renderer hashtable.
.PARAMETER State
Application state.
.PARAMETER Y
Status row.
.OUTPUTS
None.
#>
function Add-PEStatusBar {
    param([hashtable]$Renderer, [hashtable]$State, [int]$Y)
    $tab = $State.Tabs[$State.ActiveTab]
    $spin = @('|','/','-','\')[$State.SpinnerIndex % 4]; $State.SpinnerIndex++
    $drives = (($State.DriveStatus.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ' ')
    $http = if ($State.Http -and $State.Http.Running) { "HTTP:$($State.Http.Port)" } else { 'HTTP:off' }
    $msg = " $spin indexed=$($State.Index.Count) results=$($tab.Total) sel=$($tab.Selected+1)/$($tab.Results.Count) sort=$($tab.Sort) drives=[$drives] $http $($State.Message)"
    Set-PECellText $Renderer 0 $Y (Limit-PEText $msg.PadRight($Renderer.Width) $Renderer.Width) $State.Theme.Status
}

<#
.SYNOPSIS
Flushes changed cells to the console using cursor positioning and Console.Write.
.PARAMETER Renderer
Renderer hashtable.
.OUTPUTS
None.
#>
function Flush-PERenderer {
    param([hashtable]$Renderer)
    $diff = Compare-PERenderBuffers -Renderer $Renderer
    foreach ($cell in $diff) {
        [Console]::SetCursorPosition($cell.X, $cell.Y)
        [Console]::Write($cell.Style)
        [Console]::Write($cell.Ch)
        $Renderer.Current[$cell.Y][$cell.X]['Ch'] = $cell.Ch
        $Renderer.Current[$cell.Y][$cell.X]['Style'] = $cell.Style
    }
    [Console]::Write($Renderer.Theme.Reset)
    $Renderer.Force = $false
    $Renderer.LastDiffCount = $diff.Count
}

<#
.SYNOPSIS
Formats byte counts compactly.
.PARAMETER Bytes
Byte count.
.OUTPUTS
Formatted size.
#>
function Format-PESize {
    param([int64]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N1}G' -f ($Bytes/1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N1}M' -f ($Bytes/1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N1}K' -f ($Bytes/1KB)) }
    return "$Bytes"
}

<#
.SYNOPSIS
Limits a string to a target width.
.PARAMETER Text
Text to limit.
.PARAMETER Width
Maximum width.
.OUTPUTS
Limited string.
#>
function Limit-PEText {
    param([string]$Text, [int]$Width)
    if ($Width -le 0) { return '' }
    if ($null -eq $Text) { $Text = '' }
    if ($Text.Length -le $Width) { return $Text.PadRight($Width) }
    return $Text.Substring(0, [Math]::Max(0,$Width-1)) + '…'
}
