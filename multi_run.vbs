Option Explicit

Dim shell, fso, projectDir, runtimeDir, logFile, quote, command
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
projectDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = projectDir

runtimeDir = fso.BuildPath(projectDir, ".runtime")
If Not fso.FolderExists(runtimeDir) Then fso.CreateFolder runtimeDir
logFile = fso.BuildPath(runtimeDir, "launcher-startup.log")

' Reuse the same verified launcher as run.bat, but without a console.
' Do not swallow Python tracebacks: capture them for failed hidden starts.
quote = Chr(34)
command = "cmd.exe /d /c " & quote & quote & fso.BuildPath(projectDir, "run.bat") & quote & " >> " & quote & logFile & quote & " 2>&1" & quote
shell.Run command, 0, False
