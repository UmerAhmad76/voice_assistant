# Native Windows setup. Existing PostgreSQL is required; this script never resets databases.
param(
    [string]$Model = "small"
)
$ErrorActionPreference = "Stop"
$backend = Join-Path $PSScriptRoot "backend"
$frontend = Join-Path $PSScriptRoot "frontend"
$envFile = Join-Path $backend ".env"
$python = Join-Path $backend ".venv\Scripts\python.exe"

function Check-Exit([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit $LASTEXITCODE)." }
}

Get-Command python -ErrorAction Stop | Out-Null
Get-Command npm.cmd -ErrorAction Stop | Out-Null
if ($env:ESPEAK_NG_PATH) {
    if (-not (Test-Path $env:ESPEAK_NG_PATH)) { throw "ESPEAK_NG_PATH does not point to an executable." }
} else {
    Get-Command espeak-ng -ErrorAction Stop | Out-Null
}

if (-not (Test-Path $envFile)) {
    $secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
    Check-Exit "JWT secret generation"
    if (-not $secret) { throw "Could not generate JWT secret." }
    $content = Get-Content (Join-Path $backend ".env.example") -Raw
    $content = $content.Replace("CHANGE_ME_generate_a_long_random_secret_at_least_32_chars", $secret)
    Set-Content -Path $envFile -Value $content -Encoding ascii
    Write-Host "Created backend\.env with a random JWT secret."
    Write-Host "Create your PostgreSQL database and set DATABASE_URL in backend\.env. Then run setup-local.ps1 again."
    Write-Host "See docs/verify-setup.md for SQL commands."
    return
}
$config = Get-Content $envFile -Raw
if ($config -notmatch '(?m)^DATABASE_URL=\S+' -or $config -match '(?m)^DATABASE_URL=.*CHANGE_ME') {
    throw "Set a real DATABASE_URL in backend\.env before continuing."
}
if ($config -notmatch '(?m)^JWT_SECRET=\S{32,}' -or $config -match '(?m)^JWT_SECRET=CHANGE_ME') {
    throw "Set JWT_SECRET to a random value of at least 32 characters in backend\.env."
}

Push-Location $backend
try {
    if (-not (Test-Path $python)) {
        python -m venv .venv
        Check-Exit "Virtual environment creation"
    }
    & $python -m pip install -r requirements-ml.txt -r requirements-dev.txt
    Check-Exit "Python dependency installation"
    & $python -m alembic upgrade head
    Check-Exit "PostgreSQL migrations"
    Write-Host "Checking real speech providers. First run downloads the model and may take several minutes."
    & $python -m app.cli prepare-speech --model-size $Model
    Check-Exit "Real speech preflight and model routing"
} finally {
    Pop-Location
}

Push-Location $frontend
try {
    npm.cmd ci
    Check-Exit "Frontend dependencies"
    npm.cmd run build
    Check-Exit "Frontend build"
} finally {
    Pop-Location
}
Write-Host "Setup complete. Run .\start-local.ps1"
