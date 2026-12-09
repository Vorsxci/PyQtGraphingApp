; Inno Setup script for the PubliGraph Suite Windows installer.
;
; Built by the "Windows exe" GitHub workflow after PyInstaller has made
; dist\PubliGraphSuite\. To build it yourself (Inno Setup 6 or later):
;     iscc /DAppVersion=0.25.0 packaging\installer\publigraph.iss
; Output: dist\installer\PubliGraphSuite-Setup-<version>.exe
;
; Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\PubliGraph Suite.
; Settings (registry) and AutoRecover files live elsewhere, so updates and
; uninstalls leave them alone. The in-app updater runs this installer with
; /SILENT /CLOSEAPPLICATIONS /LAUNCH=1.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "PubliGraph Suite"
#define AppExe "PubliGraphSuite.exe"
#define Root AddBackslash(SourcePath) + "..\.."

[Setup]
; Never change AppId: Windows uses it to recognise updates of the same app.
AppId={{F5FEC078-3685-438E-A14A-5168D231F97F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Vorsxci
AppPublisherURL=https://github.com/Vorsxci/PyQtGraphingApp
AppSupportURL=https://github.com/Vorsxci/PyQtGraphingApp/issues
AppUpdatesURL=https://github.com/Vorsxci/PyQtGraphingApp/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#Root}\dist\installer
OutputBaseFilename=PubliGraphSuite-Setup-{#AppVersion}
SetupIconFile={#Root}\graphsuite\resources\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
RestartApplications=no
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "pgsassoc"; Description: "Open PubliGraph project files (.pgs) with {#AppName}"; GroupDescription: "File types:"

[InstallDelete]
; Drop files left by the previous version (old library versions) before copying the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Root}\dist\PubliGraphSuite\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "PubliGraphSuite.PubliGraphSuite"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "PubliGraphSuite.PubliGraphSuite"

[Registry]
Root: HKA; Subkey: "Software\Classes\.pgs\OpenWithProgids"; ValueType: string; ValueName: "PubliGraphSuite.Project"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pgsassoc
Root: HKA; Subkey: "Software\Classes\PubliGraphSuite.Project"; ValueType: string; ValueName: ""; ValueData: "PubliGraph Suite Project"; Flags: uninsdeletekey; Tasks: pgsassoc
Root: HKA; Subkey: "Software\Classes\PubliGraphSuite.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"; Tasks: pgsassoc
Root: HKA; Subkey: "Software\Classes\PubliGraphSuite.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: pgsassoc
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".csv"; ValueData: ""; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".pgs"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".sif"; ValueData: ""

[Run]
; Normal install: "Launch PubliGraph Suite" checkbox on the last page.
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Update from inside the app (/SILENT /LAUNCH=1): start the new version straight away.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: LaunchAfterUpdate

[Code]
function LaunchAfterUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:LAUNCH|0}') = '1');
end;
