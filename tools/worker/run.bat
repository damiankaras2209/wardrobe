@echo off
setlocal
cd /d "%~dp0"
if exist server.txt goto have
set /p URL=Address of the Wardrobe server, for example http://192.168.1.50:8080 :
>server.txt echo %URL%
:have
set /p URL=<server.txt
if not exist ".venv\Scripts\python.exe" (echo Run setup.bat first. & pause & exit /b 1)
".venv\Scripts\python.exe" worker.py --server "%URL%" %*
pause
