[Setup]
AppName=Olcum Analiz
AppVersion=0.1.0
DefaultDirName={autopf}\OlcumAnaliz
DefaultGroupName=Olcum Analiz
PrivilegesRequired=lowest
OutputBaseFilename=olcum-analiz-setup
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\olcum-analiz\*"; DestDir: "{app}"; Flags: recursesubdirs

[Icons]
Name: "{group}\Olcum Analiz"; Filename: "{app}\olcum-analiz.exe"
Name: "{autodesktop}\Olcum Analiz"; Filename: "{app}\olcum-analiz.exe"
