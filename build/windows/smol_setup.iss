; Inno Setup Script for SMOL (Windows 7 SP1, Windows 10, Windows 11 - x64 & x86)
; Use Inno Setup 6.2.2 (last Inno Setup 6.x release supporting Windows 7 SP1).
; Compile x64 via: ISCC.exe /DMyAppArch=x64 build\windows\smol_setup.iss
; Compile x86 via: ISCC.exe /DMyAppArch=x86 build\windows\smol_setup.iss

#define MyAppName "SMOL"
#ifndef MyAppVersion
#define MyAppVersion "6.0.0"
#endif
#ifndef MyAppArch
  #define MyAppArch "x64"
#endif
#ifndef MyAppSourceDir
  #define MyAppSourceDir "..\..\dist\smol"
#endif
#define MyAppPublisher "ajaycarlos"
#define MyAppURL "https://buymeacoffee.com/ajaycarlos"
#define MyAppPublisherURL "https://buymeacoffee.com/ajaycarlos"
#define MyAppSupportURL "https://github.com/ajaycarlos/smol"
#define MyAppExeName "smol.exe"

[Setup]
AppId={{9C2E8A4D-7F1B-4C5E-A8D3-6E4F2B1C9A01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppPublisherURL}
AppSupportURL={#MyAppSupportURL}
AppUpdatesURL={#MyAppSupportURL}
AppComments=Hold. Drag. Drop. Smol.
VersionInfoCompany=ajaycarlos (buymeacoffee.com/ajaycarlos)
VersionInfoDescription=Hold. Drag. Drop. Smol.
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
; Windows 7 SP1 minimum (6.1sp1), also supports Windows 8/8.1/10/11
MinVersion=6.1sp1
#if MyAppArch == "x86"
  #if VER >= 0x06030000
    ArchitecturesAllowed=x86compatible
  #else
    ArchitecturesAllowed=x86 x64
  #endif
  OutputBaseFilename=SMOL-{#MyAppVersion}-x86-Setup
#else
  #if VER >= 0x06030000
    ArchitecturesAllowed=x64compatible
    ArchitecturesInstallIn64BitMode=x64compatible
  #else
    ArchitecturesAllowed=x64
    ArchitecturesInstallIn64BitMode=x64
  #endif
  OutputBaseFilename=SMOL-{#MyAppVersion}-Setup
#endif
; Allow per-user installation without admin UAC by default
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
SetupIconFile=..\..\assets\icons\smol.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
ChangesAssociations=yes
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
Source: "{#MyAppSourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\assets\icons\smol.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\smol.ico"; IconIndex: 0
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\smol.ico"; IconIndex: 0; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "SMOL"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Classes\*\shell\SMOL"; Flags: uninsdeletekey

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Cleanly remove per-user config, lock file, and autostart entries before deleting binaries
Filename: "{app}\{#MyAppExeName}"; Parameters: "--uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "SmolCleanUserData"

[UninstallDelete]
Type: filesandordirs; Name: "{userappdata}\SMOL"
Type: filesandordirs; Name: "{localappdata}\SMOL"
Type: filesandordirs; Name: "{app}"

[Code]
procedure SHChangeNotify(wEventId: Longint; uFlags: Cardinal; dwItem1, dwItem2: Longint);
  external 'SHChangeNotify@shell32.dll stdcall';

procedure RefreshWindowsIconCache();
var
  ErrorCode: Integer;
begin
  // Notify Windows Shell / Explorer to reload shortcut and file association icons
  SHChangeNotify($08000000, $0000, 0, 0);
  Exec(ExpandConstant('{sys}\ie4uinit.exe'), '-show', '', SW_HIDE, ewNoWait, ErrorCode);
  Exec(ExpandConstant('{sys}\ie4uinit.exe'), '-ClearIconCache', '', SW_HIDE, ewNoWait, ErrorCode);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    RefreshWindowsIconCache();
end;

function InitializeUninstall(): Boolean;
var
  ErrorCode: Integer;
begin
  // Terminate any running SMOL instances cleanly so files and locks are released before uninstall
  Exec('taskkill.exe', '/f /im smol.exe', '', SW_HIDE, ewWaitUntilTerminated, ErrorCode);
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RefreshWindowsIconCache();
end;
