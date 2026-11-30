# Build the React UI into frontend/dist (served by FastAPI at /).
Set-Location (Join-Path (Split-Path $PSScriptRoot -Parent) "frontend")
npm ci; npx tsc -b; npm run build
