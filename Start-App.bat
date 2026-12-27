@echo off
setlocal EnableExtensions
if not defined CET_USE_ELECTRON if exist "%~dp0desktop\CET-Practice-App.exe" (
    start "" "%~dp0desktop\CET-Practice-App.exe" %*
    exit /b 0
)
cd /d "%~dp0"
if not exist "backend\venv\Scripts\python.exe" (
    echo [ERROR] Python environment missing. Run scripts\install.bat first.
    pause & exit /b 1
)
if not exist "frontend\dist\index.html" (
    echo Building frontend...
    call npm.cmd --prefix frontend run build
    if errorlevel 1 (
        echo [ERROR] Frontend build failed.
        pause & exit /b 1
    )
)
if not defined CET_USE_ELECTRON (
    call scripts\build-rust.bat
    if errorlevel 1 (
        echo Rust build failed. Install the MSVC Rust toolchain or use Start-Web.bat.
        pause
        exit /b 1
    )
    start "" "%~dp0desktop\CET-Practice-App.exe" %*
    exit /b 0
)
if not exist "desktop\node_modules\electron\dist\electron.exe" (
    echo Installing Electron desktop runtime...
    set "ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/"
    call npm.cmd --prefix desktop install --registry=https://registry.npmmirror.com --no-audit --no-fund
    if errorlevel 1 (
        echo [ERROR] Electron install failed.
        pause & exit /b 1
    )
)
start "" "%~dp0desktop\node_modules\electron\dist\electron.exe" "%~dp0desktop" %*
exit /b 0
