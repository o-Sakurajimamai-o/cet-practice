@echo off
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
