#ifndef MyVersion
  #define MyVersion "1.4.10"
#endif

[Setup]
AppId={{7B3E2C1A-5D4F-4A86-9C21-3F8E6A0D4B57}
AppName=SmartWork
AppVersion={#MyVersion}
AppPublisher=SmartWork
DefaultDirName={localappdata}\Programs\SmartWork
DefaultGroupName=SmartWork
PrivilegesRequired=lowest
CloseApplications=yes
OutputDir=installer
OutputBaseFilename=SmartWork_Setup
SetupIconFile=SmartWork_icon.ico
UninstallDisplayIcon={app}\SmartWork.exe
Compression=lzma2
SolidCompression=yes
DisableProgramGroupPage=yes

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; Flags: unchecked
Name: "startupicon"; Description: "윈도우 시작 시 자동 실행"; Flags: unchecked

[Files]
Source: "dist\SmartWork\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SmartWork"; Filename: "{app}\SmartWork.exe"
Name: "{autodesktop}\SmartWork"; Filename: "{app}\SmartWork.exe"; Tasks: desktopicon
Name: "{userstartup}\SmartWorkManager"; Filename: "{app}\SmartWork.exe"; WorkingDir: "{app}"; Tasks: startupicon

[Run]
Filename: "{app}\SmartWork.exe"; Description: "SmartWork 지금 실행"; Flags: nowait postinstall
