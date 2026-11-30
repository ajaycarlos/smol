; Inno Setup Script for SMOL (Windows 7 SP1, Windows 10, Windows 11)
; Use Inno Setup 6.2.2 (last Inno Setup 6.x release supporting Windows 7 SP1).
; Compile via: ISCC.exe build\windows\smol_setup.iss

#define MyAppName "SMOL"
#define MyAppVersion "0.3.0"
#define MyAppPublisher "SMOL"
#define MyAppURL "https://github.com/ajaycarlos/smol-DnD-file-compressor"
#define MyAppExeName "smol.exe"

[Setup]
AppId={{9C2E8A4D-7F1B-4C5E-A8D3-6E4F2B1C9A01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
; Windows 7 SP1 minimum (6.1sp1), also supports Windows 8/8.1/10/11
MinVersion=6.1sp1
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Allow per-user installation without admin UAC by default
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
OutputBaseFilename=SMOL-{#MyAppVersion}-Setup
SetupIconFile=..\..\assets\icons\smol.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Launch SMOL automatically when signing in to Windows"; GroupDescription: "Startup:"

[Files]
Source: "..\..\dist\smol\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icons\smol.ico"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\assets\icons\smol.ico"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SMOL"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Cleanly remove per-user config, lock file, and autostart entries before deleting binaries
Filename: "{app}\{#MyAppExeName}"; Parameters: "--uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "SmolCleanUserData"

[UninstallDelete]
Type: filesandordirs; Name: "{userappdata}\SMOL"
Type: filesandordirs; Name: "{app}"
