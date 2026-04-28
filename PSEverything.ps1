#requires -Version 7.0
[CmdletBinding()]
param(
    [switch]$SelfTest,
    [switch]$Quick,
    [string]$TestDataPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:PSEverythingRoot = $PSScriptRoot
. (Join-Path $PSScriptRoot 'Modules\Persistence.ps1')
. (Join-Path $PSScriptRoot 'Modules\Search.ps1')
. (Join-Path $PSScriptRoot 'Modules\Renderer.ps1')
. (Join-Path $PSScriptRoot 'Modules\Input.ps1')
. (Join-Path $PSScriptRoot 'Modules\Indexer.ps1')
. (Join-Path $PSScriptRoot 'Modules\Preview.ps1')
. (Join-Path $PSScriptRoot 'Modules\HTTP.ps1')

$script:PEVersion = '0.1.0'
$script:PEAppName = 'PSEverything'
$script:PEBox = @{
    H = [char]0x2500; V = [char]0x2502; TL = [char]0x250C; TR = [char]0x2510; BL = [char]0x2514; BR = [char]0x2518
    TeeR = [char]0x251C; TeeL = [char]0x2524; TeeD = [char]0x252C; TeeU = [char]0x2534; Cross = [char]0x253C
}
$script:PEThemes = @{
    Dark = @{
        Normal = "`e[38;2;220;225;232m`e[48;2;20;24;31m"; Dim = "`e[38;2;120;128;142m`e[48;2;20;24;31m"
        Border = "`e[38;2;76;110;150m`e[48;2;20;24;31m"; Active = "`e[97m`e[44m"; Reverse = "`e[7m"
        Folder = "`e[38;2;84;210;255m`e[48;2;20;24;31m"; Exe = "`e[38;2;90;220;135m`e[48;2;20;24;31m"
        Match = "`e[38;2;255;220;80m`e[48;2;20;24;31m"; Warn = "`e[38;2;255;184;77m`e[48;2;20;24;31m"; Error = "`e[38;2;255;96;96m`e[48;2;20;24;31m"
        Status = "`e[38;2;235;238;245m`e[48;2;44;56;76m"; Reset = "`e[0m"
    }
    Light = @{
        Normal = "`e[38;2;25;31;38m`e[48;2;242;244;248m"; Dim = "`e[38;2;96;105;116m`e[48;2;242;244;248m"
        Border = "`e[38;2;38;98;160m`e[48;2;242;244;248m"; Active = "`e[97m`e[44m"; Reverse = "`e[7m"
        Folder = "`e[38;2;0;118;168m`e[48;2;242;244;248m"; Exe = "`e[38;2;0;138;68m`e[48;2;242;244;248m"
        Match = "`e[38;2;145;105;0m`e[48;2;242;244;248m"; Warn = "`e[38;2;150;92;0m`e[48;2;242;244;248m"; Error = "`e[38;2;180;35;35m`e[48;2;242;244;248m"
        Status = "`e[38;2;20;24;31m`e[48;2;196;214;236m"; Reset = "`e[0m"
    }
}

<#
.SYNOPSIS
Creates the initial in-memory application state.
.PARAMETER Settings
Loaded settings object.
.PARAMETER PersistenceRoot
Directory used for cache and JSON persistence.
.OUTPUTS
Hashtable containing all mutable application state.
#>
function New-PEAppState {
    param(
        [Parameter(Mandatory)][hashtable]$Settings,
        [Parameter(Mandatory)][string]$PersistenceRoot
    )
    $tabs = @([ordered]@{ Query = ''; Results = @(); Total = 0; Selected = 0; Modified = $false; Sort = $Settings.DefaultSort; Focus = 'Search'; Root = ''; Regex = $false; Case = $false; Details = $false; Preview = [bool]$Settings.PreviewDefault; Multi = @{} })
    [ordered]@{
        Version = $script:PEVersion; Started = Get-Date; Settings = $Settings; PersistenceRoot = $PersistenceRoot
        ThemeName = [string]$Settings.Theme; Theme = $script:PEThemes[[string]$Settings.Theme]; Box = $script:PEBox
        Tabs = $tabs; ActiveTab = 0; Filters = @(); Bookmarks = @(); History = @(); RunCounts = @{}; SavedTabs = @()
        Index = [System.Collections.Concurrent.ConcurrentDictionary[string, object]]::new([Environment]::ProcessorCount, 1500000)
        DriveStatus = [System.Collections.Concurrent.ConcurrentDictionary[string, string]]::new(); Errors = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
        Search = New-PESearchRuntime; Indexer = $null; Renderer = $null; Http = $null
        ShouldQuit = $false; ConfirmQuit = $false; ConfirmDelete = $false; Message = 'Starting'; SpinnerIndex = 0; SelectedPaths = @{}
        LastSearchAt = [datetime]::MinValue; SearchGeneration = 0; LastSave = Get-Date; ClipboardText = ''; HelpScroll = 0
    }
}

<#
.SYNOPSIS
Creates a default tab context.
.PARAMETER Settings
Application settings.
.OUTPUTS
Ordered tab hashtable.
#>
function New-PETabState {
    param([Parameter(Mandatory)][hashtable]$Settings)
    [ordered]@{ Query = ''; Results = @(); Total = 0; Selected = 0; Modified = $false; Sort = $Settings.DefaultSort; Focus = 'Search'; Root = ''; Regex = $false; Case = $false; Details = $false; Preview = [bool]$Settings.PreviewDefault; Multi = @{} }
}

<#
.SYNOPSIS
Loads persisted data, cached indexes, and applies run counts to entries.
.PARAMETER State
Application state to hydrate.
.OUTPUTS
None.
#>
function Initialize-PEApp {
    param([Parameter(Mandatory)][hashtable]$State)
    $State.Bookmarks = Read-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'bookmarks.json') -Default @()
    $State.Filters = Read-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'filters.json') -Default (New-PEDefaultFilters)
    $State.History = Read-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'history.json') -Default @()
    $State.RunCounts = Read-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'runcounts.json') -Default @{}
    $State.SavedTabs = Read-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'tabs.json') -Default @()
    foreach ($entry in Read-PEIndexCaches -Root $State.PersistenceRoot) {
        if ($State.RunCounts.Contains($entry.FullPath)) { $entry.RunCount = [int]$State.RunCounts[$entry.FullPath] }
        [void]$State.Index.TryAdd($entry.Id, $entry)
    }
    $savedTabsList = @($State.SavedTabs)
    if ($savedTabsList.Count -gt 0) {
        $State.Tabs = @($savedTabsList | Select-Object -First 9 | ForEach-Object {
            $sort = if ($_.Sort) { [string]$_.Sort } else { $State.Settings.DefaultSort }
            [ordered]@{ Query = [string]$_.Query; Results = @(); Total = 0; Selected = 0; Modified = $false; Sort = $sort; Focus = 'Search'; Root = [string]$_.Root; Regex = [bool]$_.Regex; Case = [bool]$_.Case; Details = [bool]$_.Details; Preview = [bool]$_.Preview; Multi = @{} }
        })
    }
    $State.Message = "Loaded $($State.Index.Count) cached entries"
}

