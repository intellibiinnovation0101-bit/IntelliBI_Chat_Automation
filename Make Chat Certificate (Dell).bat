@echo off
setlocal
title IntelliBI Chat - make the certificate (Dell)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_chat_cert.ps1"
echo.
pause
