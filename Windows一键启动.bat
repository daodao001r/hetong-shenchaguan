@echo off
setlocal
cd /d "%~dp0"

if not exist "%~dp0launch_legalshield_desktop.bat" (
    echo [ERROR] 缺少启动文件：launch_legalshield_desktop.bat
    pause
    exit /b 1
)

call "%~dp0launch_legalshield_desktop.bat"
