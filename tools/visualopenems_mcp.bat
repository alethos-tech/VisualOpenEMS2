@echo off
setlocal
set "REPO=%~dp0.."
for %%I in ("%REPO%") do set "REPO=%%~fI"
set "PYTHON=%REPO%\.venv-mcp\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo visualopenems-mcp: Python not found at "%PYTHON%" 1>&2
  echo Create the environment first: 1>&2
  echo   python -m venv .venv-mcp 1>&2
  echo   .venv-mcp\Scripts\python -m pip install -r requirements-mcp.txt 1>&2
  exit /b 2
)

set "PYTHONPATH=%REPO%"
"%PYTHON%" -m app.mcp %*
