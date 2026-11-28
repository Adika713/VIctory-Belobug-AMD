@echo off
setlocal
cd /d "%~dp0"
where cargo >nul 2>nul || (echo Rust MSVC toolchain required. & goto fail)
where git >nul 2>nul || (echo Git required. & goto fail)
if not exist "apps\victory\build.rs" (echo Native Runtime V1 build.rs missing. Apply V1 first. & goto fail)
powershell -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if (Get-Process -Name 'victory','UMBRA_NEXT' -ErrorAction SilentlyContinue) { exit 1 }" || (echo Close victory.exe and UMBRA_NEXT.exe first. & goto fail)
git apply --reverse --check UMBRA-Victory-Icon.patch >nul 2>nul
if not errorlevel 1 goto patched
git apply --check UMBRA-Victory-Icon.patch || goto fail
git apply UMBRA-Victory-Icon.patch || goto fail
:patched
set "UMBRA_AGILITY_620=1"
cargo build --locked --profile diag -p victory --features diagnostics || goto fail
call "%~dp0BUILD_UMBRA_NEXT.cmd" || goto fail
exit /b 0
:fail
echo Build stopped. Review the message above. No game files modified.
pause
exit /b 1
