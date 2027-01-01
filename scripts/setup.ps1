<#
.SYNOPSIS
  AI Live2D Liver — Windows one-click dependency setup (Python 3.12 + Frontend)
#>
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

Write-Host "=== AI Live2D Liver: Setup ===" -ForegroundColor Cyan
Write-Host "Workspace: $RootDir"

# 1. Check Python
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    throw "Python 3.12+ not found in PATH. Please install Python 3.12+ first."
}
$pyVer = & python --version
Write-Host "[1/4] Python detected: $pyVer" -ForegroundColor Green

# 2. Check Node.js
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) {
    throw "Node.js 20+ not found in PATH. Please install Node.js 20+ first."
}
$nodeVer = & node --version
Write-Host "[2/4] Node.js detected: $nodeVer" -ForegroundColor Green

# 3. Backend virtual environment & pip dependencies
Write-Host "[3/4] Setting up Python backend (.venv)..." -ForegroundColor Yellow
if (-not (Test-Path $VenvPython)) {
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtual environment." }
}
& $VenvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }
& $VenvPython -m pip install -r (Join-Path $BackendDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Failed to install backend Python dependencies." }

# 4. Frontend dependencies
Write-Host "[4/4] Installing frontend dependencies..." -ForegroundColor Yellow
$pnpmCmd = Get-Command pnpm -ErrorAction SilentlyContinue
if ($pnpmCmd) {
    & pnpm --dir $FrontendDir install
    if ($LASTEXITCODE -ne 0) {
        Write-Host "pnpm exited with code $LASTEXITCODE; retrying with npm..." -ForegroundColor DarkYellow
        & npm --prefix $FrontendDir install
        if ($LASTEXITCODE -ne 0) { throw "Failed to install frontend dependencies." }
    }
} else {
    & npm --prefix $FrontendDir install
    if ($LASTEXITCODE -ne 0) { throw "Failed to install frontend dependencies." }
}

$UserConfig = Join-Path $RootDir "config\config.yaml"
if (-not (Test-Path $UserConfig)) {
    Write-Host ""
    Write-Host "[Note] config\config.yaml not found. Runtime will automatically fall back to config\config.example.yaml." -ForegroundColor DarkCyan
    Write-Host "       Copy config\config.example.yaml to config\config.yaml when ready to customize settings." -ForegroundColor DarkCyan
}

Write-Host ""
Write-Host "Setup complete! Run .\scripts\dev.ps1 or double-click scripts\start.bat to launch." -ForegroundColor Green
