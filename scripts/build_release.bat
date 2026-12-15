@echo off
chcp 65001 >nul
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_release.ps1" %*
if errorlevel 1 (
  echo.
  echo [FAILED] Build failed. Check the error output above.
  pause
  exit /b 1
)
echo.
echo [DONE] Release artifacts generated in release\
pause
