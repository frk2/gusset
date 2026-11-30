; Inno Setup script for Gusset's Windows installer: a per-user install that needs no admin rights.
;
;   iscc /DAppVersion=0.6.0 /DSourceDir=..\..\dist\gusset /DOutputDir=..\..\dist packaging\windows\gusset.iss
;
; (packaging/windows/build_installer.ps1 runs this with the version from src/gusset/__init__.py.)
; Installs to %LOCALAPPDATA%\Programs\Gusset, adds a Start menu entry, "Open in Gusset" on folders,
; Gusset in "Open with" for .toml files, and an uninstaller. Uninstalling leaves the user's projects,
; My library (%APPDATA%\Gusset\library) and settings in place, and says so.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\gusset"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

[Setup]
AppId={{6A0C2E57-3B1D-4C59-9E0B-6F7A1C2B9D40}
AppName=Gusset
AppVersion={#AppVersion}
AppVerName=Gusset {#AppVersion}
AppPublisher=Gusset
AppPublisherURL=https://github.com/frk2/gusset
AppSupportURL=https://github.com/frk2/gusset/issues
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Gusset
VersionInfoDescription=Gusset installer
DefaultDirName={autopf}\Gusset
DefaultGroupName=Gusset
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=Gusset-{#AppVersion}-windows-x64-setup
SetupIconFile=..\icons\gusset.ico
UninstallDisplayIcon={app}\Gusset.exe
UninstallDisplayName=Gusset {#AppVersion}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
ChangesAssociations=yes
CloseApplications=yes
LicenseFile=license-notice.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
ConfirmUninstall=Remove %1 from this computer?%n%nYour projects, My library (%APPDATA%\Gusset\library) and Gusset's settings stay where they are. Delete them yourself if you no longer need them.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "folderverb"; Description: "Add ""Open in Gusset"" to folders in File Explorer"; GroupDescription: "File Explorer:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Gusset"; Filename: "{app}\Gusset.exe"; AppUserModelID: "Gusset.Gusset"; Comment: "Agent-first CAD for functional mechanisms"
Name: "{autoprograms}\Gusset licenses"; Filename: "{app}\_internal\licenses\licenses.md"
Name: "{autodesktop}\Gusset"; Filename: "{app}\Gusset.exe"; AppUserModelID: "Gusset.Gusset"; Tasks: desktopicon

[Registry]
; The application, so Windows can offer it in "Open with"
Root: HKA; Subkey: "Software\Classes\Applications\Gusset.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "Gusset"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\Gusset.exe\shell\open\command"; ValueType: string; ValueData: """{app}\Gusset.exe"" ""%1"""
; A gusset.toml opens its project: Gusset is offered in "Open with" for .toml (never made the default)
Root: HKA; Subkey: "Software\Classes\Gusset.Project"; ValueType: string; ValueData: "Gusset project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Gusset.Project\DefaultIcon"; ValueType: string; ValueData: "{app}\Gusset.exe,0"
Root: HKA; Subkey: "Software\Classes\Gusset.Project\shell\open\command"; ValueType: string; ValueData: """{app}\Gusset.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.toml\OpenWithProgids"; ValueType: string; ValueName: "Gusset.Project"; ValueData: ""; Flags: uninsdeletevalue
; "Open in Gusset" on a folder, and on the background of an open folder
Root: HKA; Subkey: "Software\Classes\Directory\shell\Gusset"; ValueType: string; ValueData: "Open in Gusset"; Tasks: folderverb; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Directory\shell\Gusset"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\Gusset.exe,0"; Tasks: folderverb
Root: HKA; Subkey: "Software\Classes\Directory\shell\Gusset\command"; ValueType: string; ValueData: """{app}\Gusset.exe"" ""%1"""; Tasks: folderverb
Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\Gusset"; ValueType: string; ValueData: "Open in Gusset"; Tasks: folderverb; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\Gusset"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\Gusset.exe,0"; Tasks: folderverb
Root: HKA; Subkey: "Software\Classes\Directory\Background\shell\Gusset\command"; ValueType: string; ValueData: """{app}\Gusset.exe"" ""%V"""; Tasks: folderverb

[Run]
Filename: "{app}\Gusset.exe"; Description: "{cm:LaunchProgram,Gusset}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Python bytecode caches the app may have written next to itself; nothing of the user's
Type: filesandordirs; Name: "{app}\_internal\__pycache__"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
    MsgBox('Gusset was removed.' + #13#10 + #13#10 +
      'Your projects, My library (' + ExpandConstant('{userappdata}') + '\Gusset\library) and Gusset''s settings ' +
      'were left in place. Delete them yourself if you no longer need them.', mbInformation, MB_OK);
end;
