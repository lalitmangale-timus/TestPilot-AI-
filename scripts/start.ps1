# Start TestPilot AI on http://127.0.0.1:8090 (same command as the original POC).
# Optional: -Port 8091 ; -WithFixture also starts the demo site on 8765 and allowlists it.
param([int]$Port = 8090, [switch]$WithFixture)
Set-Location (Split-Path $PSScriptRoot -Parent)
$inUse = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($inUse) { Write-Host "Port $Port is already in use by PID $($inUse[0].OwningProcess). Choose another port with -Port." -ForegroundColor Yellow; exit 1 }
if ($WithFixture) {
  $env:TESTPILOT_INTERNAL_ALLOWLIST = "127.0.0.1:8765"
  Start-Process -FilePath .\.venv\Scripts\python.exe -ArgumentList "-m","fixtures.demo_site.server","--port","8765" -WindowStyle Minimized
  Write-Host "Demo fixture site on http://127.0.0.1:8765 (allowlisted for this server process)"
}
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port $Port
