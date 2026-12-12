@echo off
cd /d "%~dp0"
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set TARGET=%STARTUP%\Money Flow bot.vbs
> "%TARGET%" echo ' Starts the Money Flow Telegram bot hidden when Windows starts.
>> "%TARGET%" echo CreateObject("WScript.Shell").Run "wscript.exe ""%~dp0bot_hidden.vbs""", 0, False
if exist "%TARGET%" (
  echo Done: the bot will now start by itself, hidden, every time you turn on the PC.
  echo Starting it now as well...
  wscript.exe "%~dp0bot_hidden.vbs"
) else (
  echo Could not add the bot to Windows startup.
)
echo To undo this, double-click remove_autostart.bat
pause
