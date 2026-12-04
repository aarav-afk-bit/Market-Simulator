# One-time deploy of the Market Simulator to Vercel.  Run via deploy.bat (double-click).
# Needs: Node.js (you have it), a free Vercel account, and a free Postgres database (Neon / Supabase) connection string.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$vc = @("--yes", "vercel@latest")
function Vercel { & npx.cmd @vc @args }

Write-Host "`n=== Market Simulator -> Vercel ===" -ForegroundColor Cyan
Vercel whoami 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "Log in to Vercel (a browser tab will open)..." -ForegroundColor Yellow; Vercel login }

Write-Host "`nPaste your Postgres connection string (input is hidden)." -ForegroundColor Yellow
Write-Host "  Supabase: Project > Connect > 'Transaction pooler' URI (region Mumbai).  Neon: copy the pooled connection string."
$sec = Read-Host "DATABASE_URL" -AsSecureString
$db = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
if ($db -notmatch "^postgres") { throw "That does not look like a Postgres URL (should start with postgresql://)" }

$tok = Read-Host "Admin password for /admin (press Enter for a random one)"
if (-not $tok) { $tok = -join ((48..57) + (97..122) | Get-Random -Count 14 | ForEach-Object { [char]$_ }) }
$seed = Get-Random -Minimum 10000 -Maximum 99999

Vercel link --yes --project market-sim
foreach ($kv in @(@("DATABASE_URL", $db), @("ADMIN_TOKEN", $tok), @("SIM_SEED", "$seed"))) {
  $kv[1] | & npx.cmd @vc env add $kv[0] production --force | Out-Null
  Write-Host "  set $($kv[0])"
}
Write-Host "`nDeploying..." -ForegroundColor Cyan
$out = Vercel deploy --prod --yes 2>&1 | Tee-Object -Variable log
$url = ($log | Select-String -Pattern "https://[a-z0-9.-]+\.vercel\.app" -AllMatches | ForEach-Object { $_.Matches.Value } | Select-Object -Last 1)
if (-not $url) { throw "Could not find the deployment URL in the output above." }
Set-Content vercel-link.txt "$url`nadmin: $url/admin`nadmin password: $tok"
Write-Host "`nDeployed: $url" -ForegroundColor Green
try { Start-Sleep 5; $r = Invoke-WebRequest "$url/api/state" -UseBasicParsing -TimeoutSec 40; Write-Host "Health check OK ($($r.StatusCode))" -ForegroundColor Green } catch { Write-Host "Health check failed: $($_.Exception.Message)" -ForegroundColor Red }
Write-Host "`nShare:  $url`nAdmin:  $url/admin   password: $tok   (also saved in vercel-link.txt)"
