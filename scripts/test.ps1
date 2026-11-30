# Run the automated test suites. -Quick skips browser-heavy tests; -WithOllama adds real local-model tests.
param([switch]$Quick, [switch]$WithOllama)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$marker = if ($Quick) { "not browser and not ollama" } elseif ($WithOllama) { "" } else { "not ollama" }
Push-Location frontend; npx tsc -b; if ($LASTEXITCODE) { exit $LASTEXITCODE }; npm run build; Pop-Location
if ($marker) { .\.venv\Scripts\python.exe -m pytest -m $marker } else { .\.venv\Scripts\python.exe -m pytest }
exit $LASTEXITCODE
