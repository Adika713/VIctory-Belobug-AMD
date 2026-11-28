@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul || (echo Python launcher required. & goto fail)
where cargo >nul 2>nul || (echo Rust MSVC toolchain required. & goto fail)
py -3 umbra_launcher\vulkan_backend.py || goto fail
call "%~dp0BUILD_UMBRA_NEXT.cmd" || goto fail
exit /b 0
:fail
echo Vulkan setup stopped. The original DirectX runtime was not overwritten.
pause
exit /b 1
