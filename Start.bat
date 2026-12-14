@echo off
setlocal EnableExtensions
if /i "%~1"=="--stop" goto web_mode
if /i "%~1"=="--web" (
    shift
    goto web_mode
)
if exist "%~dp0desktop\CET-Practice-App.exe" (
    start "" "%~dp0desktop\CET-Practice-App.exe" %*
    exit /b 0
)
if exist "%~dp0desktop\node_modules\electron\dist\electron.exe" (
    start "" "%~dp0desktop\node_modules\electron\dist\electron.exe" "%~dp0desktop" %*
    exit /b 0
)
:web_mode
if exist "%~dp0scripts\start.bat" (
    "%~dp0scripts\start.bat" %*
    exit /b %ERRORLEVEL%
)
if not exist "%~dp0CET-Practice.exe" (
    echo Missing CET-Practice.exe. Extract the complete release archive.
    pause
    exit /b 1
)
"%~dp0CET-Practice.exe" %*
