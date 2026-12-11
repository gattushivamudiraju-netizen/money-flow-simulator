@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
  echo Run setup.bat first.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
echo === 1. Sending a test Telegram message (TELEGRAM_BOT_TOKEN from .env) === > test_telegram.log
python alerts.py --test >> test_telegram.log 2>&1
echo. >> test_telegram.log
echo === 2. Checking today's signals without sending (dry run) === >> test_telegram.log
python alerts.py --dry-run --force >> test_telegram.log 2>&1
type test_telegram.log
echo.
echo (This output is also saved in test_telegram.log)
pause
