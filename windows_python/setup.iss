; Edition is chosen at build time: ISCC /DEdition=Chorong builds the Chorong Edition from dist-chorong. Same AppId,
; install folder and data folders, so installing one edition over the other only switches the startup window look.
#ifndef Edition
#define Edition ""
#endif
#if Edition == ""
#define SetupName "ScheduleHelper-Python-Setup"
#define DistDir "dist"
#else
#define SetupName "ScheduleHelper-Python-Setup-" + Edition
#define DistDir "dist-" + LowerCase(Edition)
#endif
[Setup]
AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}
AppName=ScheduleHelper Python
SetupIconFile=..\schedule_helper\assets\calendar.ico
UninstallDisplayIcon={app}\ScheduleHelper.exe
AppVersion=1.0.0rc87
DefaultDirName={localappdata}\Programs\ScheduleHelperPython
DefaultGroupName=ScheduleHelper Python
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename={#SetupName}
OutputDir=..\release
Compression=lzma2
SolidCompression=yes
; The Chorong build sets SCHEDULEHELPER_SETUP_PASSWORD from a repository secret; the standard build leaves it empty.
#define SetupPassword GetEnv("SCHEDULEHELPER_SETUP_PASSWORD")
#if SetupPassword != ""
Password={#SetupPassword}
#if Ver >= EncodeVer(6,4,0)
Encryption=yes
#endif
#endif
WizardStyle=modern
; Close a running (old or current) ScheduleHelper, including the --mcp process, so the files can be replaced. No AppMutex:
; the --mcp process started by an AI app would block every install.
CloseApplications=force
RestartApplications=no
[Languages]
Name: "korean"; MessagesFile: "Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Files]
Source: "..\{#DistDir}\ScheduleHelper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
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

function GetLongPathName(lpszShortPath: String; lpszLongPath: String; cchBuffer: Cardinal): Cardinal;
  external 'GetLongPathNameW@kernel32.dll stdcall';

// 8.3 short components (C:\Users\RUNNER~1) expanded, so {app} and ExecutablePath compare in the same form.
function LongPath(const S: String): String;
var
  Buf: String;
  Len: Cardinal;
begin
  Result := S;
  Buf := StringOfChar(' ', 1024);
  Len := GetLongPathName(S, Buf, 1024);
  if (Len > 0) and (Len < 1024) then
    Result := Copy(Buf, 1, Len);
end;

// Uninstall does not use Restart Manager, so end every ScheduleHelper.exe that runs from {app} (GUI and --mcp server,
// like CloseApplications=force does for setup). Processes are matched by full path, never by name alone, so a portable
// copy elsewhere is untouched. Returns the number of matching processes found by the scan.
function EndAppProcesses(KillThem: Boolean): Integer;
var
  Locator, Service, Items, Proc, PathValue: Variant;
  Prefix, ExePath: String;
  I, Count: Integer;
begin
  Result := 0;
  Prefix := Lowercase(LongPath(ExpandConstant('{app}'))) + '\';
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\cimv2');
    Items := Service.ExecQuery('SELECT * FROM Win32_Process WHERE Name = ''ScheduleHelper.exe''');
    Count := Items.Count;
    for I := 0 to Count - 1 do
    begin
      Proc := Items.ItemIndex(I);
      PathValue := Proc.ExecutablePath;
      if VarIsNull(PathValue) or VarIsEmpty(PathValue) then
        Continue;
      ExePath := PathValue;
      ExePath := Lowercase(LongPath(ExePath));
      if Copy(ExePath, 1, Length(Prefix)) = Prefix then
      begin
        Result := Result + 1;
        if KillThem then
          Proc.Terminate();
      end;
    end;
  except
    Log('EndAppProcesses failed: ' + GetExceptionMessage);
  end;
end;

procedure CloseRunningApp;
var
  Attempt: Integer;
begin
  for Attempt := 1 to 10 do
  begin
    if EndAppProcesses(True) = 0 then
      Break;
    Sleep(300);
  end;
  Sleep(300);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    CloseRunningApp;
    ClearOwnStartupValue('ScheduleHelper');
    ClearOwnStartupValue('ScheduleHelperSample');
  end;
  CurUninstallStepChangedNotice(CurUninstallStep);
end;
