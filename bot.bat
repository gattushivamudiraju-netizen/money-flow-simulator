@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
  echo Run setup.bat first.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
echo Starting the Telegram bot on this PC. Keep this window open. Close it to stop.
python bot.py --poll
pause
