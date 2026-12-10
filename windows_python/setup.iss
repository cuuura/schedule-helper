[Setup]
AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}
AppName=ScheduleHelper Python
SetupIconFile=..\schedule_helper\assets\calendar.ico
UninstallDisplayIcon={app}\ScheduleHelper.exe
AppVersion=1.0.0rc73
DefaultDirName={localappdata}\Programs\ScheduleHelperPython
DefaultGroupName=ScheduleHelper Python
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=ScheduleHelper-Python-Setup
OutputDir=..\release
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Close a running (old or current) ScheduleHelper, including the --mcp process, so the files can be replaced. No AppMutex:
; the --mcp process started by an AI app would block every install.
CloseApplications=force
RestartApplications=no
[Languages]
Name: "korean"; MessagesFile: "Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Files]
Source: "..\dist\ScheduleHelper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Dirs]
; User data lives beside the exe (data = work DB and originals, backups, logs). Inno removes only files it installed and
; never a folder marked uninsneveruninstall, so an uninstall or an upgrade keeps all three. Do not add uninstall-delete
; entries for them.
Name: "{app}\data"; Flags: uninsneveruninstall
Name: "{app}\backups"; Flags: uninsneveruninstall
Name: "{app}\logs"; Flags: uninsneveruninstall
[Registry]
Root: HKCU; Subkey: "Software\ScheduleHelper"; ValueType: string; ValueName: "InstalledExecutable"; ValueData: "{app}\ScheduleHelper.exe"; Flags: uninsdeletevalue
[Icons]
Name: "{group}\업무 비서"; Filename: "{app}\ScheduleHelper.exe"
[Run]
Filename: "{app}\ScheduleHelper.exe"; Flags: postinstall nowait skipifsilent; Description: "ScheduleHelper 실행"
[UninstallRun]
Filename: "{app}\ScheduleHelper.exe"; Parameters: "--mcp-unregister"; Flags: runhidden waituntilterminated; RunOnceId: "McpUnregister"
[Code]
procedure ClearOwnStartupValue(const ValueName: String);
var
  Value: String;
  Expected: String;
  Key: String;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Run';
  Expected := ExpandConstant('{app}\ScheduleHelper.exe');
  if RegQueryStringValue(HKCU, Key, ValueName, Value) then
    if (CompareText(Value, Expected) = 0) or (CompareText(Value, '"' + Expected + '"') = 0) then
      RegDeleteValue(HKCU, Key, ValueName);
end;

procedure CurUninstallStepChangedNotice(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('업무 데이터(업무·원본·백업·기록)는 이 PC에 그대로 남아 있습니다.' + #13#10 + ExpandConstant('{app}') + #13#10 +
      '(data · backups · logs 폴더) 다시 같은 폴더에 설치하면 이어서 쓸 수 있고, 필요 없으면 이 폴더를 직접 지우세요.', mbInformation, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    ClearOwnStartupValue('ScheduleHelper');
    ClearOwnStartupValue('ScheduleHelperSample');
  end;
  CurUninstallStepChangedNotice(CurUninstallStep);
end;
