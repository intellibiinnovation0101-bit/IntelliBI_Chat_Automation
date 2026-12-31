@echo off
title IntelliBI Chat demo (fictional people, this computer only)
cd /d "%~dp0"
python -m pip install -q -r chat_app\requirements.txt
if errorlevel 1 (
  echo Could not install the packages. Send this window to Claude.
  pause
  exit /b 1
)
python tools\demo.py
pause
