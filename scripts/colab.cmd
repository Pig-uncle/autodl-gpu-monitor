@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
if exist "%~dp0colab-cli.exe" (
  "%~dp0colab-cli.exe" %*
  exit /b %errorlevel%
)
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0colab_cli_entry.py" %*
  exit /b %errorlevel%
)
echo [ERROR] colab-cli.exe or .venv not found.
exit /b 1
