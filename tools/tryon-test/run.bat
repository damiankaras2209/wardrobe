@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python tryon_test.py %*
pause
