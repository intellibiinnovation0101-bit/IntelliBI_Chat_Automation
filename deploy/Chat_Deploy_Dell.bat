@echo off
REM ==========================================================================
REM  Chat_Deploy_Dell.bat - Dell. Releases the chat service (tests, Y/N, push dev -> main -> prod),
REM  like Identity_Deploy_Dell. Double-click it.
REM ==========================================================================
title IntelliBI Chat - Dell release
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0chat_deploy_dell.ps1" %*
echo.
pause
