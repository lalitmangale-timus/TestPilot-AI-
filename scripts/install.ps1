# TestPilot AI - install dependencies (Windows PowerShell). Run from the project root:  .\scripts\install.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .\.venv\Scripts\python.exe)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium firefox webkit
Push-Location frontend; npm ci; npm run build; Pop-Location
Push-Location tools; npm ci; Pop-Location      # axe-core (vendored copy refreshed below) + optional Lighthouse
Copy-Item tools\node_modules\axe-core\axe.min.js app\accessibility\vendor\axe.min.js -Force
.\.venv\Scripts\python.exe -m app.database.migrate
Write-Host "Install complete. Start with .\scripts\start.ps1" -ForegroundColor Green
