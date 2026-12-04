@echo off
cd /d "%~dp0"

set "ERASR_PYTHONW=C:\Users\shram\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%ERASR_PYTHONW%" set "ERASR_PYTHONW=pythonw.exe"

start "" "%ERASR_PYTHONW%" "%~dp0launcher.py"
exit /b 0
