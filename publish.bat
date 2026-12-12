@echo off
cd /d "%~dp0"
echo ================================================
echo  Publish Money Flow Simulator to GitHub
echo ================================================
echo First create an EMPTY public repository named
echo money-flow-simulator on github.com (no README).
echo.
set GHUSER=
for /f "tokens=3 delims=/" %%u in ('git remote get-url origin 2^>nul') do set GHUSER=%%u
if "%GHUSER%"=="" set /p GHUSER=Your GitHub username: 
echo Using GitHub username: %GHUSER%
if "%GHUSER%"=="" (
  echo No username entered.
  pause
  exit /b 1
)

if not exist .git (
  git init
  git branch -M main
)

for /f "delims=" %%e in ('git config user.email') do set GITEMAIL=%%e
if "%GITEMAIL%"=="" (
  git config user.name "%GHUSER%"
  git config user.email "%GHUSER%@users.noreply.github.com"
)

git add .
git commit -m "Update Money Flow Simulator"
git branch -M main
git remote remove origin 2>nul
git remote add origin https://github.com/%GHUSER%/money-flow-simulator.git
rem bring in any changes made on github.com first (e.g. edits in the browser)
git pull --rebase origin main 2>nul
echo.
echo Uploading... a GitHub sign-in window may open the first time.
git push -u origin main
set PUSHERR=%errorlevel%
echo.
if not "%PUSHERR%"=="0" (
  echo Upload failed. Check the username and that the repository exists.
) else (
  echo Done: https://github.com/%GHUSER%/money-flow-simulator
)
pause
