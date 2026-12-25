@echo off
setlocal
set "PYTHON=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYTHON%" set "PYTHON=pythonw.exe"
start "" "%PYTHON%" -B -X utf8 "%~dp0scripts\audit.py" --live --open
