@echo off
setlocal
cd /d "%~dp0umbra_launcher\webui"
where cargo >nul 2>nul || (echo Rust MSVC toolchain required. & goto fail)
cargo build --release --target-dir "%~dp0umbra_launcher\webui\target" || goto fail
if exist "%~dp0UMBRA_NEXT.exe" (
  copy /y "%~dp0UMBRA_NEXT.exe" "%~dp0UMBRA_NEXT.exe.bak" >nul || goto fail
)
copy /y "target\release\umbra-next.exe" "%~dp0UMBRA_NEXT.exe" || goto fail
start "" "%~dp0UMBRA_NEXT.exe"
exit /b 0
:fail
pause
exit /b 1
