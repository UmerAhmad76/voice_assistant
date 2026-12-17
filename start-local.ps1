# Start the API, worker and frontend as independent native Windows processes.
$ErrorActionPreference = "Stop"
$backend = Join-Path $PSScriptRoot "backend"
$frontend = Join-Path $PSScriptRoot "frontend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python) -or -not (Test-Path (Join-Path $backend ".env")) -or
    -not (Test-Path (Join-Path $frontend "node_modules"))) {
    throw "First run .\setup-local.ps1 and complete PostgreSQL configuration."
}
if ($env:ESPEAK_NG_PATH) {
    if (-not (Test-Path $env:ESPEAK_NG_PATH)) { throw "Invalid ESPEAK_NG_PATH." }
} else {
    Get-Command espeak-ng -ErrorAction Stop | Out-Null
}
Start-Process -FilePath $python -WorkingDirectory $backend -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000")
Start-Process -FilePath $python -WorkingDirectory $backend -ArgumentList @("-m", "app.worker")
Start-Process -FilePath "cmd.exe" -WorkingDirectory $frontend -ArgumentList @("/k", "npm.cmd run dev -- --host 127.0.0.1")
Write-Host "Open http://localhost:5173 after the three services start."
Write-Host "Close the three service terminal windows to stop the application."
