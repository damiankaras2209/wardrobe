@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run setup.bat first. & pause & exit /b 1)
set "V=.venv-reconstruct\Scripts\python.exe"
if not exist "%V%" ".venv\Scripts\python.exe" -m venv .venv-reconstruct || goto :err
"%V%" -m pip install --upgrade pip || goto :err
"%V%" -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128 || goto :err
"%V%" -m pip install pillow "diffusers>=0.37,<1" "transformers>=4.57,<6" "accelerate>=1.2,<2" safetensors sentencepiece protobuf || goto :err
echo Downloading FLUX.2 Klein 4B and checking CUDA. This is a large one-time download.
"%V%" reconstruct.py install || goto :err
echo ready>.venv-reconstruct\ready
echo Ready. Start run.bat to reconstruct garments automatically.
pause
exit /b 0
:err
echo Reconstruction setup failed. The standard worker still works with run.bat --reconstruct off
pause
exit /b 1
