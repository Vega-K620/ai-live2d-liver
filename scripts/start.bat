@echo off
setlocal
powershell -NoLogo -ExecutionPolicy Bypass -File "%~dp0dev.ps1" %*
endlocal
