Option Explicit

If WScript.Arguments.Count <> 3 Then
    WScript.Quit 87
End If

Function Quote(value)
    Quote = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function

Dim shell, supervisorScript, projectRoot, taskName, command
Set shell = CreateObject("WScript.Shell")
supervisorScript = WScript.Arguments(0)
projectRoot = WScript.Arguments(1)
taskName = WScript.Arguments(2)

command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & _
    Quote(supervisorScript) & " -ProjectRoot " & Quote(projectRoot) & " -TaskName " & Quote(taskName)
shell.Run command, 0, False
