@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Switch to Xiaomi HyperOS (Xiaomi Pad 6S Pro)

set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%Switch-ToHyperOS.ps1"
if not exist "%PS_SCRIPT%" set "PS_SCRIPT=C:\WinSheng\tools\Switch-ToHyperOS.ps1"
if not exist "%PS_SCRIPT%" set "PS_SCRIPT=%SCRIPT_DIR%..\scripts\Switch-ToHyperOS.ps1"

if not exist "%PS_SCRIPT%" (
    echo [ERROR] Switch-ToHyperOS.ps1 not found!
    pause
    exit /b 1
)

REM Auto-elevate via UAC if Administrator privileges are not active
"%SystemRoot%\System32\fltmc.exe" >nul 2>&1
if errorlevel 1 (
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoLogo','-NoProfile','-ExecutionPolicy','Bypass','-File','%PS_SCRIPT%') -Verb RunAs"
    exit /b %ERRORLEVEL%
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
if errorlevel 1 (
    echo.
    echo [ERROR] Failed to trigger HyperOS boot switch. See output above.
    pause
    exit /b 1
)
exit /b 0
