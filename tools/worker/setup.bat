@echo off
REM One-time setup for the Wardrobe worker. Needs Python 3.10-3.12.
cd /d "%~dp0"
set PY=py -3.12
%PY% --version >nul 2>&1 || set PY=py -3.11
%PY% --version >nul 2>&1 || set PY=py -3.10
%PY% --version >nul 2>&1 || (echo Python 3.10-3.12 not found. Install 3.12 from python.org & pause & exit /b 1)
if not exist .venv %PY% -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || goto :err
REM GPU build first; falls back to CPU (slower, still fine for a few seconds per photo)
pip install pillow "rembg[gpu]" || pip install pillow "rembg[cpu]" || goto :err
echo.
echo Setup done. Start the worker with run.bat
pause
exit /b 0
:err
echo.
echo Setup failed. Copy the text above and send it to Claude.
pause
exit /b 1
