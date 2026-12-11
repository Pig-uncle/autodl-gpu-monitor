@echo off
chcp 65001 >nul
title AutoDL + Colab Environment Setup
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" scripts\setup_env.py %*
  goto done
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 scripts\setup_env.py %*
  goto done
)
where python >nul 2>&1
if not errorlevel 1 (
  python scripts\setup_env.py %*
  goto done
)
echo [ERROR] Python 3 not found. Please install Python 3.10+ from https://www.python.org/downloads/ and check Add Python to PATH.
:done
echo.
pause
endlocal
