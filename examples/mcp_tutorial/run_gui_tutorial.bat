@echo off
setlocal
set "HERE=%~dp0"
for %%I in ("%HERE%..\..") do set "REPO=%%~fI"
set "PYTHON=%REPO%\.venv-mcp\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo visualopenems-mcp tutorial: Python not found at "%PYTHON%"
  echo Create the isolated MCP environment first:
  echo   python -m venv .venv-mcp
  echo   .venv-mcp\Scripts\python -m pip install -r requirements-mcp.txt
  echo.
  pause
  exit /b 2
)

set "ARGS=%*"
if "%~1"=="" set "ARGS=--reset"

set "PYTHONPATH=%REPO%"
cd /d "%REPO%"
"%PYTHON%" "examples\mcp_tutorial\run_gui_tutorial.py" %ARGS%
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo GUI tutorial exited with code %EXITCODE%.
  pause
) else if "%~1"=="" (
  echo.
  echo GUI tutorial finished. The GUI stays open for inspection.
  pause
)
exit /b %EXITCODE%
