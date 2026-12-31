@echo off
REM ==========================================================================
REM  Chat_Deploy_OfficePC.bat - Office PC. Installs the newest Chat release published from the Dell,
REM  like Identity_Deploy_OfficePC. Double-click it and click Yes.
REM    --check     shows what would change and changes nothing
REM  Your key, certificate, settings, messages and logs are never touched (they are not in git);
REM  they are copied to C:\IntelliBI_Backups\Chat first. If the service does not answer after the update,
REM  the previous code is put back automatically.
REM ==========================================================================
setlocal
title IntelliBI Chat - Office PC deployment
net session >nul 2>&1
if %errorlevel% equ 0 goto :admin
echo.
echo  This step needs administrator permission. A Windows prompt will appear - click Yes.
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%* ' -Verb RunAs"
exit /b
:admin
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\chat_app\packaging\update_chat.ps1" %*
echo.
pause
