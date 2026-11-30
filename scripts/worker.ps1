# Run a separate worker process (set TESTPILOT_WORKER_MODE=external for the API process).
Set-Location (Split-Path $PSScriptRoot -Parent)
.\.venv\Scripts\python.exe -m app.workers.runner
