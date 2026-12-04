# Market Simulator launcher: starts the server + public tunnel and KEEPS THEM ALIVE.
#   - restarts the server or tunnel if either crashes or stops answering
#   - stops Windows from sleeping while it runs
#   - writes the public link to public-link.txt
# Usage:  double-click run.bat   (or:  powershell -ExecutionPolicy Bypass -File run.ps1 [-NoTunnel] [-Token my-secret])
param([string]$Token = $(if ($env:ADMIN_TOKEN) { $env:ADMIN_TOKEN } else { "my-secret" }), [switch]$NoTunnel, [int]$Port = 8000)
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
$env:ADMIN_TOKEN = $Token
$py = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }

# keep the laptop awake (and the Wi-Fi adapter powered) while this window is open
Add-Type -Namespace Win -Name Pwr -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
[void][Win.Pwr]::SetThreadExecutionState(0x80000003)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED

function Stop-Port($p) { Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }
function Healthy { try { (Invoke-WebRequest "http://localhost:$Port/api/state" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200 } catch { $false } }

$script:srv = $null; $script:tun = $null; $script:link = ""
function Start-Server {
  Stop-Port $Port
  $script:srv = Start-Process -FilePath $py -ArgumentList "-m","uvicorn","app.main:app","--host","0.0.0.0","--port","$Port","--log-level","warning","--timeout-keep-alive","30" `
    -WindowStyle Minimized -PassThru -RedirectStandardError server.err.log -RedirectStandardOutput server.out.log
  for ($i = 0; $i -lt 30 -and -not (Healthy); $i++) { Start-Sleep 1 }
  Write-Host ("[{0}] server {1}" -f (Get-Date -f HH:mm:ss), $(if (Healthy) { "up" } else { "FAILED to start - see server.err.log" }))
}
function Start-Tunnel {
  Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force
  Remove-Item tunnel.log -ErrorAction SilentlyContinue
  # http2 (TCP) is far more reliable than QUIC on college / office Wi-Fi
  $script:tun = Start-Process -FilePath cloudflared -ArgumentList "tunnel","--url","http://localhost:$Port","--protocol","http2","--edge-ip-version","4","--logfile","tunnel.log" -WindowStyle Minimized -PassThru
  $script:link = ""
  for ($i = 0; $i -lt 40 -and -not $script:link; $i++) {
    Start-Sleep 1
    if (Test-Path tunnel.log) { $m = Select-String -Path tunnel.log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1; if ($m) { $script:link = $m.Matches[0].Value } }
  }
  if ($script:link) { Set-Content public-link.txt $script:link; Write-Host ("[{0}] PUBLIC LINK: {1}   (saved to public-link.txt)" -f (Get-Date -f HH:mm:ss), $script:link) -ForegroundColor Green }
  else { Write-Host "tunnel did not come up - retrying" -ForegroundColor Yellow }
}
function Tunnel-Ok { if (-not $script:link -or $script:tun.HasExited) { return $false }; try { (Invoke-WebRequest "$($script:link)/api/state" -UseBasicParsing -TimeoutSec 15).StatusCode -eq 200 } catch { $false } }

Write-Host "Market Simulator  |  admin token: $Token  |  Ctrl+C or close this window to stop" -ForegroundColor Cyan
Start-Server
if (-not $NoTunnel) { Start-Tunnel }
try {
  $n = 0; $tunBad = 0
  while ($true) {
    Start-Sleep 15; $n++
    if ($script:srv.HasExited -or -not (Healthy)) { Write-Host "[$(Get-Date -f HH:mm:ss)] server not answering - restarting" -ForegroundColor Yellow; Start-Server }
    if (-not $NoTunnel -and $n % 4 -eq 0) {            # check the public link once a minute
      if (Tunnel-Ok) { $tunBad = 0 } else { $tunBad++ }
      if ($tunBad -ge 2) { Write-Host "[$(Get-Date -f HH:mm:ss)] tunnel down - restarting (the link will CHANGE, re-share it)" -ForegroundColor Yellow; Start-Tunnel; $tunBad = 0 }
    }
  }
} finally {
  [void][Win.Pwr]::SetThreadExecutionState(0x80000000)
  Stop-Port $Port; Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force
}
