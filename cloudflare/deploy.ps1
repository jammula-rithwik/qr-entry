# Deploys the scanner to Cloudflare Workers + D1. Free plan, no card.
#
#   cd cloudflare
#   .\deploy.ps1
#
# It will open your browser once so you can sign in (email is enough, no card).
# Afterwards it creates the database, loads your 200 codes, deploys, and prints
# the permanent link.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:WRANGLER_SEND_METRICS = "false"

function Fail($message) {
    Write-Host ""
    Write-Host $message -ForegroundColor Red
    exit 1
}

# ---------- 1. Sign in ----------
Write-Host "Checking Cloudflare sign-in..." -ForegroundColor Cyan
$who = (cmd /c "npx wrangler whoami 2>&1" | Out-String)
if ($who -match "not authenticated") {
    Write-Host ""
    Write-Host "A browser tab will open. Sign in or create a free account (no card)," -ForegroundColor Yellow
    Write-Host "then click Allow. This window continues on its own." -ForegroundColor Yellow
    Write-Host ""
    cmd /c "npx wrangler login 2>&1" | Out-Host
    $who = (cmd /c "npx wrangler whoami 2>&1" | Out-String)
    if ($who -match "not authenticated") { Fail "Sign-in did not complete. Run this script again once you are signed in." }
}

# ---------- 2. Database ----------
Write-Host "Locating the D1 database..." -ForegroundColor Cyan
$db = $null
try {
    $list = (cmd /c "npx wrangler d1 list --json 2>&1" | Out-String) | ConvertFrom-Json
    $db = $list | Where-Object { $_.name -eq "qr-entry" } | Select-Object -First 1
} catch { }

if (-not $db) {
    Write-Host "Creating the qr-entry database..." -ForegroundColor Cyan
    cmd /c "npx wrangler d1 create qr-entry 2>&1" | Out-Host
    try {
        $list = (cmd /c "npx wrangler d1 list --json 2>&1" | Out-String) | ConvertFrom-Json
        $db = $list | Where-Object { $_.name -eq "qr-entry" } | Select-Object -First 1
    } catch { }
}

if (-not $db) { Fail "Could not find or create the D1 database. Run 'npx wrangler d1 list' to check." }
$dbId = $db.uuid
Write-Host "  database: $dbId"

$config = Get-Content "wrangler.jsonc" -Raw
$config = [regex]::Replace($config, '"database_id":\s*"[^"]*"', "`"database_id`": `"$dbId`"")
Set-Content "wrangler.jsonc" $config -NoNewline

# ---------- 3. Schema and codes ----------
Write-Host "Creating the table..." -ForegroundColor Cyan
cmd /c "npx wrangler d1 execute qr-entry --remote --yes --file=schema.sql 2>&1" | Out-String | Write-Host

Write-Host "Loading your issued codes (hashes only)..." -ForegroundColor Cyan
cmd /c "npx wrangler d1 execute qr-entry --remote --yes --file=seed.sql 2>&1" | Out-String | Write-Host

# ---------- 4. Optional staff PIN ----------
if ($env:STAFF_PIN) {
    Write-Host "Setting STAFF_PIN..." -ForegroundColor Cyan
    $env:STAFF_PIN | cmd /c "npx wrangler secret put STAFF_PIN 2>&1" | Out-Null
}

# ---------- 5. Deploy ----------
Write-Host "Deploying..." -ForegroundColor Cyan
$deploy = (cmd /c "npx wrangler deploy 2>&1" | Out-String)
Write-Host $deploy

$url = [regex]::Match($deploy, 'https://[a-z0-9][a-z0-9.-]*\.workers\.dev').Value

Write-Host ""
if ($url) {
    Write-Host "Your permanent link:" -ForegroundColor Green
    Write-Host "  $url" -ForegroundColor Green
    Write-Host ""
    Write-Host "Check it loaded the codes:  $url/healthz"
} else {
    Write-Host "Deploy finished. Copy the workers.dev address from the output above." -ForegroundColor Yellow
}
