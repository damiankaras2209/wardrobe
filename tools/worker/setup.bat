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
REM onnxruntime-gpu 1.27+ is built for CUDA 13, but PyTorch (used for try-on) brings CUDA 12. Stay below 1.27.
REM If the GPU build cannot be installed it falls back to the CPU one (slower, still fine for a few seconds per photo).
pip install pillow numpy scipy rembg || goto :err
pip uninstall -y onnxruntime onnxruntime-gpu
pip install "onnxruntime-gpu<1.27" || pip install onnxruntime || goto :err
echo.
echo Setup done. Start the worker with run.bat
pause
exit /b 0
:err
echo.
echo Setup failed. Check the errors above and rerun setup.
pause
exit /b 1
