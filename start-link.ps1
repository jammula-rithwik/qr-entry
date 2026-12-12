# Starts the scanner and its public HTTPS link, then prints the link.
# Keep this window open while the door is running.
#
#   powershell -ExecutionPolicy Bypass -File .\start-link.ps1
#
# Close it to take the link down.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cloudflared = Join-Path $root "tools\cloudflared.exe"

if (-not (Test-Path $cloudflared)) {
    Write-Host "cloudflared is missing. Downloading..." -ForegroundColor Yellow
    New-Item -ItemType Directory -Force -Path (Join-Path $root "tools") | Out-Null
    Invoke-WebRequest `
        -Uri "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" `
        -OutFile $cloudflared -UseBasicParsing
}

# Reuse an already running server on 5000, otherwise start one.
$up = $false
try {
    $probe = Invoke-WebRequest -Uri "http://localhost:5000/healthz" -UseBasicParsing -TimeoutSec 3
    $up = $true
    Write-Host "Scanner already running." -ForegroundColor Green
    Write-Host ("  " + $probe.Content)
} catch {
    Write-Host "Starting scanner..." -ForegroundColor Cyan
    Start-Process -FilePath "python" -ArgumentList "app.py" -WorkingDirectory $root
    Start-Sleep -Seconds 3
}

Write-Host ""
Write-Host "Opening the public link. Copy the https://....trycloudflare.com address below." -ForegroundColor Cyan
Write-Host "Keep this window open; closing it kills the link." -ForegroundColor Yellow
Write-Host ""

& $cloudflared tunnel --url http://localhost:5000 --no-autoupdate
