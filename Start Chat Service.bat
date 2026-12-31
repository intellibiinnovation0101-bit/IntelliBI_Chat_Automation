@echo off
title IntelliBI Chat service (this computer only, for trying it out)
cd /d "%~dp0chat_app"
if not exist config.yaml copy config.example.yaml config.yaml >nul
echo Starting IntelliBI Chat. Close this window to stop it.
python run.py
pause
