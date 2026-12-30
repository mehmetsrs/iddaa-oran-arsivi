# Windows: tüm testleri çalıştırır.  Kullanım:  powershell -File scripts\test.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
python -m pytest -q -p no:warnings
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "Testler geçti."
