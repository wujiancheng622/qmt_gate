Option Explicit

If WScript.Arguments.Count <> 3 Then
    WScript.Quit 87
End If

Function Quote(value)
    Quote = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function

Dim shell, runnerScript, projectRoot, distribution, command
Set shell = CreateObject("WScript.Shell")
runnerScript = WScript.Arguments(0)
projectRoot = WScript.Arguments(1)
distribution = WScript.Arguments(2)

command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File " & _
    Quote(runnerScript) & " -ProjectRoot " & Quote(projectRoot) & " -Distribution " & Quote(distribution)

' Run invisibly and return immediately to Task Scheduler.
shell.Run command, 0, False
