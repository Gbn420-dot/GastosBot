; Inno Setup 6.3+  -  GastosBot Excel
; Compilar: ISCC.exe /DAppVersion=1.0.0 windows\instalador.iss   (la version la pasa build.bat / GitHub Actions)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "GastosBot Excel"
#define AppExe "GastosBotExcel.exe"

[Setup]
AppId={{F8A4B1A8-8332-4106-85EE-CDA63B2C94AD}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=GastosBot
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=dist_instalador
OutputBaseFilename=GastosBotExcel-Setup-{#AppVersion}
SetupIconFile=gastosbot.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el &Escritorio"; GroupDescription: "Accesos directos:"
Name: "sendto"; Description: "Agregar a ""Enviar a"" (clic derecho en un CSV > Enviar a > {#AppName})"; GroupDescription: "Accesos directos:"

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "ejemplo\respaldo_ejemplo.csv"; DestDir: "{app}\ejemplo"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{sendto}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: sendto

[Run]
Filename: "{app}\{#AppExe}"; Description: "Abrir {#AppName}"; Flags: nowait postinstall skipifsilent