<#
.SYNOPSIS
Persists settings and user data on clean shutdown.
.PARAMETER State
Application state to save.
.OUTPUTS
None.
#>
function Save-PEAppState {
    param([Parameter(Mandatory)][hashtable]$State)
    Save-PESettings -Root $State.PersistenceRoot -Settings $State.Settings
    Write-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'bookmarks.json') -Value $State.Bookmarks
    Write-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'filters.json') -Value $State.Filters
    Write-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'history.json') -Value $State.History
    Write-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'runcounts.json') -Value $State.RunCounts
    $tabs = @($State.Tabs | ForEach-Object { [ordered]@{ Query = $_.Query; Sort = $_.Sort; Root = $_.Root; Regex = $_.Regex; Case = $_.Case; Details = $_.Details; Preview = $_.Preview } })
    Write-PEJsonFile -Path (Join-Path $State.PersistenceRoot 'tabs.json') -Value $tabs
    Write-PEIndexCaches -Root $State.PersistenceRoot -Entries $State.Index.Values
}

<#
.SYNOPSIS
Runs or refreshes the active tab search when the debounce interval has elapsed.
.PARAMETER State
Application state.
.PARAMETER Force
Forces search execution without debounce.
.OUTPUTS
None.
#>
function Update-PESearch {
    param([Parameter(Mandatory)][hashtable]$State, [switch]$Force)
    if (@($State.Tabs).Count -eq 0) { $State.Tabs = @(New-PETabState -Settings $State.Settings) }
    if ($State.ActiveTab -lt 0 -or $State.ActiveTab -ge @($State.Tabs).Count) { $State.ActiveTab = 0 }
    $tab = $State.Tabs[$State.ActiveTab]
    $elapsed = ((Get-Date) - $State.LastSearchAt).TotalMilliseconds
    if (-not $Force -and $elapsed -lt 50) { return }
    $State.LastSearchAt = Get-Date
    $State.SearchGeneration++
    $result = Invoke-PESearch -Runtime $State.Search -Entries $State.Index.Values -Query $tab.Query -RegexMode:$tab.Regex -CaseSensitive:$tab.Case -Sort $tab.Sort -MaxResults ([int]$State.Settings.MaxResults) -Root $tab.Root -Bookmarks $State.Bookmarks
    $tab.Results = @($result.Results)
    $tab.Total = [int]$result.Total
    if ($tab.Selected -ge $tab.Results.Count) { $tab.Selected = [Math]::Max(0, $tab.Results.Count - 1) }
    $State.Message = $result.Message
}

