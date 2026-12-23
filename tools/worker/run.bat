@echo off
setlocal
cd /d "%~dp0"
if exist server.txt goto have
set /p URL=Address of the Wardrobe server, for example http://192.168.1.50:8080 :
>server.txt echo %URL%
:have
set /p URL=<server.txt
set "PYTHONPATH="
set "PYTHONHOME="
set "V=.venv-gpu\Scripts\python.exe"
set "MODE="
if exist cpu-mode.txt (
    set "V=.venv-cpu\Scripts\python.exe"
    set "MODE=--device cpu --tryon off --reconstruct off"
)
if not exist "%V%" (echo Run setup.bat first. & pause & exit /b 1)
"%V%" worker.py --server "%URL%" %MODE% %*
pause
