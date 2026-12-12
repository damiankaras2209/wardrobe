@echo off
REM One-time setup. Needs Python 3.10-3.12, git, and about 10 GB of free disk space.
cd /d "%~dp0"
where git >nul 2>&1 || (echo Git is missing. Install it from https://git-scm.com & pause & exit /b 1)
set PY=py -3.12
%PY% --version >nul 2>&1 || set PY=py -3.11
%PY% --version >nul 2>&1 || set PY=py -3.10
%PY% --version >nul 2>&1 || (echo Python 3.10-3.12 not found. Install 3.12 from python.org & pause & exit /b 1)

if not exist fashn-vton-1.5 git clone --depth 1 https://github.com/fashn-AI/fashn-vton-1.5 || goto :err
if not exist .venv %PY% -m venv .venv || goto :err
call .venv\Scripts\activate.bat

python -m pip install --upgrade pip || goto :err
REM PyTorch with CUDA (RTX 30xx is supported by the cu128 build)
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128 || goto :err
pip install -e fashn-vton-1.5 || goto :err
python fashn-vton-1.5\scripts\download_weights.py --weights-dir weights || goto :err

mkdir person 2>nul
mkdir garments\tops 2>nul
mkdir garments\bottoms 2>nul
mkdir garments\one-pieces 2>nul
echo.
echo Setup done. Now put photos in the folders (see README.md) and run run.bat
pause
exit /b 0
:err
echo.
echo Setup failed. Copy the text above and send it to Claude.
pause
exit /b 1
