' Starts the Telegram bot hidden (no black window). Output goes to bot.log.
' Double-click to start. Use stop_bot.bat to stop it.
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = dir
py = dir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(py) Then
  MsgBox "Run setup.bat first.", 48, "Money Flow bot"
  WScript.Quit 1
End If
sh.Run """" & py & """ bot.py --poll --log bot.log", 0, False
