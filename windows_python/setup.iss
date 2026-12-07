[Setup]
AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}
AppName=ScheduleHelper Python
SetupIconFile=..\schedule_helper\assets\calendar.ico
UninstallDisplayIcon={app}\ScheduleHelper.exe
AppVersion=1.0.0rc31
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
[Files]
Source: "..\dist\ScheduleHelper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Registry]
Root: HKCU; Subkey: "Software\ScheduleHelper"; ValueType: string; ValueName: "InstalledExecutable"; ValueData: "{app}\ScheduleHelper.exe"; Flags: uninsdeletevalue
[Icons]
Name: "{group}\업무 비서"; Filename: "{app}\ScheduleHelper.exe"
[Run]
Filename: "{app}\ScheduleHelper.exe"; Flags: postinstall nowait skipifsilent; Description: "ScheduleHelper 실행"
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

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    ClearOwnStartupValue('ScheduleHelper');
    ClearOwnStartupValue('ScheduleHelperSample');
  end;
end;
