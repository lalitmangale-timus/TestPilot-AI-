# Create a demo admin, organization and a project authorized for the local fixture site (idempotent).
param([string]$Email = "admin@example.local", [string]$Password = "")
Set-Location (Split-Path $PSScriptRoot -Parent)
$args2 = @("scripts\seed_demo.py", "--email", $Email)
if ($Password) { $args2 += @("--password", $Password) }
.\.venv\Scripts\python.exe @args2
