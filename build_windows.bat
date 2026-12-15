@echo off
chcp 65001 >nul
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build_release.ps1" %*
if errorlevel 1 (
  echo Build failed. Please inspect the output above.
  pause
  exit /b 1
)
echo Built release artifacts in release\.
