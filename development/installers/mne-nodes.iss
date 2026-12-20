; Inno Setup script for the Windows installer of MNE-Nodes.
; Build it with development/build_installer.py, which passes these defines:
;   AppGuid         the GUID that identifies MNE-Nodes as installed application
;   AppVersion      the version shown to users, e.g. 0.1.2 or 0.1.3.dev2+g1234567
;   NumericVersion  the version as four numbers for the file properties
;   DistDir         the one-folder application built by PyInstaller
;   OutputDir       where the installer is written
;   OutputName      the file name of the installer without ".exe"

#ifndef AppVersion
  #error Build the installer with development/build_installer.py
#endif

#define UninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{" + AppGuid + "}_is1"

[Setup]
; "{{" is a literal "{", and the last "}" closes the GUID after "{#AppGuid}".
AppId={{{#AppGuid}}
AppName=MNE-Nodes
AppVersion={#AppVersion}
AppVerName=MNE-Nodes {#AppVersion}
AppPublisher=MNE-Nodes developers
AppPublisherURL=https://github.com/marsipu/mne-nodes
AppSupportURL=https://github.com/marsipu/mne-nodes/issues
AppUpdatesURL=https://github.com/marsipu/mne-nodes/releases
VersionInfoVersion={#NumericVersion}
; Install for the current user, which needs no administrator rights.
; Users can choose to install for all users in a dialog instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
DefaultDirName={autopf}\MNE-Nodes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=mne-nodes.ico
UninstallDisplayIcon={app}\mne-nodes.exe
UninstallDisplayName=MNE-Nodes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
SetupLogging=yes
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\MNE-Nodes"; Filename: "{app}\mne-nodes.exe"
Name: "{autodesktop}\MNE-Nodes"; Filename: "{app}\mne-nodes.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\mne-nodes.exe"; Description: "{cm:LaunchProgram,MNE-Nodes}"; Flags: nowait postinstall skipifsilent

[Code]
{ Run the uninstaller of a version registered under RootKey, if there is one.
  Return an error message if it could not be uninstalled. }
function UninstallPrevious(RootKey: Integer): String;
var
  Uninstaller: String;
  ResultCode: Integer;
  Waited: Integer;
begin
  Result := '';
  if not RegQueryStringValue(RootKey, '{#UninstallKey}', 'UninstallString',
                             Uninstaller) then
    Exit;
  Uninstaller := RemoveQuotes(Uninstaller);
  if not FileExists(Uninstaller) then
    Exit;
  Log('Uninstalling previous version: ' + Uninstaller);
  { ShellExec, unlike Exec, asks for administrator rights if the previous
    version was installed for all users. }
  if not ShellExec('', Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '',
                   SW_HIDE, ewWaitUntilTerminated, ResultCode)
     or (ResultCode <> 0) then
  begin
    Result := 'The installed version of MNE-Nodes could not be uninstalled. '
      + 'Close MNE-Nodes, uninstall it in the Windows settings and run this '
      + 'installer again.';
    Exit;
  end;
  { The uninstaller deletes itself only after it returned. Wait for it, so that
    it does not remove files of the new version. }
  Waited := 0;
  while FileExists(Uninstaller) and (Waited < 30000) do
  begin
    Sleep(250);
    Waited := Waited + 250;
  end;
end;

{ Remove earlier versions completely before installing, so that no files of
  them remain next to the new version. Settings are stored elsewhere and kept. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := UninstallPrevious(HKCU);
  if Result = '' then
    Result := UninstallPrevious(HKLM);
end;
