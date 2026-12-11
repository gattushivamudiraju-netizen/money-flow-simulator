@echo off
cd /d "%~dp0"
echo Creating virtual environment...
python -m venv .venv
if errorlevel 1 (
  echo Python was not found. Install Python 3.10+ from python.org and tick "Add to PATH".
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist .env copy .env.example .env
echo.
echo Setup complete. Double-click run.bat to start the app.
pause
