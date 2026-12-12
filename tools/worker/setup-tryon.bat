@echo off
REM Optional: adds try-on renders ("Render on me") to the worker. About 10 GB, one time. Run setup.bat first.
cd /d "%~dp0"
where git >nul 2>&1 || (echo Git is missing. Install it from https://git-scm.com & pause & exit /b 1)
if not exist .venv (echo Run setup.bat first. & pause & exit /b 1)
call .venv\Scripts\activate.bat
REM the CPU onnxruntime would clash with the GPU one the try-on package needs
pip uninstall -y onnxruntime
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128 || goto :err
if not exist fashn-vton-1.5 git clone --depth 1 https://github.com/fashn-AI/fashn-vton-1.5 || goto :err
pip install -e fashn-vton-1.5 || goto :err
python fashn-vton-1.5\scripts\download_weights.py --weights-dir weights || goto :err
REM make sure the CUDA 12 build of onnxruntime is the one installed (1.27+ needs CUDA 13)
pip install --force-reinstall --no-deps "onnxruntime-gpu<1.27" || goto :err
echo.
echo Done. Start the worker with run.bat
pause
exit /b 0
:err
echo.
echo Setup failed. Copy the text above and send it to Claude.
pause
exit /b 1