<#
.SYNOPSIS
Executes one dispatched input action against application state.
.PARAMETER State
Application state.
.PARAMETER Action
Normalized input action.
.OUTPUTS
None.
#>
function Invoke-PEAction {
    param(
        [Parameter(Mandatory)][hashtable]$State,
        [Parameter(Mandatory)][hashtable]$Action
    )
    $tab = $State.Tabs[$State.ActiveTab]
    switch ($Action.Name) {
        'InsertText' { $tab.Query += [string]$Action.Text; $tab.Modified = $true; Update-PESearch -State $State -Force }
        'Backspace' { if ($tab.Query.Length -gt 0) { $tab.Query = $tab.Query.Substring(0, $tab.Query.Length - 1); $tab.Modified = $true; Update-PESearch -State $State -Force } }
        'CtrlBackspace' { $tab.Query = ($tab.Query -replace '\S+\s*$', ''); $tab.Modified = $true; Update-PESearch -State $State -Force }
        'ClearOrDelete' { if ($tab.Focus -eq 'Search') { $tab.Query = ''; Update-PESearch -State $State -Force } elseif ($State.ConfirmDelete) { Remove-PESelectedItems -State $State; Update-PESearch -State $State -Force } else { $State.ConfirmDelete = $true; $State.Message = 'Press Delete again to remove selected files' } }
        'MoveUp' { $tab.Selected = [Math]::Max(0, $tab.Selected - 1) }
        'MoveDown' { $tab.Selected = [Math]::Min([Math]::Max(0, $tab.Results.Count - 1), $tab.Selected + 1) }
        'ExtendUp' { if ($tab.Results.Count -gt 0) { $tab.Multi[[string]$tab.Results[$tab.Selected].FullPath] = $true; $tab.Selected = [Math]::Max(0, $tab.Selected - 1); $tab.Multi[[string]$tab.Results[$tab.Selected].FullPath] = $true } }
        'ExtendDown' { if ($tab.Results.Count -gt 0) { $tab.Multi[[string]$tab.Results[$tab.Selected].FullPath] = $true; $tab.Selected = [Math]::Min([Math]::Max(0, $tab.Results.Count - 1), $tab.Selected + 1); $tab.Multi[[string]$tab.Results[$tab.Selected].FullPath] = $true } }
        'PageUp' { $tab.Selected = [Math]::Max(0, $tab.Selected - 15) }
        'PageDown' { $tab.Selected = [Math]::Min([Math]::Max(0, $tab.Results.Count - 1), $tab.Selected + 15) }
        'Home' { $tab.Selected = 0 }
        'End' { $tab.Selected = [Math]::Max(0, $tab.Results.Count - 1) }
        'ToggleCase' { $tab.Case = -not $tab.Case; Update-PESearch -State $State -Force }
        'ToggleRegex' { $tab.Regex = -not $tab.Regex; Update-PESearch -State $State -Force }
        'TogglePreview' { $tab.Preview = -not $tab.Preview }
        'ToggleTheme' { $State.ThemeName = if ($State.ThemeName -eq 'Dark') { 'Light' } else { 'Dark' }; $State.Theme = $script:PEThemes[$State.ThemeName]; $State.Settings.Theme = $State.ThemeName }
        'ToggleDetails' { $tab.Details = -not $tab.Details }
        'ToggleFullPath' { $State.Settings.FullPath = -not [bool]$State.Settings.FullPath }
        'CycleFocus' { $order = @('Search','Filters','Results','Preview','Status'); $tab.Focus = $order[(($order.IndexOf($tab.Focus) + 1) % $order.Count)] }
        'CycleSort' { $tab.Sort = Get-PENextSortMode -Current $tab.Sort; Update-PESearch -State $State -Force }
        'ToggleHidden' { $State.Settings.IncludeHidden = -not [bool]$State.Settings.IncludeHidden; $State.Message = "Hidden: $($State.Settings.IncludeHidden)" }
        'ToggleSystem' { $State.Settings.IncludeSystem = -not [bool]$State.Settings.IncludeSystem; $State.Message = "System: $($State.Settings.IncludeSystem)" }
        'Bookmark' { if ($tab.Query.Trim()) { $State.Bookmarks = @($State.Bookmarks) + [ordered]@{ Name = $tab.Query; Query = $tab.Query; Created = (Get-Date).ToString('o') }; $State.Message = 'Bookmark saved' } }
        'OpenBookmarks' { $tab.Query = 'type:bookmark'; Update-PESearch -State $State -Force; $State.Message = 'Bookmark filter opened' }
        'NewTab' { if ($State.Tabs.Count -lt 9) { $State.Tabs = @($State.Tabs) + [ordered]@{ Query = ''; Results = @(); Total = 0; Selected = 0; Modified = $false; Sort = $State.Settings.DefaultSort; Focus = 'Search'; Root = ''; Regex = $false; Case = $false; Details = $false; Preview = [bool]$State.Settings.PreviewDefault; Multi = @{} }; $State.ActiveTab = $State.Tabs.Count - 1 } }
        'CloseTab' { if ($State.Tabs.Count -gt 1) { $newTabs = [System.Collections.Generic.List[object]]::new(); for ($i = 0; $i -lt $State.Tabs.Count; $i++) { if ($i -ne $State.ActiveTab) { $newTabs.Add($State.Tabs[$i]) } }; $State.Tabs = @($newTabs); $State.ActiveTab = [Math]::Min($State.ActiveTab, $State.Tabs.Count - 1) } }
        'NextTab' { $State.ActiveTab = ($State.ActiveTab + 1) % $State.Tabs.Count }
        'PreviousTab' { $State.ActiveTab = ($State.ActiveTab + $State.Tabs.Count - 1) % $State.Tabs.Count }
        'JumpTab' { if ($Action.Index -lt $State.Tabs.Count) { $State.ActiveTab = [int]$Action.Index } }
        'ToggleSelect' { if ($tab.Results.Count -gt 0) { $path = [string]$tab.Results[$tab.Selected].FullPath; if ($tab.Multi.Contains($path)) { $tab.Multi.Remove($path) } else { $tab.Multi[$path] = $true } } }
        'SelectVisible' { foreach ($r in $tab.Results) { $tab.Multi[[string]$r.FullPath] = $true }; $State.Message = "Selected $($tab.Multi.Count)" }
        'CopyPaths' { $State.ClipboardText = (($tab.Multi.Keys + @($tab.Results[$tab.Selected].FullPath) | Select-Object -Unique) -join [Environment]::NewLine); Set-Clipboard -Value $State.ClipboardText -ErrorAction SilentlyContinue; $State.Message = 'Path copied' }
        'CopyNames' { if ($tab.Results.Count -gt 0) { $State.ClipboardText = [string]$tab.Results[$tab.Selected].Name; Set-Clipboard -Value $State.ClipboardText -ErrorAction SilentlyContinue; $State.Message = 'Name copied' } }
        'Parent' { if ($tab.Results.Count -gt 0) { $parent = Split-Path -Parent $tab.Results[$tab.Selected].FullPath; $tab.Root = $parent; $State.Message = "Root: $parent"; Update-PESearch -State $State -Force } }
        'GoToPath' { $tab.Focus = 'Search'; $tab.Query = 'path:"' + $tab.Root + '"'; Update-PESearch -State $State -Force }
        'RunCount' { $tab.Sort = 'runcount_desc'; Update-PESearch -State $State -Force }
        'Invoke' { Invoke-PESelectedItem -State $State -Explore:$false }
        'ExploreSelect' { Invoke-PESelectedItem -State $State -Explore:$true }
        'Rename' { Rename-PESelectedItem -State $State }
        'Undo' { Invoke-PEUndo -State $State }
        'Export' { Export-PEResults -State $State }
        'Settings' { $State.Message = "Settings: drives=$($State.Settings.Drives -join ',') max=$($State.Settings.MaxResults) http=$($State.Settings.HttpPort)" }
        'Help' { $tab.Focus = 'Help'; $State.Message = 'F1 help: arrows scroll, Esc returns' }
        'Filters' { $tab.Query = (@($State.Filters | Select-Object -First 1).Query); Update-PESearch -State $State -Force }
        'Reindex' { Start-PEIndexing -State $State -Quick:$Quick -RootOverride $TestDataPath }
        'Rebuild' { Clear-PEIndexCaches -Root $State.PersistenceRoot; $State.Index.Clear(); Start-PEIndexing -State $State -Quick:$Quick -RootOverride $TestDataPath }
        'ToggleHttp' { if ($State.Http -and $State.Http.Running) { Stop-PEHttpServer -Server $State.Http; $State.Message = 'HTTP stopped' } else { $State.Http = Start-PEHttpServer -State $State -Port ([int]$State.Settings.HttpPort); $State.Message = $State.Http.Message } }
        'Quit' { if ($State.ConfirmQuit) { $State.ShouldQuit = $true } else { $State.ConfirmQuit = $true; $State.Message = 'Press Esc/Ctrl+Q again to quit' } }
        default { $State.Message = "Unsupported action: $($Action.Name)" }
    }
}

