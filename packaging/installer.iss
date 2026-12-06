; Inno Setup. Compilar con: iscc /DAppVersion=1.0.0 packaging\installer.iss
#ifndef AppVersion
#define AppVersion "1.0.0"
#endif
[Setup]
AppId={{6E1B0C3A-5C0D-4F6E-9A55-LOKYCONTROL01}
AppName=Loky Control
AppVersion={#AppVersion}
AppPublisher=Loky Control
DefaultDirName={localappdata}\Programs\Loky Control
DefaultGroupName=Loky Control
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=LokyControl-Setup-{#AppVersion}
SetupIconFile=loky.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\LokyControl.exe
[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el escritorio"
[Files]
Source: "..\app\dist\LokyControl\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\Loky Control"; Filename: "{app}\LokyControl.exe"
Name: "{userdesktop}\Loky Control"; Filename: "{app}\LokyControl.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\LokyControl.exe"; Description: "Abrir Loky Control"; Flags: nowait postinstall skipifsilent
; Los datos (perfiles, móviles) viven en %APPDATA%\LokyControl y NO se borran al desinstalar.
