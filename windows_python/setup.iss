[Setup]
AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}
AppName=ScheduleHelper Python
SetupIconFile=..\schedule_helper\assets\calendar.ico
UninstallDisplayIcon={app}\ScheduleHelper.exe
AppVersion=1.0.0rc1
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
