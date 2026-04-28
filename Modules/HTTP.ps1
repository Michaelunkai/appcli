Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

<#
.SYNOPSIS
Starts a localhost HttpListener search server.
.PARAMETER State
Application state.
.PARAMETER Port
TCP port.
.OUTPUTS
Server state object.
#>
function Start-PEHttpServer {
    param([hashtable]$State, [int]$Port)
    $listener = [Net.HttpListener]::new()
    $prefix = "http://127.0.0.1:$Port/"
    $listener.Prefixes.Add($prefix)
    try { $listener.Start() } catch { return [ordered]@{ Running=$false; Port=$Port; Message="HTTP failed: $($_.Exception.Message)" } }
    $ps = [PowerShell]::Create()
    $root = if ($script:PSEverythingRoot) { $script:PSEverythingRoot } else { Split-Path -Parent $PSScriptRoot }
    $null = $ps.AddScript({
        param($listener, $state, $root)
        . (Join-Path $root 'Modules\Search.ps1')
        . (Join-Path $root 'Modules\HTTP.ps1')
        while ($listener.IsListening) {
            try {
                $ctx = $listener.GetContext()
                Invoke-PEHttpRequest -Context $ctx -State $state
            } catch {
                if ($listener.IsListening) { Start-Sleep -Milliseconds 50 }
            }
        }
    }).AddArgument($listener).AddArgument($State).AddArgument($root)
    $handle = $ps.BeginInvoke()
    [ordered]@{ Running=$true; Port=$Port; Prefix=$prefix; Listener=$listener; PowerShell=$ps; Handle=$handle; Message="HTTP listening on $prefix" }
}

<#
.SYNOPSIS
Stops an HTTP server cleanly.
.PARAMETER Server
Server state object.
.OUTPUTS
None.
#>
function Stop-PEHttpServer {
    param([hashtable]$Server)
    if (-not $Server) { return }
    try { if ($Server.Listener) { $Server.Listener.Stop(); $Server.Listener.Close() } } catch {}
    try { if ($Server.PowerShell) { $Server.PowerShell.Stop(); $Server.PowerShell.Dispose() } } catch {}
    $Server.Running = $false
}

<#
.SYNOPSIS
Handles one HTTP request.
.PARAMETER Context
HttpListenerContext.
.PARAMETER State
Application state.
.OUTPUTS
None.
#>
function Invoke-PEHttpRequest {
    param([Net.HttpListenerContext]$Context, [hashtable]$State)
    $path = $Context.Request.Url.AbsolutePath
    if ($path -eq '/search') {
        $q = [Uri]::UnescapeDataString([string]$Context.Request.QueryString['q'])
        $r = Invoke-PESearch -Runtime $State.Search -Entries $State.Index.Values -Query $q -Sort relevance -MaxResults 200 -Bookmarks $State.Bookmarks
        $body = @($r.Results | Select-Object @{n='name';e={$_.Name}}, @{n='path';e={$_.FullPath}}, size, @{n='dateModified';e={$_.DateModified.ToString('o')}}) | ConvertTo-Json -Depth 4
        Send-PEHttpResponse -Context $Context -Body $body -ContentType 'application/json; charset=utf-8'
        return
    }
    $html = @'
<!doctype html><meta charset="utf-8"><title>PSEverything</title>
<style>body{font-family:Consolas,monospace;background:#111827;color:#e5e7eb}input{width:80%;font:inherit;padding:8px}li{margin:4px 0}</style>
<h1>PSEverything localhost search</h1><input id="q" autofocus aria-label="Search"><ul id="r"></ul>
<script>
async function run(){const q=document.getElementById('q').value; const data=await fetch('/search?q='+encodeURIComponent(q)).then(r=>r.json()); document.getElementById('r').innerHTML=data.map(x=>`<li><b>${x.name}</b> ${x.path} ${x.size}</li>`).join('')}
document.getElementById('q').addEventListener('input',run); run();
</script>
'@
    Send-PEHttpResponse -Context $Context -Body $html -ContentType 'text/html; charset=utf-8'
}

<#
.SYNOPSIS
Writes an HTTP response.
.PARAMETER Context
HttpListenerContext.
.PARAMETER Body
Response body.
.PARAMETER ContentType
Content type.
.OUTPUTS
None.
#>
function Send-PEHttpResponse {
    param([Net.HttpListenerContext]$Context, [string]$Body, [string]$ContentType)
    $bytes = [Text.Encoding]::UTF8.GetBytes($Body)
    $Context.Response.ContentType = $ContentType
    $Context.Response.ContentLength64 = $bytes.Length
    $Context.Response.OutputStream.Write($bytes,0,$bytes.Length)
    $Context.Response.OutputStream.Close()
}

<#
.SYNOPSIS
Finds a free localhost TCP port.
.OUTPUTS
Port number.
#>
function Get-PEFreeTcpPort {
    $tcp = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $tcp.Start()
    try { return ([Net.IPEndPoint]$tcp.LocalEndpoint).Port }
    finally { $tcp.Stop() }
}
