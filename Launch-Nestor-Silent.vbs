Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
strPath = fso.GetParentFolderName(WScript.ScriptFullName)
electronExe = strPath & "\desktop\node_modules\electron\dist\electron.exe"
portableExe = strPath & "\Nestor.exe"

If fso.FileExists(portableExe) Then
    WshShell.Run """" & portableExe & """", 1, False
ElseIf fso.FileExists(electronExe) Then
    WshShell.Run """" & electronExe & """ """ & strPath & "\desktop""", 1, False
Else
    WshShell.Run """" & strPath & "\Start-Nestor.bat""", 0, False
End If