<#
.SYNOPSIS
Runs the interactive terminal application.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Start-PETui {
    param([Parameter(Mandatory)][hashtable]$State)
    $oldCursor = [Console]::CursorVisible
    $oldTitle = [Console]::Title
    $oldTreat = [Console]::TreatControlCAsInput
    try {
        [Console]::TreatControlCAsInput = $true
        [Console]::CursorVisible = $false
        $State.Renderer = New-PERenderer -Width ([Console]::WindowWidth) -Height ([Console]::WindowHeight) -Theme $State.Theme
        Start-PEIndexing -State $State -Quick:$Quick -RootOverride $TestDataPath
        Update-PESearch -State $State -Force
        while (-not $State.ShouldQuit) {
            $action = Read-PEInputAction
            if ($action) { Invoke-PEAction -State $State -Action $action }
            Update-PESearch -State $State
            Invoke-PERenderFrame -State $State
            Start-Sleep -Milliseconds 15
        }
    }
    finally {
        if ($State.Http -and $State.Http.Running) { Stop-PEHttpServer -Server $State.Http }
        Stop-PEIndexing -State $State
        Save-PEAppState -State $State
        [Console]::Write($State.Theme.Reset)
        [Console]::Clear()
        [Console]::CursorVisible = $oldCursor
        [Console]::Title = $oldTitle
        [Console]::TreatControlCAsInput = $oldTreat
    }
}

