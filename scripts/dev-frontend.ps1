# Vite dev server on http://127.0.0.1:5180 with /api proxied to the backend on 8090.
Set-Location (Join-Path (Split-Path $PSScriptRoot -Parent) "frontend")
npm run dev
