# Launch Pro Scripts local engine + built React UI on http://127.0.0.1:8770
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$EngineDir = Join-Path $Root "engine"
$Py = Join-Path $env:USERPROFILE ".court-pipeline\app-venv\Scripts\python.exe"

if (-not (Test-Path $Py)) {
    Write-Error "App venv not found at $Py"
}

Write-Host "Starting Pro Scripts engine + UI at http://127.0.0.1:8770 ..."
Set-Location $EngineDir
& $Py -m pro_scripts.app
