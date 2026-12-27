@echo off
setlocal
cd /d "%~dp0.."
set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
cargo build --release --locked --manifest-path desktop-rust\Cargo.toml --target-dir build\rust-desktop
if errorlevel 1 exit /b 1
copy /y "build\rust-desktop\release\cet-window.exe" "desktop\CET-Practice-App.exe" >nul
exit /b %errorlevel%
