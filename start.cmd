@echo off
rem First use: creates the Python environment and downloads the model and samples.
rem Every use: starts TerminalFlow on http://127.0.0.1:8002 and opens the browser.
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo [1/3] Creating the Python 3.12 environment...
    py -3.12 -m venv .venv || goto :failed
)

fc /b requirements.txt .venv\installed.txt >nul 2>&1
if errorlevel 1 (
    echo [2/3] Installing dependencies, about 420 MB on disk...
    "%PY%" -m pip install --disable-pip-version-check --no-cache-dir -r requirements.txt || goto :failed
    copy /y requirements.txt .venv\installed.txt >nul
)

if not exist "models\yolov10n.onnx" (
    echo [3/3] Downloading the detection model and sample videos, 36 MB...
    "%PY%" scripts\fetch_assets.py || goto :failed
)

if not defined TERMINALFLOW_OPEN set "TERMINALFLOW_OPEN=1"
"%PY%" -m app.main || goto :failed
exit /b 0

:failed
echo.
echo TerminalFlow could not start. The message above explains why.
echo Setup needs Python 3.12 and an internet connection. If port 8002 is in use,
echo close the other program or run: set TERMINALFLOW_PORT=8010 ^& start.cmd
pause
exit /b 1
