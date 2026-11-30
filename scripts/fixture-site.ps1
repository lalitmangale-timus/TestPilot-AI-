# Run the local intentional-defect demo website. Use -Variant b to simulate a visual change.
param([int]$Port = 8765, [ValidateSet("a","b")][string]$Variant = "a")
Set-Location (Split-Path $PSScriptRoot -Parent)
.\.venv\Scripts\python.exe -m fixtures.demo_site.server --port $Port --variant $Variant
