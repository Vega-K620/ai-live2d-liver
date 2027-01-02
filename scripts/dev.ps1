<#
.SYNOPSIS
  AI Live2D Liver — One-click Windows dev launcher (Backend FastAPI + Frontend Vite)
#>
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$VenvUvicorn = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"
$NodeModules = Join-Path $FrontendDir "node_modules"

if (-not (Test-Path $VenvUvicorn)) {
    Write-Host "Backend virtualenv not found. Please run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $NodeModules)) {
    Write-Host "Frontend node_modules not found. Please run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}

# Detect local LAN IPv4 address for mobile /control access
$LanIp = $null
try {
    $ipObj = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object {
            $_.IPAddress -notlike "127.*" -and
            $_.IPAddress -notlike "169.254.*" -and
            $_.PrefixOrigin -ne "WellKnown"
        } |
        Select-Object -First 1
    if ($ipObj) { $LanIp = $ipObj.IPAddress }
} catch {
    $LanIp = $null
}

Write-Host "==============================================================" -ForegroundColor Cyan
Write-Host "  AI Live2D Liver v1.0.0 — Full Autonomous Live2D Streamer" -ForegroundColor Cyan
Write-Host "==============================================================" -ForegroundColor Cyan
Write-Host "  OBS Stage (Normal):      http://localhost:$FrontendPort/stage" -ForegroundColor Green
Write-Host "  OBS Stage (Transparent): http://localhost:$FrontendPort/stage?transparent=1" -ForegroundColor Green
Write-Host "  OBS Stage (Debug HUD):   http://localhost:$FrontendPort/stage?debug=1" -ForegroundColor DarkGreen
Write-Host "  Control Panel (Local):   http://localhost:$FrontendPort/control" -ForegroundColor Yellow
if ($LanIp) {
    Write-Host "  Control Panel (Phone):   http://${LanIp}:$FrontendPort/control" -ForegroundColor Magenta
}
Write-Host "  Backend API Health:      http://localhost:$BackendPort/api/health" -ForegroundColor DarkCyan
Write-Host "  System Diagnostics:      http://localhost:$BackendPort/api/system/diagnostics" -ForegroundColor DarkCyan
Write-Host "  OBS Streaming Guide:     docs/OBS_GUIDE.md" -ForegroundColor DarkYellow
Write-Host "--------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "  Tip: Run pre-flight check via GET /api/system/diagnostics or /control" -ForegroundColor Gray
Write-Host "  Press Ctrl+C to stop both backend and frontend." -ForegroundColor Gray
Write-Host ""

$backendProc = Start-Process `
    -FilePath $VenvUvicorn `
    -ArgumentList @("app.main:app", "--host", "0.0.0.0", "--port", "$BackendPort", "--reload") `
    -WorkingDirectory $BackendDir `
    -PassThru `
    -NoNewWindow

$pnpmCmd = Get-Command pnpm -ErrorAction SilentlyContinue
if ($pnpmCmd) {
    $frontendExe = $pnpmCmd.Source
    $frontendArgs = @("--dir", $FrontendDir, "exec", "vite", "--host", "0.0.0.0", "--port", "$FrontendPort")
} else {
    $frontendExe = (Get-Command npm).Source
    $frontendArgs = @("--prefix", $FrontendDir, "run", "dev", "--", "--host", "0.0.0.0", "--port", "$FrontendPort")
}

$frontendProc = Start-Process `
    -FilePath $frontendExe `
    -ArgumentList $frontendArgs `
    -WorkingDirectory $RootDir `
    -PassThru `
    -NoNewWindow

try {
    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Milliseconds 400
    }
} finally {
    Write-Host "`nStopping AI Live2D Liver services..." -ForegroundColor Yellow
    if ($frontendProc -and -not $frontendProc.HasExited) {
        Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
