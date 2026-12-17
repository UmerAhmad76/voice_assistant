$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) {
    # Hex avoids URL-escaping issues in DATABASE_URL.
    $dbPassword = python -c "import secrets; print(secrets.token_hex(24))"
    $jwtSecret = python -c "import secrets; print(secrets.token_hex(48))"
    if ($LASTEXITCODE -ne 0 -or -not $dbPassword -or -not $jwtSecret) { throw "Python is required to generate credentials." }
    @("POSTGRES_PASSWORD=$dbPassword", "JWT_SECRET=$jwtSecret") | Set-Content .env -Encoding ascii
}
docker compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw "Docker stack did not start." }
docker compose exec -T api python -m app.cli seed-demo-models
if ($LASTEXITCODE -ne 0) { throw "Model seed failed." }
Write-Host "Open http://localhost:5173 and register an account."
