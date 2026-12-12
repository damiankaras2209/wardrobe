@echo off
cd /d "%~dp0"
if exist server.txt goto have
set /p URL=Address of the Wardrobe server, for example http://192.168.1.50:8080 :
>server.txt echo %URL%
:have
set /p URL=<server.txt
call .venv\Scripts\activate.bat
python worker.py --server %URL% %*
pause
