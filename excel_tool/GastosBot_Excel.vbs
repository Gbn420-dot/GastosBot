' GastosBot Excel - lanzador SIN caja de consola
' Doble clic: abre la ventana del generador. Arrastrar un CSV sobre este archivo: crea el Excel junto al CSV.
' Orden de busqueda: 1) GastosBotExcel.exe junto a este archivo   2) pyw -3 (lanzador de Python)   3) pythonw
' Solo ASCII a proposito: el Host de Windows Script lee el archivo con la pagina de codigos del sistema.
Option Explicit

Const TITULO = "GastosBot Excel"
Dim sh, fso, aqui, script, exe, args, i, cand, codigo, hayPython, faltaModulo

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
aqui = fso.GetParentFolderName(WScript.ScriptFullName)
script = fso.BuildPath(aqui, "excel_builder.py")
exe = fso.BuildPath(aqui, "GastosBotExcel.exe")

args = ""
For i = 0 To WScript.Arguments.Count - 1
  args = args & " " & Comillas(WScript.Arguments(i))
Next

Function Comillas(s)
  Comillas = Chr(34) & Replace(s, Chr(34), "") & Chr(34)
End Function

' Ejecuta oculto. Devuelve el codigo de salida (esperando) o -1 si el programa no existe o no pudo iniciarse.
Function Ejecutar(cmd, esperar)
  Dim r
  On Error Resume Next
  sh.CurrentDirectory = aqui
  r = sh.Run(cmd, 0, esperar)
  If Err.Number <> 0 Then
    r = -1
    Err.Clear
  End If
  On Error GoTo 0
  Ejecutar = r
End Function

' 1) El .exe ya compilado no necesita Python
If fso.FileExists(exe) Then
  If Ejecutar(Comillas(exe) & args, False) <> -1 Then WScript.Quit 0
End If

' 2) Python del sistema
If Not fso.FileExists(script) Then
  MsgBox "No encuentro excel_builder.py junto a este archivo:" & vbCrLf & aqui, vbExclamation, TITULO
  WScript.Quit 1
End If

hayPython = False
faltaModulo = False
For Each cand In Array("pyw -3", "pythonw")
  codigo = Ejecutar(cand & " -c " & Chr(34) & "import xlsxwriter" & Chr(34), True)
  If codigo = 0 Then
    If Ejecutar(cand & " " & Comillas(script) & args, False) <> -1 Then WScript.Quit 0
  ElseIf codigo <> -1 Then
    hayPython = True
    faltaModulo = True
  End If
Next

If hayPython And faltaModulo Then
  MsgBox "Falta la libreria xlsxwriter. Abre el Simbolo del sistema y ejecuta:" & vbCrLf & vbCrLf & _
         "    pip install xlsxwriter" & vbCrLf & vbCrLf & "Luego vuelve a abrir este archivo.", vbExclamation, TITULO
Else
  MsgBox "No encontre Python ni GastosBotExcel.exe." & vbCrLf & vbCrLf & _
         "Instala Python desde python.org (marca 'Add python.exe to PATH') o usa el instalador GastosBotExcel-Setup.", vbExclamation, TITULO
End If
WScript.Quit 1
