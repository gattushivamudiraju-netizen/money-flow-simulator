@echo off
echo Stopping the Telegram bot...
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*bot.py*--poll*' }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Write-Host 'Bot stopped.' } else { Write-Host 'The bot was not running.' }"
echo Double-click bot_hidden.vbs to start it again.
pause
