@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY=py -3.12"
%PY% --version >nul 2>&1 || set "PY=py -3.11"
%PY% --version >nul 2>&1 || set "PY=py -3.10"
%PY% --version >nul 2>&1 || (echo Install 64-bit Python 3.12 with the Windows Python launcher. & goto :err)
set "BASE=pillow numpy scipy scikit-image rembg tokenizers"
set "TORCH=torch==2.9.1 torchvision==0.24.1 --index-url https://download.pytorch.org/whl/cu128"
if /i "%~1"=="cpu" goto :cpu
if /i "%~1"=="all" goto :gpu
if not "%~1"=="" (echo Usage: setup.bat [all or cpu] & goto :err)
nvidia-smi -L >nul 2>&1 || goto :cpu

:gpu
echo Installing analysis, try-on and flat lays. Existing weights and server.txt are kept.
echo This may download tens of GB on a new installation.
set "V=.venv-gpu\Scripts\python.exe"
if not exist "%V%" %PY% -m venv .venv-gpu
if not exist "%V%" goto :err
"%V%" -m pip install --upgrade pip || goto :err
"%V%" -m pip install %TORCH% || goto :err
REM Only PyTorch supplies CUDA and cuDNN. Never install ONNX CUDA extras here.
"%V%" -m pip install %BASE% "onnxruntime-gpu==1.26.0" || goto :err
if exist fashn-vton-1.5\pyproject.toml goto :fashn
where git >nul 2>&1 || (echo Install Git for Windows to download FASHN. & goto :err)
git clone --depth 1 https://github.com/fashn-AI/fashn-vton-1.5 || goto :err
:fashn
"%V%" -m pip install -e fashn-vton-1.5 "onnxruntime-gpu==1.26.0" || goto :err
REM Some dependencies also install the CPU package, which shares the same Python files.
"%V%" -m pip show onnxruntime >nul 2>&1
if errorlevel 1 goto :check
"%V%" -m pip uninstall -y onnxruntime || goto :err
"%V%" -m pip install --force-reinstall --no-deps "onnxruntime-gpu==1.26.0" || goto :err
:check
"%V%" worker.py --check-gpu || goto :err
"%V%" -c "import torch, torchvision, tokenizers; from fashn_vton import TryOnPipeline" || goto :err
"%V%" fashn-vton-1.5\scripts\download_weights.py --weights-dir weights || goto :err
if exist cpu-mode.txt del cpu-mode.txt
echo Analysis and try-on installed.
"%V%" -c "import torch, sys; sys.exit(0 if torch.cuda.is_bf16_supported() else 1)"
if errorlevel 1 (echo Skipping AI flat lays because the GPU does not support bfloat16. & goto :done)
set "V=.venv-reconstruct\Scripts\python.exe"
if not exist "%V%" %PY% -m venv .venv-reconstruct
if not exist "%V%" goto :err
"%V%" -m pip install --upgrade pip || goto :err
"%V%" -m pip install %TORCH% || goto :err
"%V%" -m pip install pillow "diffusers>=0.37,<1" "transformers>=4.57.1,<6" "accelerate>=1.2,<2" safetensors sentencepiece protobuf || goto :err
echo Loading FLUX.2 and downloading Qwen3-VL 2B for garment checks.
"%V%" reconstruct.py install || goto :err
echo ready>.venv-reconstruct\vision-ready
echo ready>.venv-reconstruct\ready
echo AI flat lays installed.
goto :done

:cpu
echo Installing CPU analysis and cutouts only.
set "V=.venv-cpu\Scripts\python.exe"
if not exist "%V%" %PY% -m venv .venv-cpu
if not exist "%V%" goto :err
"%V%" -m pip install --upgrade pip || goto :err
"%V%" -m pip install %BASE% onnxruntime || goto :err
"%V%" -c "import onnxruntime, rembg, scipy, skimage, tokenizers" || goto :err
echo cpu>cpu-mode.txt
:done
echo Setup complete. Start run.bat
pause
exit /b 0
:err
echo Setup failed. Check the errors above. For CPU-only analysis use setup.bat cpu
pause
exit /b 1