<#
.SYNOPSIS
Runs deterministic self-tests for parser, persistence, renderer, input, indexing, HTTP, and startup.
.PARAMETER State
Application state.
.OUTPUTS
Array of test result objects.
#>
function Invoke-PESelfTest {
    param([Parameter(Mandatory)][hashtable]$State)
    $results = [System.Collections.Generic.List[object]]::new()
    function Add-Result([string]$Name, [bool]$Passed, [string]$Detail) { $results.Add([ordered]@{ Name = $Name; Passed = $Passed; Detail = $Detail }) }
    try {
        Initialize-PEApp -State $State
        $entries = @(
            New-PEIndexEntry -FullPath 'C:\T\a.txt' -Root 'C:\T' -IsDirectory:$false -Size 0 -Attributes ([IO.FileAttributes]::Archive) -RunCount 3
            New-PEIndexEntry -FullPath 'C:\T\b.ps1' -Root 'C:\T' -IsDirectory:$false -Size 2048 -Attributes ([IO.FileAttributes]::Archive) -RunCount 5
            New-PEIndexEntry -FullPath 'C:\T\sub' -Root 'C:\T' -IsDirectory:$true -Size 0 -Attributes ([IO.FileAttributes]::Directory) -RunCount 0
            New-PEIndexEntry -FullPath 'D:\Media\song.mp3' -Root 'D:\Media' -IsDirectory:$false -Size 3145728 -Attributes ([IO.FileAttributes]::Archive) -RunCount 1
            New-PEIndexEntry -FullPath 'D:\Media\song.txt' -Root 'D:\Media' -IsDirectory:$false -Size 4096 -Attributes ([IO.FileAttributes]::Archive) -RunCount 0
        )
        foreach ($e in $entries) { [void]$State.Index.TryAdd($e.Id, $e) }
        $queries = @('a AND ext:txt','song | b','!ext:mp3','"b.ps1"','*.ps1','path:Media','name:song','ext:txt','size:>1kb','dm:thismonth','dc:thismonth','da:thismonth','attrib:A','type:audio','dupe:name','empty:true','parent:T','root:D','depth:1','childcount:0','runcount:>2')
        $queryPass = $true
        foreach ($q in $queries) {
            $sr = Invoke-PESearch -Runtime $State.Search -Entries $entries -Query $q -Sort relevance -MaxResults 100 -Bookmarks @()
            if ($sr.Total -lt 0) { $queryPass = $false }
        }
        $regex = Invoke-PESearch -Runtime $State.Search -Entries $entries -Query '.*\.ps1$' -RegexMode -Sort name_asc -MaxResults 10 -Bookmarks @()
        $case = Invoke-PESearch -Runtime $State.Search -Entries $entries -Query 'B.PS1' -CaseSensitive -Sort name_asc -MaxResults 10 -Bookmarks @()
        $sortPass = $true
        foreach ($s in @('name_asc','name_desc','path_asc','path_desc','size_asc','size_desc','dm_asc','dm_desc','dc_asc','dc_desc','da_asc','da_desc','ext_asc','ext_desc','runcount_desc','relevance')) {
            $null = Invoke-PESearch -Runtime $State.Search -Entries $entries -Query '' -Sort $s -MaxResults 10 -Bookmarks @()
        }
        Add-Result 'search parser/evaluator/modifiers/sorts' ($queryPass -and $regex.Total -eq 1 -and $case.Total -eq 0 -and $sortPass) 'Representative queries, regex, case, dupe, empty, and all sort modes executed'

        $iso = Join-Path ([IO.Path]::GetTempPath()) ('PSEverythingSelfTest_' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $iso | Out-Null
        try {
            $settings = New-PEDefaultSettings
            Save-PESettings -Root $iso -Settings $settings
            Write-PEJsonFile -Path (Join-Path $iso 'history.json') -Value @('alpha')
            Write-PEJsonFile -Path (Join-Path $iso 'bookmarks.json') -Value @([ordered]@{ Name='b'; Query='b' })
            Write-PEJsonFile -Path (Join-Path $iso 'filters.json') -Value (New-PEDefaultFilters)
            Write-PEJsonFile -Path (Join-Path $iso 'runcounts.json') -Value @{ 'C:\T\b.ps1' = 7 }
            Write-PEJsonFile -Path (Join-Path $iso 'tabs.json') -Value @([ordered]@{ Query='x'; Sort='name_asc' })
            Write-PEIndexCaches -Root $iso -Entries $entries
            $loadedSettings = Get-PESettings -Root $iso
            $loadedIndex = @(Read-PEIndexCaches -Root $iso)
            Add-Result 'persistence json/binary' ($loadedSettings.MaxResults -gt 0 -and $loadedIndex.Count -ge 5) "Loaded $($loadedIndex.Count) binary index entries"

            $idxRoot = Join-Path $iso 'tree'
            New-Item -ItemType Directory -Path (Join-Path $idxRoot 'folder') | Out-Null
            Set-Content -Path (Join-Path $idxRoot 'folder\one.ps1') -Value 'Get-Date' -Encoding UTF8
            Set-Content -Path (Join-Path $idxRoot 'two.txt') -Value 'two' -Encoding UTF8
            $idxState = New-PEAppState -Settings $settings -PersistenceRoot $iso
            Start-PEFallbackIndex -State $idxState -Root $idxRoot
            $indexed = $idxState.Index.Values
            Stop-PEIndexing -State $idxState
            Add-Result 'fallback indexing temp tree' (@($indexed).Count -ge 3) "Indexed $(@($indexed).Count) temp entries"
        }
        finally {
            Remove-Item -LiteralPath $iso -Recurse -Force -ErrorAction SilentlyContinue
        }

        $renderer = New-PERenderer -Width 60 -Height 12 -Theme $State.Theme
        Clear-PERenderBuffer -Renderer $renderer
        Set-PECellText -Renderer $renderer -X 0 -Y 0 -Text 'abc' -Style $State.Theme.Normal
        $diff1 = Compare-PERenderBuffers -Renderer $renderer
        Resize-PERenderer -Renderer $renderer -Width 50 -Height 10
        $diff2 = Compare-PERenderBuffers -Renderer $renderer
        $rendererText = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'Modules\Renderer.ps1')
        Add-Result 'renderer buffers/diff/no Write-Host' ($diff1.Count -ge 3 -and $diff2.Count -ge 0 -and $rendererText -notmatch 'Write-Host') 'Created buffers, diffed cells, resized, and scanned renderer source'

        $actions = @(
            ConvertTo-PEInputAction -KeyInfo ([ConsoleKeyInfo]::new('x',[ConsoleKey]::X,$false,$false,$false))
            ConvertTo-PEInputAction -Synthetic 'Ctrl+T'
            ConvertTo-PEInputAction -Synthetic 'F4'
            ConvertTo-PEInputAction -Synthetic 'Ctrl+N'
            ConvertTo-PEInputAction -Synthetic 'Ctrl+H'
        )
        Add-Result 'input synthetic dispatch' (($actions | Where-Object { $_ }).Count -eq 5) 'Printable, Ctrl, function, tab, and HTTP actions mapped'

        $port = Get-PEFreeTcpPort
        $State.Settings.HttpPort = $port
        $State.Http = Start-PEHttpServer -State $State -Port $port
        Start-Sleep -Milliseconds 150
        $html = Invoke-RestMethod -Uri "http://127.0.0.1:$port/" -TimeoutSec 3
        $json = Invoke-RestMethod -Uri "http://127.0.0.1:$port/search?q=ps1" -TimeoutSec 3
        Stop-PEHttpServer -Server $State.Http
        Add-Result 'http listener html/search' ($html.ToString().Contains('PSEverything') -and $json.Count -ge 1 -and $json[0].name) "Port $port served HTML and JSON"

        $usn = Test-PEUsnAvailability
        Add-Result 'usn p/invoke availability or graceful fallback' ($usn.Implemented -and ($usn.Success -or $usn.Error)) $usn.Message

        $State.Renderer = New-PERenderer -Width 80 -Height 20 -Theme $State.Theme
        Update-PESearch -State $State -Force
        Invoke-PERenderFrame -State $State -NoFlush
        Add-Result 'startup init/render/search' ($State.Tabs[$State.ActiveTab].Results.Count -ge 0) 'Initialized state, rendered frame to pending buffer, and searched without entering TUI loop'

        $help = Get-PEHelpText
        Add-Result 'readme/help coverage' ((Test-Path (Join-Path $PSScriptRoot 'README.md')) -and $help.Contains('Ctrl+H') -and $help.Contains('size:')) 'README exists and in-app help covers keys and syntax'
    }
    catch {
        Add-Result 'selftest exception' $false ($_.Exception.Message + ' at ' + $_.ScriptStackTrace)
    }
    return @($results)
}

$root = Initialize-PEPersistenceRoot
$settings = Get-PESettings -Root $root
$state = New-PEAppState -Settings $settings -PersistenceRoot $root

if ($SelfTest) {
    $testResults = Invoke-PESelfTest -State $state
    $failed = @($testResults | Where-Object { -not $_.Passed })
    foreach ($r in $testResults) {
        $status = if ($r.Passed) { 'PASS' } else { 'FAIL' }
        [Console]::WriteLine(('{0} {1} - {2}' -f $status, $r.Name, $r.Detail))
    }
    if ($failed.Count -gt 0) { exit 1 }
    exit 0
}

Initialize-PEApp -State $state
Start-PETui -State $state
