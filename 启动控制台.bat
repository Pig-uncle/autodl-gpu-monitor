@echo off
chcp 65001 >nul
title AutoDL + Colab GPU Monitor
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
if exist "%~dp0AutoDL-Monitor.exe" (
  "%~dp0AutoDL-Monitor.exe" %*
  if errorlevel 1 pause
  goto end
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" share_main.py %*
  if errorlevel 1 pause
  goto end
)
echo [ERROR] AutoDL-Monitor.exe or .venv\Scripts\python.exe not found.
echo Please run the one-click setup script first, or follow README.md.
pause
:end
endlocal
