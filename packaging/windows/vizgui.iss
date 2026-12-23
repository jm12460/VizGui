; Inno Setup script for the VizGui Windows installer. The workflow builds
; dist\VizGui first, then runs:
;   iscc /DAppVersion=0.6.0 packaging\windows\vizgui.iss
; Installs per user (no administrator prompt) to %LOCALAPPDATA%\Programs\VizGui.
; Settings in %APPDATA%\vizgui are kept on uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; Never change AppId: Windows uses it to recognise upgrades.
AppId={{C45007A4-E220-4AEB-83DE-6ADD17903315}
AppName=VizGui
AppVersion={#AppVersion}
AppVerName=VizGui {#AppVersion}
AppPublisher=VizGui contributors
AppPublisherURL=https://github.com/jm12460/VizGui
AppSupportURL=https://github.com/jm12460/VizGui/issues
AppUpdatesURL=https://github.com/jm12460/VizGui/releases
DefaultDirName={autopf}\VizGui
DefaultGroupName=VizGui
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist
OutputBaseFilename=VizGui-Setup-{#AppVersion}
SetupIconFile=vizgui.ico
UninstallDisplayIcon={app}\VizGui.exe
LicenseFile=..\..\LICENSE
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; force: an update closes a VizGui (or go-chromecast) that doesn't answer
; Windows' close request, instead of stopping at Abort/Retry/Ignore.
CloseApplications=force

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\VizGui\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Files from an older version that this one no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Dirs]
; Exists before the first run, so the logs shortcut always opens.
Name: "{localappdata}\vizgui\logs"

[Icons]
Name: "{group}\VizGui"; Filename: "{app}\VizGui.exe"
Name: "{group}\VizGui logs"; Filename: "{localappdata}\vizgui\logs"
Name: "{group}\Uninstall VizGui"; Filename: "{uninstallexe}"
Name: "{autodesktop}\VizGui"; Filename: "{app}\VizGui.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VizGui.exe"; Description: "{cm:LaunchProgram,VizGui}"; Flags: nowait postinstall skipifsilent
