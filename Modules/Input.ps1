Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Reads one non-blocking console input action.
.OUTPUTS
Action hashtable or null.
#>
function Read-PEInputAction {
    if (-not [Console]::KeyAvailable) { return $null }
    $key = [Console]::ReadKey($true)
    return ConvertTo-PEInputAction -KeyInfo $key
}

<#
.SYNOPSIS
Converts raw or synthetic key data into normalized actions.
.PARAMETER KeyInfo
Console key info.
.PARAMETER Synthetic
Synthetic key name used by tests.
.OUTPUTS
Action hashtable.
#>
function ConvertTo-PEInputAction {
    param([ConsoleKeyInfo]$KeyInfo, [string]$Synthetic)
    if ($Synthetic) {
        switch ($Synthetic) {
            'Ctrl+T' { return @{ Name='ToggleTheme' } } 'Ctrl+H' { return @{ Name='ToggleHttp' } } 'F4' { return @{ Name='ToggleRegex' } }
            'Ctrl+N' { return @{ Name='NewTab' } } default { return @{ Name='Unsupported'; Text=$Synthetic } }
        }
    }
    $ctrl = ($KeyInfo.Modifiers -band [ConsoleModifiers]::Control) -eq [ConsoleModifiers]::Control
    $shift = ($KeyInfo.Modifiers -band [ConsoleModifiers]::Shift) -eq [ConsoleModifiers]::Shift
    $alt = ($KeyInfo.Modifiers -band [ConsoleModifiers]::Alt) -eq [ConsoleModifiers]::Alt
    if ($alt -and $KeyInfo.Key -ge [ConsoleKey]::D1 -and $KeyInfo.Key -le [ConsoleKey]::D9) { return @{ Name='JumpTab'; Index=([int]$KeyInfo.Key - [int][ConsoleKey]::D1) } }
    if (-not $ctrl -and -not $alt -and $KeyInfo.KeyChar -and -not [char]::IsControl($KeyInfo.KeyChar)) { return @{ Name='InsertText'; Text=[string]$KeyInfo.KeyChar } }
    switch ($KeyInfo.Key) {
        'Backspace' { if ($ctrl) { @{ Name='CtrlBackspace' } } else { @{ Name='Backspace' } } }
        'Delete' { @{ Name='ClearOrDelete' } }
        'UpArrow' { if ($shift) { @{ Name='ExtendUp' } } else { @{ Name='MoveUp' } } }
        'DownArrow' { if ($shift) { @{ Name='ExtendDown' } } else { @{ Name='MoveDown' } } }
        'PageUp' { @{ Name='PageUp' } } 'PageDown' { @{ Name='PageDown' } } 'Home' { @{ Name='Home' } } 'End' { @{ Name='End' } }
        'Enter' { if ($ctrl) { @{ Name='ExploreSelect' } } else { @{ Name='Invoke' } } }
        'Tab' { if ($ctrl -and $shift) { @{ Name='PreviousTab' } } elseif ($ctrl) { @{ Name='NextTab' } } else { @{ Name='CycleFocus' } } }
        'Escape' { @{ Name='Quit' } }
        'F1' { @{ Name='Help' } } 'F2' { @{ Name='Rename' } } 'F3' { @{ Name='ToggleCase' } } 'F4' { @{ Name='ToggleRegex' } }
        'F5' { if ($shift) { @{ Name='Rebuild' } } else { @{ Name='Reindex' } } }
        'F6' { @{ Name='CycleSort' } } 'F7' { @{ Name='ToggleHidden' } } 'F8' { @{ Name='ToggleSystem' } } 'F9' { @{ Name='Filters' } }
        'F10' { @{ Name='Settings' } } 'F11' { @{ Name='TogglePreview' } } 'F12' { @{ Name='Export' } }
        'Spacebar' { @{ Name='ToggleSelect' } }
        'A' { if ($ctrl) { @{ Name='SelectVisible' } } }
        'B' { if ($ctrl) { @{ Name='OpenBookmarks' } } }
        'C' { if ($ctrl -and $shift) { @{ Name='CopyNames' } } elseif ($ctrl) { @{ Name='CopyPaths' } } }
        'D' { if ($ctrl) { @{ Name='ToggleDetails' } } }
        'F' { if ($ctrl) { @{ Name='ToggleFullPath' } } }
        'G' { if ($ctrl) { @{ Name='GoToPath' } } }
        'H' { if ($ctrl) { @{ Name='ToggleHttp' } } }
        'N' { if ($ctrl) { @{ Name='NewTab' } } }
        'P' { if ($ctrl) { @{ Name='Parent' } } }
        'Q' { if ($ctrl) { @{ Name='Quit' } } }
        'R' { if ($ctrl) { @{ Name='RunCount' } } }
        'S' { if ($ctrl) { @{ Name='Bookmark' } } }
        'T' { if ($ctrl) { @{ Name='ToggleTheme' } } }
        'W' { if ($ctrl) { @{ Name='CloseTab' } } }
        'Z' { if ($ctrl) { @{ Name='Undo' } } }
        default { @{ Name='Unsupported'; Text=$KeyInfo.Key.ToString() } }
    }
}

