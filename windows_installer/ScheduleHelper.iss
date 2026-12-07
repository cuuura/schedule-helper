; 사용하지 않음: 0.7 샘플용 옛 설치 정의다. 현재 설치 파일은 windows_python/setup.iss로 만든다(CI: python-desktop.yml).
#ifndef ProductVersion
#define ProductVersion "0.7.0"
#endif
[Setup]
AppId={{BA8639D4-B3C2-47CC-BCCE-F14417E3D9EB}
AppName=ScheduleHelper
AppVersion={#ProductVersion}
DefaultDirName={localappdata}\Programs\ScheduleHelper
DefaultGroupName=ScheduleHelper
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputBaseFilename=ScheduleHelperSetup
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\ScheduleHelper.exe
WizardStyle=modern
[Files]
Source: "{#CompanionPath}"; DestDir: "{app}"; DestName: "ScheduleHelper.exe"; Flags: ignoreversion
[Icons]
Name: "{group}\ScheduleHelper"; Filename: "{app}\ScheduleHelper.exe"
[Run]
Filename: "{app}\ScheduleHelper.exe"; Description: "ScheduleHelper 실행"; Flags: postinstall nowait skipifsilent
[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Probe: String;
  Code: Integer;
begin
  Result := '';
  Probe := ExpandConstant('{tmp}\ScheduleHelper-update-check.exe');
  ExtractTemporaryFile('ScheduleHelper-update-check.exe');
  if (not Exec(Probe, '--backup-for-update', '', SW_HIDE, ewWaitUntilTerminated, Code)) or (Code <> 0) then
    Result := '기존 업무 DB를 백업하지 못했습니다. 실행 중인 앱을 닫고 저장 공간을 확인한 후 다시 시도하세요.';
end;
[Files]
Source: "{#CompanionPath}"; DestDir: "{tmp}"; DestName: "ScheduleHelper-update-check.exe"; Flags: dontcopy
