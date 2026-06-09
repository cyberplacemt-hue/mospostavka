; Inno Setup script for МосПоставка помогатор
; Requires Inno Setup 6.x (iscc.exe)
; Build command: iscc.exe installer.iss

#define MyAppName      "МосПоставка помогатор"
#define MyAppVersion   "1.9.0"
#define MyAppPublisher "МосПоставка"
#define MyAppURL       "https://github.com/mospostavka/pomogator"
#define MyAppExeName   "MosPostavka.exe"
#define MyAppSetupName "Setup_MosPostavka_" + StringChange(MyAppVersion, ".", "")

[Setup]
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\MosPostavka
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=LICENSE.txt
OutputDir=dist
OutputBaseFilename={#MyAppSetupName}
SetupIconFile=app\static\favicon.ico
WizardStyle=modern
WizardImageFile=installer\wizard_image.bmp
WizardSmallImageFile=installer\wizard_small.bmp
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
CloseApplications=yes
ArchitecturesAllowed=x64compatible
MinVersion=10.0

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}";       DestDir: "{app}"; Flags: ignoreversion
Source: "installer\installed.flag";   DestDir: "{app}"; Flags: ignoreversion
Source: "installer\env_template";     DestDir: "{localappdata}\MosPostavka"; DestName: ".env"; Flags: onlyifdoesntexist
Source: "README.md";                  DestDir: "{app}"; Flags: ignoreversion; DestName: "README.txt"
Source: "LICENSE.txt";                DestDir: "{app}"; Flags: ignoreversion

[Dirs]
Name: "{localappdata}\MosPostavka"; Permissions: users-modify
Name: "{localappdata}\MosPostavka\logs"; Permissions: users-modify
Name: "{localappdata}\MosPostavka\отчеты"; Permissions: users-modify

[Icons]
Name: "{autoprograms}\{#MyAppName}";  Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "Запустить МосПоставка помогатор"
Name: "{autodesktop}\{#MyAppName}";   Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "Запустить МосПоставка помогатор"; Tasks: desktopicon
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[CustomMessages]
russian.DeleteDataQuestion=Удалить данные приложения (база данных, настройки, логи)?
russian.DeleteDataCaption=Удаление данных

[Code]
function ShouldRemoveData: Boolean;
begin
  Result := MsgBox(CustomMessage('DeleteDataQuestion'), mbConfirmation, MB_YESNO) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if ShouldRemoveData then
    begin
      DataDir := ExpandConstant('{localappdata}') + '\MosPostavka';
      if DirExists(DataDir) then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;
