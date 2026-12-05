[Setup]
AppId={{65966A63-A51F-479C-80A3-FE004E6D025F}
AppName=ScheduleHelper Python
AppVersion=0.8.0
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
[Icons]
Name: "{group}\업무 비서"; Filename: "{app}\ScheduleHelper.exe"
[Run]
Filename: "{app}\ScheduleHelper.exe"; Flags: postinstall nowait skipifsilent; Description: "ScheduleHelper 실행"
