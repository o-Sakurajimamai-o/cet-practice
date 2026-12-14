@echo off
title CET Practice
setlocal EnableExtensions
cd /d "%~dp0.."

if not exist "backend\venv\Scripts\python.exe" (
    echo [ERROR] Python environment missing. Run scripts\install.bat first.
    pause & exit /b 1
)
if /i "%~1"=="--stop" goto launch
if not exist "frontend\dist\index.html" (
    echo Building the frontend...
    call npm.cmd --prefix frontend run build
    if errorlevel 1 (
        echo [ERROR] Frontend build failed. Check the output above or run scripts\install.bat.
        pause & exit /b 1
    )
)

echo Starting CET Practice...
:launch
backend\venv\Scripts\python.exe packaging\launcher.py %*
if errorlevel 1 (
    echo [ERROR] See the message above.
    pause & exit /b 1
)
