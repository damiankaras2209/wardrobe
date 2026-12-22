@echo off
REM One-time setup for the Wardrobe worker. Needs Python 3.10-3.12.
setlocal
cd /d "%~dp0"
set PY=py -3.12
%PY% --version >nul 2>&1 || set PY=py -3.11
%PY% --version >nul 2>&1 || set PY=py -3.10
%PY% --version >nul 2>&1 || (echo Python 3.10-3.12 not found. Install 3.12 from python.org & pause & exit /b 1)
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv || goto :err
set "V=.venv\Scripts\python.exe"
"%V%" -m pip install --upgrade pip || goto :err
"%V%" -m pip install pillow numpy scipy scikit-image rembg "tokenizers>=0.20,<1" || goto :err
for %%P in (onnxruntime onnxruntime-gpu) do (
    "%V%" -c "from importlib.metadata import version; version('%%P')" >nul 2>&1 && "%V%" -m pip uninstall -y %%P
)
if /I "%~1"=="cpu" goto :cpu
nvidia-smi -L >nul 2>&1 || goto :cpu
echo Installing CUDA 12 and cuDNN 9 in the worker virtual environment...
"%V%" -m pip install "onnxruntime-gpu[cuda,cudnn]==1.26.0" "nvidia-cublas-cu12>=12.4,<13" && goto :check
echo GPU installation failed. Installing CPU support.
"%V%" -c "from importlib.metadata import version; version('onnxruntime-gpu')" >nul 2>&1 && "%V%" -m pip uninstall -y onnxruntime-gpu
:cpu
"%V%" -m pip install onnxruntime || goto :err
:check
"%V%" -c "import sys, onnxruntime, rembg, scipy, skimage; from tokenizers import Tokenizer; assert hasattr(Tokenizer, 'enable_padding'); print(sys.executable)" || goto :err
echo Setup done. Start the worker with run.bat
pause
exit /b 0
:err
echo Setup failed. Check the errors above.
pause
exit /b 1
