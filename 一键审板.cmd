@echo off
setlocal
set "PYTHON=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYTHON%" set "PYTHON=pythonw.exe"
if "%~1"=="" (
  start "" "%PYTHON%" -B -X utf8 "%~dp0scripts\audit.py" --open
) else (
  start "" "%PYTHON%" -B -X utf8 "%~dp0scripts\audit.py" --open "%~f1"
)
