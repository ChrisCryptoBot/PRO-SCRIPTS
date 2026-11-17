# Start the hosted wallet / sign-in service (cloud_api) on http://127.0.0.1:8780 for local development.
#
# Safe by default: with no Stripe / Twilio keys set, cards, phone codes and charges are SIMULATED, and
# CLOUD_TRANSCRIPTION defaults to "simulated" (test credits only; the recording is still transcribed on this PC).
# It will refuse to start with HOSTED_ENV=production unless SERVER_HASH_PEPPER and JWT_SECRET are set.
#
#   powershell -ExecutionPolicy Bypass -File .\start_cloud.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Py = Join-Path $env:USERPROFILE ".court-pipeline\app-venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { Write-Error "App venv not found at $Py" }
Write-Host "Starting the cloud wallet service at http://127.0.0.1:8780 ..."
Set-Location $Root
& $Py -m uvicorn cloud_api.main:app --host 127.0.0.1 --port 8780
