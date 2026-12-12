@echo off
set TARGET=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Money Flow bot.vbs
if exist "%TARGET%" (del "%TARGET%" & echo The bot will no longer start with Windows.) else (echo Auto-start was not set up.)
echo The bot keeps running until you double-click stop_bot.bat or restart the PC.
pause
