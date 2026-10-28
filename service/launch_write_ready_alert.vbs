' Runs scripts\write_ready_alert.py with no window (the uv venv's pythonw.exe is a console launcher and flashes).
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "D:\src\qmt_gate"
shell.Run """D:\src\qmt_gate\.venv\Scripts\python.exe"" ""D:\src\qmt_gate\scripts\write_ready_alert.py""", 0, True