<#
.SYNOPSIS
Invokes or reveals the selected item and updates run count.
.PARAMETER State
Application state.
.PARAMETER Explore
Use explorer.exe /select instead of Invoke-Item.
.OUTPUTS
None.
#>
function Invoke-PESelectedItem {
    param([hashtable]$State, [switch]$Explore)
    $tab = $State.Tabs[$State.ActiveTab]
    if ($tab.Results.Count -eq 0) { return }
    $entry = $tab.Results[$tab.Selected]
    if (-not (Test-Path -LiteralPath $entry.FullPath)) { $State.Message = 'Selected path no longer exists'; return }
    $entry.RunCount = [int]$entry.RunCount + 1
    $State.RunCounts[$entry.FullPath] = $entry.RunCount
    if ($Explore) { Start-Process explorer.exe -ArgumentList @('/select,', $entry.FullPath) -ErrorAction SilentlyContinue }
    else { Invoke-Item -LiteralPath $entry.FullPath -ErrorAction SilentlyContinue }
    $State.Message = "Opened $($entry.Name)"
}

<#
.SYNOPSIS
Renames the selected item with a deterministic console prompt fallback.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Rename-PESelectedItem {
    param([hashtable]$State)
    $tab = $State.Tabs[$State.ActiveTab]
    if ($tab.Results.Count -eq 0) { return }
    $entry = $tab.Results[$tab.Selected]
    $newName = Read-Host "Rename '$($entry.Name)' to"
    if ([string]::IsNullOrWhiteSpace($newName)) { $State.Message = 'Rename cancelled'; return }
    $old = $entry.FullPath
    Rename-Item -LiteralPath $old -NewName $newName -ErrorAction Stop
    $newPath = Join-Path (Split-Path -Parent $old) $newName
    $entry.Name = $newName; $entry.FullPath = $newPath; $entry.Id = "$($entry.Drive):$($newPath.ToLowerInvariant())"
    $State.Undo = [ordered]@{ Kind='Rename'; Old=$old; New=$newPath }
    $State.Message = 'Renamed'
}

<#
.SYNOPSIS
Undo the last safe rename operation.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Invoke-PEUndo {
    param([hashtable]$State)
    if (-not $State.Contains('Undo') -or -not $State.Undo) { $State.Message = 'Nothing to undo'; return }
    if ($State.Undo.Kind -eq 'Rename' -and (Test-Path -LiteralPath $State.Undo.New) -and -not (Test-Path -LiteralPath $State.Undo.Old)) {
        Rename-Item -LiteralPath $State.Undo.New -NewName (Split-Path -Leaf $State.Undo.Old)
        $State.Message = 'Rename undone'
    } else { $State.Message = 'Undo no longer safe' }
    $State.Undo = $null
}

<#
.SYNOPSIS
Exports current results to CSV and text files under persistence root.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Export-PEResults {
    param([hashtable]$State)
    $tab = $State.Tabs[$State.ActiveTab]
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $csv = Join-Path $State.PersistenceRoot "export_$stamp.csv"
    $txt = Join-Path $State.PersistenceRoot "export_$stamp.txt"
    $tab.Results | Select-Object Name,FullPath,Size,DateModified,Extension,RunCount | Export-Csv -NoTypeInformation -LiteralPath $csv
    ($tab.Results | ForEach-Object FullPath) | Set-Content -LiteralPath $txt -Encoding UTF8
    $State.Message = "Exported $($tab.Results.Count) results"
}

<#
.SYNOPSIS
Deletes selected items after confirmation and records undo metadata when possible.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Remove-PESelectedItems {
    param([hashtable]$State)
    $tab = $State.Tabs[$State.ActiveTab]
    if ($tab.Results.Count -eq 0) { return }
    $paths = @($tab.Multi.Keys)
    if ($paths.Count -eq 0) { $paths = @([string]$tab.Results[$tab.Selected].FullPath) }
    $removed = [System.Collections.Generic.List[object]]::new()
    foreach ($path in $paths) {
        try {
            if (Test-Path -LiteralPath $path) {
                $meta = [ordered]@{ Path=$path; Name=(Split-Path -Leaf $path); Parent=(Split-Path -Parent $path); DeletedAt=(Get-Date).ToString('o') }
                Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
                $removed.Add($meta)
            }
            foreach ($key in @($State.Index.Keys | Where-Object { $_.EndsWith($path.ToLowerInvariant()) })) {
                [object]$old = $null
                [void]$State.Index.TryRemove($key, [ref]$old)
            }
        } catch { $State.Errors.Enqueue("Delete failed for $path`: $($_.Exception.Message)") }
    }
    $tab.Multi.Clear()
    $State.ConfirmDelete = $false
    $State.Undo = [ordered]@{ Kind='Delete'; Items=@($removed) }
    $State.Message = "Deleted $($removed.Count) item(s); metadata saved for undo review"
}

<#
.SYNOPSIS
Returns built-in help text.
.OUTPUTS
Help text string.
#>
function Get-PEHelpText {
    @'
PSEverything help
Keys: text, Backspace, Ctrl+Backspace, Delete, arrows, PageUp/PageDown, Home/End, Enter, Ctrl+Enter, Ctrl+C, Ctrl+Shift+C, Ctrl+P, Tab, F1-F12, Ctrl+S, Ctrl+B, Ctrl+F, Ctrl+D, Ctrl+Q/Escape, Ctrl+Z, Ctrl+A, Ctrl+R, Ctrl+G, Ctrl+N, Ctrl+W, Ctrl+Tab, Ctrl+Shift+Tab, Alt+1..9, Space, Shift+Arrow, Ctrl+H, Ctrl+T.
Syntax: implicit AND, OR or |, NOT or !, quoted phrases, wildcard * ?, regex mode.
Modifiers: path:, name:, ext:, size:, dm:, dc:, da:, attrib:, type:, dupe:, empty:, parent:, root:, depth:, childcount:, runcount:.
Examples: ext:ps1 size:>10kb, type:code dm:thisweek, "Program Files" | type:exe, !attrib:S, root:C depth:<4.
'@
}
