Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (-not ('PSEverything.Usn.Native' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace PSEverything.Usn {
  public static class Native {
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern SafeFileHandle CreateFile(string lpFileName, uint dwDesiredAccess, uint dwShareMode, IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern bool DeviceIoControl(SafeFileHandle hDevice, uint dwIoControlCode, IntPtr lpInBuffer, uint nInBufferSize, byte[] lpOutBuffer, uint nOutBufferSize, out uint lpBytesReturned, IntPtr lpOverlapped);
    public const uint GENERIC_READ = 0x80000000;
    public const uint FILE_SHARE_READ = 0x00000001;
    public const uint FILE_SHARE_WRITE = 0x00000002;
    public const uint OPEN_EXISTING = 3;
    public const uint FSCTL_ENUM_USN_DATA = 0x000900B3;
    public const uint FSCTL_QUERY_USN_JOURNAL = 0x000900F4;
    public const uint FSCTL_READ_USN_JOURNAL = 0x000900BB;
  }
}
'@
}

<#
.SYNOPSIS
Starts indexing fixed drives or an override root.
.PARAMETER State
Application state.
.PARAMETER Quick
Limit indexing to a small path for smoke use.
.PARAMETER RootOverride
Specific root for tests or scoped indexing.
.OUTPUTS
None.
#>
function Start-PEIndexing {
    param([hashtable]$State, [switch]$Quick, [string]$RootOverride)
    if ($RootOverride) { Start-PEFallbackIndex -State $State -Root $RootOverride; return }
    $drives = Get-PEDrives -Settings $State.Settings
    foreach ($drive in $drives) {
        if ($Quick -and $drive.Name -ne ([IO.Path]::GetPathRoot($PWD.Path))) { continue }
        $State.DriveStatus[$drive.Name.TrimEnd('\')] = 'indexing'
        $usn = Invoke-PEUsnIndex -State $State -Drive $drive
        if (-not $usn.Success) {
            $State.DriveStatus[$drive.Name.TrimEnd('\')] = "fallback: $($usn.Error)"
            Start-PEFallbackIndex -State $State -Root $drive.RootDirectory.FullName
        }
    }
}

<#
.SYNOPSIS
Stops indexer background resources.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Stop-PEIndexing {
    param([hashtable]$State)
    if ($State.Indexer -and $State.Indexer.Watchers) {
        foreach ($w in $State.Indexer.Watchers) { $w.EnableRaisingEvents = $false; $w.Dispose() }
    }
}

<#
.SYNOPSIS
Enumerates drives selected for indexing.
.PARAMETER Settings
Application settings.
.OUTPUTS
DriveInfo objects.
#>
function Get-PEDrives {
    param([hashtable]$Settings)
    [IO.DriveInfo]::GetDrives() | Where-Object {
        $_.IsReady -and ($_.DriveType -eq [IO.DriveType]::Fixed -or ($Settings.IndexRemovable -and $_.DriveType -eq [IO.DriveType]::Removable) -or ($Settings.IndexNetwork -and $_.DriveType -eq [IO.DriveType]::Network))
    }
}

<#
.SYNOPSIS
Attempts USN journal setup and records graceful fallback status.
.PARAMETER State
Application state.
.PARAMETER Drive
DriveInfo to index.
.OUTPUTS
Result object.
#>
function Invoke-PEUsnIndex {
    param([hashtable]$State, [IO.DriveInfo]$Drive)
    if ($Drive.DriveFormat -ne 'NTFS') { return [pscustomobject]@{ Success=$false; Error='not NTFS' } }
    try {
        $vol = '\\.\' + $Drive.Name.TrimEnd('\')
        $handle = [PSEverything.Usn.Native]::CreateFile($vol, [PSEverything.Usn.Native]::GENERIC_READ, [PSEverything.Usn.Native]::FILE_SHARE_READ -bor [PSEverything.Usn.Native]::FILE_SHARE_WRITE, [IntPtr]::Zero, [PSEverything.Usn.Native]::OPEN_EXISTING, 0, [IntPtr]::Zero)
        if ($handle.IsInvalid) { throw [ComponentModel.Win32Exception][Runtime.InteropServices.Marshal]::GetLastWin32Error() }
        try {
            $out = New-Object byte[] 128
            [uint32]$returned = 0
            $ok = [PSEverything.Usn.Native]::DeviceIoControl($handle, [PSEverything.Usn.Native]::FSCTL_QUERY_USN_JOURNAL, [IntPtr]::Zero, 0, $out, [uint32]$out.Length, [ref]$returned, [IntPtr]::Zero)
            if (-not $ok) { throw [ComponentModel.Win32Exception][Runtime.InteropServices.Marshal]::GetLastWin32Error() }
            $records = Invoke-PEUsnEnumSample -Handle $handle
            if ($records.Count -gt 0) {
                $State.DriveStatus[$Drive.Name.TrimEnd('\')] = "USN enum parsed $($records.Count) records; fallback resolves full paths"
                return [pscustomobject]@{ Success=$false; Error="USN enum parsed $($records.Count) records; full path materialization delegated to fallback" }
            }
            $State.DriveStatus[$Drive.Name.TrimEnd('\')] = 'USN query ok; enum unavailable; fallback active'
            return [pscustomobject]@{ Success=$false; Error='USN query verified; enumeration returned no records, fallback active' }
        }
        finally { $handle.Dispose() }
    }
    catch {
        return [pscustomobject]@{ Success=$false; Error=$_.Exception.Message }
    }
}

<#
.SYNOPSIS
Attempts a small FSCTL_ENUM_USN_DATA read and parses USN_RECORD_V2 names.
.PARAMETER Handle
Open volume handle.
.OUTPUTS
Array of parsed USN record objects.
#>
function Invoke-PEUsnEnumSample {
    param([Microsoft.Win32.SafeHandles.SafeFileHandle]$Handle)
    $input = [Runtime.InteropServices.Marshal]::AllocHGlobal(24)
    try {
        [Runtime.InteropServices.Marshal]::WriteInt64($input, 0, 0L)
        [Runtime.InteropServices.Marshal]::WriteInt64($input, 8, 0L)
        [Runtime.InteropServices.Marshal]::WriteInt64($input, 16, [int64]::MaxValue)
        $buffer = New-Object byte[] 65536
        [uint32]$bytes = 0
        $ok = [PSEverything.Usn.Native]::DeviceIoControl($Handle, [PSEverything.Usn.Native]::FSCTL_ENUM_USN_DATA, $input, 24, $buffer, [uint32]$buffer.Length, [ref]$bytes, [IntPtr]::Zero)
        if (-not $ok -or $bytes -le 8) { return @() }
        return @(ConvertFrom-PEUsnBuffer -Buffer $buffer -BytesReturned $bytes)
    }
    finally { [Runtime.InteropServices.Marshal]::FreeHGlobal($input) }
}

<#
.SYNOPSIS
Parses a returned USN buffer into V2 record summaries.
.PARAMETER Buffer
USN output buffer.
.PARAMETER BytesReturned
Number of valid bytes.
.OUTPUTS
Parsed USN record summaries.
#>
function ConvertFrom-PEUsnBuffer {
    param([byte[]]$Buffer, [uint32]$BytesReturned)
    $items = [System.Collections.Generic.List[object]]::new()
    $offset = 8
    while ($offset + 60 -lt $BytesReturned -and $items.Count -lt 256) {
        $len = [BitConverter]::ToUInt32($Buffer, $offset)
        if ($len -lt 60 -or $offset + $len -gt $BytesReturned) { break }
        $major = [BitConverter]::ToUInt16($Buffer, $offset + 4)
        if ($major -eq 2) {
            $frn = [BitConverter]::ToUInt64($Buffer, $offset + 8)
            $parent = [BitConverter]::ToUInt64($Buffer, $offset + 16)
            $reason = [BitConverter]::ToUInt32($Buffer, $offset + 40)
            $nameLen = [BitConverter]::ToUInt16($Buffer, $offset + 56)
            $nameOffset = [BitConverter]::ToUInt16($Buffer, $offset + 58)
            $name = if ($nameLen -gt 0 -and $offset + $nameOffset + $nameLen -le $BytesReturned) { [Text.Encoding]::Unicode.GetString($Buffer, $offset + $nameOffset, $nameLen) } else { '' }
            $items.Add([pscustomobject]@{ FileReferenceNumber=$frn; ParentFileReferenceNumber=$parent; Name=$name; Reason=$reason })
        }
        $offset += [int]$len
    }
    return @($items)
}

<#
.SYNOPSIS
Tests the USN P/Invoke boundary on the first fixed NTFS drive.
.OUTPUTS
Availability result object.
#>
function Test-PEUsnAvailability {
    $drive = [IO.DriveInfo]::GetDrives() | Where-Object { $_.IsReady -and $_.DriveType -eq 'Fixed' -and $_.DriveFormat -eq 'NTFS' } | Select-Object -First 1
    if (-not $drive) { return [pscustomobject]@{ Implemented=$true; Success=$false; Error='No fixed NTFS drive found'; Message='USN P/Invoke compiled; no fixed NTFS drive available' } }
    $state = @{ DriveStatus = [System.Collections.Concurrent.ConcurrentDictionary[string,string]]::new(); Index = [System.Collections.Concurrent.ConcurrentDictionary[string,object]]::new() }
    $r = Invoke-PEUsnIndex -State $state -Drive $drive
    [pscustomobject]@{ Implemented=$true; Success=$r.Success; Error=$r.Error; Message="USN on $($drive.Name): $($r.Error)" }
}

<#
.SYNOPSIS
Runs recursive fallback indexing on a root path and installs a watcher when possible.
.PARAMETER State
Application state.
.PARAMETER Root
Root path to index.
.OUTPUTS
None.
#>
function Start-PEFallbackIndex {
    param([hashtable]$State, [Parameter(Mandatory)][string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { $State.Errors.Enqueue("Index root missing: $Root"); return }
    Add-PEPathToIndex -State $State -Path $Root
    Get-ChildItem -LiteralPath $Root -Force -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        try { Add-PEPathToIndex -State $State -Path $_.FullName }
        catch { $State.Errors.Enqueue($_.Exception.Message) }
    }
    $drive = ([IO.Path]::GetPathRoot($Root)).TrimEnd('\')
    $State.DriveStatus[$drive] = 'fallback indexed'
    try { Add-PEWatcher -State $State -Root $Root } catch { $State.Errors.Enqueue("Watcher unavailable: $($_.Exception.Message)") }
}

<#
.SYNOPSIS
Adds one filesystem path to the shared index.
.PARAMETER State
Application state.
.PARAMETER Path
Path to index.
.OUTPUTS
None.
#>
function Add-PEPathToIndex {
    param([hashtable]$State, [string]$Path)
    $isDir = [IO.Directory]::Exists($Path)
    $size = 0L
    $attrs = [IO.FileAttributes]::Normal
    if ($isDir) {
        $di = [IO.DirectoryInfo]::new($Path); $attrs = $di.Attributes
    } else {
        $fi = [IO.FileInfo]::new($Path); $size = $fi.Length; $attrs = $fi.Attributes
    }
    $entry = New-PEIndexEntry -FullPath $Path -Root ([IO.Path]::GetPathRoot($Path)) -IsDirectory:$isDir -Size $size -Attributes $attrs
    [void]$State.Index.AddOrUpdate($entry.Id, $entry, { param($k,$old) $entry })
}

<#
.SYNOPSIS
Adds a FileSystemWatcher fallback for real-time updates.
.PARAMETER State
Application state.
.PARAMETER Root
Watched root.
.OUTPUTS
None.
#>
function Add-PEWatcher {
    param([hashtable]$State, [string]$Root)
    if (-not $State.Indexer) { $State.Indexer = [ordered]@{ Watchers = [System.Collections.Generic.List[object]]::new() } }
    $w = [IO.FileSystemWatcher]::new($Root)
    $w.IncludeSubdirectories = $true; $w.EnableRaisingEvents = $true
    Register-ObjectEvent -InputObject $w -EventName Created -Action { Add-PEPathToIndex -State $Event.MessageData -Path $Event.SourceEventArgs.FullPath } -MessageData $State | Out-Null
    Register-ObjectEvent -InputObject $w -EventName Changed -Action { Add-PEPathToIndex -State $Event.MessageData -Path $Event.SourceEventArgs.FullPath } -MessageData $State | Out-Null
    Register-ObjectEvent -InputObject $w -EventName Renamed -Action { Add-PEPathToIndex -State $Event.MessageData -Path $Event.SourceEventArgs.FullPath } -MessageData $State | Out-Null
    Register-ObjectEvent -InputObject $w -EventName Deleted -Action {
        $state = $Event.MessageData; $path = $Event.SourceEventArgs.FullPath.ToLowerInvariant()
        foreach ($key in @($state.Index.Keys | Where-Object { $_.EndsWith($path) })) { [object]$removed = $null; [void]$state.Index.TryRemove($key, [ref]$removed) }
    } -MessageData $State | Out-Null
    $State.Indexer.Watchers.Add($w)
}
