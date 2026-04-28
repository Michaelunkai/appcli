Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Creates a search runtime containing regex cache and type macros.
.OUTPUTS
Hashtable runtime.
#>
function New-PESearchRuntime {
    [ordered]@{
        RegexCache = [ordered]@{}; RegexLru = [System.Collections.Generic.Queue[string]]::new(); MaxRegexCache = 200
        TypeMacros = @{
            audio=@('.mp3','.wav','.flac','.aac','.ogg','.m4a'); video=@('.mp4','.mkv','.avi','.mov','.wmv','.webm')
            image=@('.jpg','.jpeg','.png','.gif','.bmp','.webp','.tiff'); doc=@('.txt','.md','.pdf','.doc','.docx','.xls','.xlsx','.ppt','.pptx','.csv')
            code=@('.ps1','.psm1','.psd1','.js','.ts','.tsx','.jsx','.cs','.cpp','.c','.h','.py','.go','.rs','.java','.json','.xml','.yaml','.yml','.html','.css')
            exe=@('.exe','.cmd','.bat','.ps1','.msi'); archive=@('.zip','.7z','.rar','.tar','.gz','.bz2')
        }
    }
}

<#
.SYNOPSIS
Converts a filesystem item to the common index entry schema.
.PARAMETER FullPath
Full path to the entry.
.PARAMETER Root
Root used for depth calculation.
.PARAMETER IsDirectory
Whether the entry is a directory.
.PARAMETER Size
Entry size.
.PARAMETER Attributes
File attributes.
.PARAMETER RunCount
Persisted run count.
.OUTPUTS
Index entry object.
#>
function New-PEIndexEntry {
    param(
        [Parameter(Mandatory)][string]$FullPath,
        [string]$Root = '',
        [bool]$IsDirectory,
        [int64]$Size = 0,
        [IO.FileAttributes]$Attributes = [IO.FileAttributes]::Archive,
        [int]$RunCount = 0
    )
    $itemName = Split-Path -Leaf $FullPath
    if ([string]::IsNullOrEmpty($itemName)) { $itemName = $FullPath }
    $drive = ''
    try { $drive = ([IO.Path]::GetPathRoot($FullPath)).TrimEnd('\') } catch { $drive = '' }
    $parent = Split-Path -Parent $FullPath
    $ext = if ($IsDirectory) { '' } else { [IO.Path]::GetExtension($FullPath).ToLowerInvariant() }
    $now = Get-Date
    try { $info = if ($IsDirectory) { [IO.DirectoryInfo]::new($FullPath) } else { [IO.FileInfo]::new($FullPath) }; $dm = $info.LastWriteTime; $dc = $info.CreationTime; $da = $info.LastAccessTime } catch { $dm = $now; $dc = $now; $da = $now }
    $depth = 0
    if ($Root -and $FullPath.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) {
        $relative = $FullPath.Substring($Root.TrimEnd('\').Length).Trim('\')
        if ($relative) { $depth = ($relative -split '[\\/]').Count }
    }
    [pscustomobject]@{
        Id = ('{0}:{1}' -f $drive, $FullPath.ToLowerInvariant()); Name = $itemName; ParentFRN = 0L; FullPath = $FullPath; ParentPath = $parent
        Size = $Size; DateModified = $dm; DateCreated = $dc; DateAccessed = $da; Attributes = $Attributes; RunCount = $RunCount
        Drive = $drive; IsDirectory = $IsDirectory; Extension = $ext; ChildCount = if ($IsDirectory) { 0 } else { -1 }; Depth = $depth
    }
}

<#
.SYNOPSIS
Tokenizes a raw query string into parser tokens.
.PARAMETER Query
Raw query.
.OUTPUTS
Array of token strings.
#>
function ConvertTo-PEQueryTokens {
    param([string]$Query)
    if ([string]::IsNullOrWhiteSpace($Query)) { return @() }
    $matches = [regex]::Matches($Query, '"(?:\\"|[^"])*"|\||\S+')
    @($matches | ForEach-Object { $_.Value })
}

<#
.SYNOPSIS
Builds a compact AST supporting AND, OR, NOT, phrases, terms, and modifiers.
.PARAMETER Query
Raw query.
.OUTPUTS
Hashtable AST.
#>
function ConvertTo-PEQueryAst {
    param([string]$Query)
    $tokens = @(ConvertTo-PEQueryTokens -Query $Query)
    if ($tokens.Count -eq 0) { return @{ Type='All' } }
    $ors = [System.Collections.Generic.List[object]]::new()
    $current = [System.Collections.Generic.List[object]]::new()
    foreach ($token in $tokens) {
        if ($token -eq '|' -or $token -ieq 'OR') {
            if ($current.Count -gt 0) { $ors.Add(@{ Type='And'; Children=@($current) }); $current.Clear() }
            continue
        }
        if ($token -ieq 'AND') { continue }
        $neg = $false
        $t = $token
        if ($t -eq '!' -or $t -ieq 'NOT') { $neg = $true; continue }
        if ($t.StartsWith('!')) { $neg = $true; $t = $t.Substring(1) }
        $node = ConvertTo-PETermNode -Token $t
        if ($neg) { $node = @{ Type='Not'; Child=$node } }
        $current.Add($node)
    }
    if ($current.Count -gt 0) { $ors.Add(@{ Type='And'; Children=@($current) }) }
    if ($ors.Count -eq 1) { return $ors[0] }
    return @{ Type='Or'; Children=@($ors) }
}

<#
.SYNOPSIS
Converts one token to a term or modifier AST node.
.PARAMETER Token
Query token.
.OUTPUTS
Hashtable AST node.
#>
function ConvertTo-PETermNode {
    param([Parameter(Mandatory)][string]$Token)
    $value = $Token
    if ($value.Length -ge 2 -and $value.StartsWith('"') -and $value.EndsWith('"')) { $value = $value.Substring(1, $value.Length - 2).Replace('\"','"') }
    $colon = $value.IndexOf(':')
    if ($colon -gt 0) {
        return @{ Type='Modifier'; Key=$value.Substring(0,$colon).ToLowerInvariant(); Value=$value.Substring($colon + 1) }
    }
    return @{ Type='Term'; Value=$value }
}

<#
.SYNOPSIS
Invokes a search over indexed entries and returns ranked results.
.PARAMETER Runtime
Search runtime.
.PARAMETER Entries
Entries to search.
.PARAMETER Query
Raw query.
.PARAMETER RegexMode
Treat query as full-path regex.
.PARAMETER CaseSensitive
Use case-sensitive matching.
.PARAMETER Sort
Sort mode.
.PARAMETER MaxResults
Maximum result count.
.PARAMETER Root
Optional root scope.
.PARAMETER Bookmarks
Saved bookmarks used by bookmark filter.
.OUTPUTS
Search result object.
#>
function Invoke-PESearch {
    param(
        [Parameter(Mandatory)][hashtable]$Runtime,
        [Parameter(Mandatory)]$Entries,
        [string]$Query = '',
        [switch]$RegexMode,
        [switch]$CaseSensitive,
        [string]$Sort = 'relevance',
        [int]$MaxResults = 10000,
        [string]$Root = '',
        $Bookmarks = @()
    )
    $ast = ConvertTo-PEQueryAst -Query $Query
    $matches = [System.Collections.Generic.List[object]]::new()
    $total = 0
    $entriesArray = @($Entries)
    if ($Query -match '(?i)(^|\s)dupe:(name|true)') {
        $dupes = $entriesArray | Group-Object { $_.Name.ToLowerInvariant() } | Where-Object { $_.Count -gt 1 }
        foreach ($g in $dupes) { foreach ($e in $g.Group) { $matches.Add((Add-PERelevance -Entry $e -Query $Query)); $total++ } }
    }
    else {
        foreach ($entry in $entriesArray) {
            if ($Root -and -not $entry.FullPath.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) { continue }
            $ok = if ($RegexMode -and $Query) { Test-PERegexMatch -Runtime $Runtime -Pattern $Query -Text $entry.FullPath -CaseSensitive:$CaseSensitive } else { Test-PEAst -Runtime $Runtime -Ast $ast -Entry $entry -CaseSensitive:$CaseSensitive -Bookmarks $Bookmarks }
            if ($ok) {
                $total++
                if ($matches.Count -lt $MaxResults) { $matches.Add((Add-PERelevance -Entry $entry -Query $Query)) }
            }
        }
    }
    $sorted = Sort-PEResults -Results $matches -Sort $Sort
    [pscustomobject]@{ Results = @($sorted | Select-Object -First $MaxResults); Total = $total; Message = "Matched $total entries" }
}

<#
.SYNOPSIS
Evaluates a query AST against one entry.
.PARAMETER Runtime
Search runtime.
.PARAMETER Ast
Query AST.
.PARAMETER Entry
Index entry.
.PARAMETER CaseSensitive
Case behavior.
.PARAMETER Bookmarks
Saved bookmarks.
.OUTPUTS
Boolean match result.
#>
function Test-PEAst {
    param([hashtable]$Runtime, [hashtable]$Ast, $Entry, [switch]$CaseSensitive, $Bookmarks = @())
    switch ($Ast.Type) {
        'All' { return $true }
        'And' { foreach ($c in $Ast.Children) { if (-not (Test-PEAst -Runtime $Runtime -Ast $c -Entry $Entry -CaseSensitive:$CaseSensitive -Bookmarks $Bookmarks)) { return $false } }; return $true }
        'Or' { foreach ($c in $Ast.Children) { if (Test-PEAst -Runtime $Runtime -Ast $c -Entry $Entry -CaseSensitive:$CaseSensitive -Bookmarks $Bookmarks) { return $true } }; return $false }
        'Not' { return -not (Test-PEAst -Runtime $Runtime -Ast $Ast.Child -Entry $Entry -CaseSensitive:$CaseSensitive -Bookmarks $Bookmarks) }
        'Term' { return Test-PETerm -Runtime $Runtime -Value $Ast.Value -Entry $Entry -CaseSensitive:$CaseSensitive }
        'Modifier' { return Test-PEModifier -Runtime $Runtime -Key $Ast.Key -Value $Ast.Value -Entry $Entry -CaseSensitive:$CaseSensitive -Bookmarks $Bookmarks }
    }
    return $false
}

<#
.SYNOPSIS
Tests a filename term using exact, wildcard, or substring matching.
.PARAMETER Runtime
Search runtime.
.PARAMETER Value
Term value.
.PARAMETER Entry
Index entry.
.PARAMETER CaseSensitive
Case behavior.
.OUTPUTS
Boolean match result.
#>
function Test-PETerm {
    param([hashtable]$Runtime, [string]$Value, $Entry, [switch]$CaseSensitive)
    if ($Value -match '[*?]') { return Test-PERegexMatch -Runtime $Runtime -Pattern (Convert-PEWildcardToRegex $Value) -Text $Entry.Name -CaseSensitive:$CaseSensitive -AlreadyRegex }
    $cmp = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }
    return $Entry.Name.IndexOf($Value, $cmp) -ge 0
}

<#
.SYNOPSIS
Evaluates supported search modifiers for one entry.
.PARAMETER Runtime
Search runtime.
.PARAMETER Key
Modifier name.
.PARAMETER Value
Modifier value.
.PARAMETER Entry
Index entry.
.PARAMETER CaseSensitive
Case behavior.
.PARAMETER Bookmarks
Saved bookmarks.
.OUTPUTS
Boolean match result.
#>
function Test-PEModifier {
    param([hashtable]$Runtime, [string]$Key, [string]$Value, $Entry, [switch]$CaseSensitive, $Bookmarks = @())
    $cmp = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }
    switch ($Key) {
        'path' { return $Entry.FullPath.IndexOf($Value.Trim('"'), $cmp) -ge 0 }
        'name' { return $Entry.Name.IndexOf($Value.Trim('"'), $cmp) -ge 0 }
        'ext' { $v = $Value.Trim('"').TrimStart('.'); $comparison = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }; return $Entry.Extension.TrimStart('.').Equals($v, $comparison) }
        'size' { return Test-PENumberFilter -Number ([int64]$Entry.Size) -Expression $Value -Parser ${function:Convert-PESizeToBytes} }
        'dm' { return Test-PEDateFilter -Date $Entry.DateModified -Expression $Value }
        'dc' { return Test-PEDateFilter -Date $Entry.DateCreated -Expression $Value }
        'da' { return Test-PEDateFilter -Date $Entry.DateAccessed -Expression $Value }
        'attrib' { return Test-PEAttributeFilter -Attributes $Entry.Attributes -Expression $Value }
        'type' { if ($Value -eq 'bookmark') { return @($Bookmarks | Where-Object { $Entry.FullPath.IndexOf([string]$_.Query, $cmp) -ge 0 }).Count -gt 0 }; return $Runtime.TypeMacros.Contains($Value.ToLowerInvariant()) -and $Runtime.TypeMacros[$Value.ToLowerInvariant()].Contains($Entry.Extension.ToLowerInvariant()) }
        'dupe' { return $true }
        'empty' { return ([int64]$Entry.Size -eq 0) -or ($Entry.IsDirectory -and [int]$Entry.ChildCount -eq 0) }
        'parent' { return ([string]$Entry.ParentPath).IndexOf($Value.Trim('"'), $cmp) -ge 0 }
        'root' { $comparison = if ($CaseSensitive) { [StringComparison]::Ordinal } else { [StringComparison]::OrdinalIgnoreCase }; return ([string]$Entry.Drive).TrimEnd('\').Equals($Value.Trim('"').TrimEnd('\'), $comparison) }
        'depth' { return Test-PENumberFilter -Number ([int]$Entry.Depth) -Expression $Value -Parser ${function:ConvertTo-PEPlainInt} }
        'childcount' { return Test-PENumberFilter -Number ([int]$Entry.ChildCount) -Expression $Value -Parser ${function:ConvertTo-PEPlainInt} }
        'runcount' { return Test-PENumberFilter -Number ([int]$Entry.RunCount) -Expression $Value -Parser ${function:ConvertTo-PEPlainInt} }
        default { return $false }
    }
}

<#
.SYNOPSIS
Converts wildcard text to an anchored regex pattern.
.PARAMETER Pattern
Wildcard pattern.
.OUTPUTS
Regex string.
#>
function Convert-PEWildcardToRegex {
    param([Parameter(Mandatory)][string]$Pattern)
    '^' + [regex]::Escape($Pattern).Replace('\*','.*').Replace('\?','.') + '$'
}

<#
.SYNOPSIS
Tests regex text with a 200-entry LRU cache.
.PARAMETER Runtime
Search runtime.
.PARAMETER Pattern
Regex pattern.
.PARAMETER Text
Text to match.
.PARAMETER CaseSensitive
Case behavior.
.PARAMETER AlreadyRegex
Pattern is already a regex.
.OUTPUTS
Boolean match result.
#>
function Test-PERegexMatch {
    param([hashtable]$Runtime, [string]$Pattern, [string]$Text, [switch]$CaseSensitive, [switch]$AlreadyRegex)
    $key = "$CaseSensitive|$Pattern"
    if (-not $Runtime.RegexCache.Contains($key)) {
        $options = [Text.RegularExpressions.RegexOptions]::Compiled
        if (-not $CaseSensitive) { $options = $options -bor [Text.RegularExpressions.RegexOptions]::IgnoreCase }
        try { $Runtime.RegexCache[$key] = [regex]::new($Pattern, $options); $Runtime.RegexLru.Enqueue($key) } catch { return $false }
        while ($Runtime.RegexCache.Count -gt $Runtime.MaxRegexCache) { $old = $Runtime.RegexLru.Dequeue(); $Runtime.RegexCache.Remove($old) }
    }
    return $Runtime.RegexCache[$key].IsMatch($Text)
}

<#
.SYNOPSIS
Converts sizes with kb/mb/gb/tb suffixes to bytes.
.PARAMETER Text
Size string.
.OUTPUTS
Int64 bytes.
#>
function Convert-PESizeToBytes {
    param([string]$Text)
    if ($Text -notmatch '^(?<n>\d+(?:\.\d+)?)(?<u>kb|mb|gb|tb|b)?$') { return [int64]0 }
    $n = [double]$Matches['n']
    $unit = if ($Matches.ContainsKey('u')) { [string]$Matches['u'] } else { '' }
    switch ($unit.ToLowerInvariant()) { 'kb' { [int64]($n*1KB) } 'mb' { [int64]($n*1MB) } 'gb' { [int64]($n*1GB) } 'tb' { [int64]($n*1TB) } default { [int64]$n } }
}

<#
.SYNOPSIS
Converts plain integer text to int64.
.PARAMETER Text
Integer text.
.OUTPUTS
Int64 value.
#>
function ConvertTo-PEPlainInt {
    param([string]$Text)
    [int64]$Text
}

<#
.SYNOPSIS
Evaluates numeric comparison and range expressions.
.PARAMETER Number
Value being tested.
.PARAMETER Expression
Comparison expression.
.PARAMETER Parser
Parser script block.
.OUTPUTS
Boolean match result.
#>
function Test-PENumberFilter {
    param([int64]$Number, [string]$Expression, [scriptblock]$Parser)
    if ($Expression -match '^(?<a>.+)\.\.(?<b>.+)$') { return $Number -ge (& $Parser $Matches['a']) -and $Number -le (& $Parser $Matches['b']) }
    if ($Expression -match '^(?<op>>=|<=|>|<|=)?(?<v>.+)$') {
        $v = & $Parser $Matches['v']
        $op = if ($Matches.ContainsKey('op')) { [string]$Matches['op'] } else { '' }
        switch ($op) { '>' { return $Number -gt $v } '<' { return $Number -lt $v } '>=' { return $Number -ge $v } '<=' { return $Number -le $v } default { return $Number -eq $v } }
    }
    return $false
}

<#
.SYNOPSIS
Evaluates named and range date filters.
.PARAMETER Date
Date being tested.
.PARAMETER Expression
Date expression.
.OUTPUTS
Boolean match result.
#>
function Test-PEDateFilter {
    param([datetime]$Date, [string]$Expression)
    $today = (Get-Date).Date
    switch -Regex ($Expression.ToLowerInvariant()) {
        '^today$' { return $Date.Date -eq $today }
        '^yesterday$' { return $Date.Date -eq $today.AddDays(-1) }
        '^thisweek$' { return $Date.Date -ge $today.AddDays(-[int]$today.DayOfWeek) }
        '^thismonth$' { return $Date.Year -eq $today.Year -and $Date.Month -eq $today.Month }
        '^(?<a>\d{4}-\d{2}-\d{2})\.\.(?<b>\d{4}-\d{2}-\d{2})$' { return $Date.Date -ge ([datetime]$Matches.a).Date -and $Date.Date -le ([datetime]$Matches.b).Date }
        '^\d{4}-\d{2}-\d{2}$' { return $Date.Date -eq ([datetime]$Expression).Date }
        default { return $false }
    }
}

<#
.SYNOPSIS
Evaluates Windows file attribute filters.
.PARAMETER Attributes
File attributes.
.PARAMETER Expression
Attribute letters H,S,R,D,A.
.OUTPUTS
Boolean match result.
#>
function Test-PEAttributeFilter {
    param([IO.FileAttributes]$Attributes, [string]$Expression)
    foreach ($ch in $Expression.ToUpperInvariant().ToCharArray()) {
        $flag = switch ($ch) { 'H' { [IO.FileAttributes]::Hidden } 'S' { [IO.FileAttributes]::System } 'R' { [IO.FileAttributes]::ReadOnly } 'D' { [IO.FileAttributes]::Directory } 'A' { [IO.FileAttributes]::Archive } default { $null } }
        if ($null -ne $flag -and (($Attributes -band $flag) -ne $flag)) { return $false }
    }
    return $true
}

<#
.SYNOPSIS
Adds relevance metadata to an entry.
.PARAMETER Entry
Index entry.
.PARAMETER Query
Raw query.
.OUTPUTS
Entry copy with Relevance property.
#>
function Add-PERelevance {
    param($Entry, [string]$Query)
    $score = 10
    $q = ($Query -replace '["*?]', '').Trim().ToLowerInvariant()
    if ($q) {
        if ($Entry.Name.ToLowerInvariant() -eq $q) { $score = 100 }
        elseif ($Entry.Name.ToLowerInvariant().StartsWith($q)) { $score = 80 }
        elseif ($Entry.Name.ToLowerInvariant().Contains($q)) { $score = 60 }
        elseif ($Entry.Extension.TrimStart('.') -eq $q.TrimStart('.')) { $score = 45 }
        elseif ($Entry.FullPath.ToLowerInvariant().Contains($q)) { $score = 25 }
    }
    $Entry | Add-Member -NotePropertyName Relevance -NotePropertyValue $score -Force
    return $Entry
}

<#
.SYNOPSIS
Sorts results by a named sort mode.
.PARAMETER Results
Result entries.
.PARAMETER Sort
Sort mode.
.OUTPUTS
Sorted entries.
#>
function Sort-PEResults {
    param($Results, [string]$Sort)
    switch ($Sort) {
        'name_asc' { $Results | Sort-Object Name, FullPath }
        'name_desc' { $Results | Sort-Object Name, FullPath -Descending }
        'path_asc' { $Results | Sort-Object FullPath }
        'path_desc' { $Results | Sort-Object FullPath -Descending }
        'size_asc' { $Results | Sort-Object Size, Name }
        'size_desc' { $Results | Sort-Object Size, Name -Descending }
        'dm_asc' { $Results | Sort-Object DateModified }
        'dm_desc' { $Results | Sort-Object DateModified -Descending }
        'dc_asc' { $Results | Sort-Object DateCreated }
        'dc_desc' { $Results | Sort-Object DateCreated -Descending }
        'da_asc' { $Results | Sort-Object DateAccessed }
        'da_desc' { $Results | Sort-Object DateAccessed -Descending }
        'ext_asc' { $Results | Sort-Object Extension, Name }
        'ext_desc' { $Results | Sort-Object Extension, Name -Descending }
        'runcount_desc' { $Results | Sort-Object RunCount, Name -Descending }
        default { $Results | Sort-Object Relevance, Name -Descending }
    }
}

<#
.SYNOPSIS
Returns the next sort mode in the UI cycle.
.PARAMETER Current
Current sort mode.
.OUTPUTS
Next sort mode string.
#>
function Get-PENextSortMode {
    param([string]$Current)
    $modes = @('relevance','name_asc','name_desc','path_asc','path_desc','size_asc','size_desc','dm_desc','dm_asc','dc_desc','da_desc','ext_asc','ext_desc','runcount_desc')
    $i = $modes.IndexOf($Current)
    return $modes[(($i + 1) % $modes.Count)]
}
