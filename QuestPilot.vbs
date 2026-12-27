' Opens QuestPilot without the console window. Its output goes to questpilot.log.
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
shell.Run "cmd /c .venv\Scripts\python.exe -X utf8 main.py > questpilot.log 2>&1", 0, False
