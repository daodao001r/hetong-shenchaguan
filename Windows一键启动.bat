@echo off
setlocal
cd /d "%~dp0"

if not exist "%~dp0main.py" (
    echo [ERROR] Missing main.py
    echo [INFO] Download and extract the full project folder before running this launcher.
    pause
    exit /b 1
)

if not exist "%~dp0requirements.txt" (
    echo [ERROR] Missing requirements.txt
    echo [INFO] This folder is incomplete. Re-download the full project package.
    pause
    exit /b 1
)

if not exist "%~dp0launch_legalshield_desktop.ps1" (
    echo [ERROR] Missing launch_legalshield_desktop.ps1
    echo [INFO] This folder is incomplete. Re-download the full project package.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launch_legalshield_desktop.ps1"
pause
