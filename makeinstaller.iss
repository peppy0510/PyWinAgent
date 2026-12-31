; http://www.jrsoftware.org/ishelp/index.php

[Setup]
AppName="PyWinAgent"
AppVerName="PyWinAgent 0.2.2"
DefaultDirName="{autopf}\PyWinAgent"
DefaultGroupName="PyWinAgent"
AppVersion="0.2.2"
AppCopyright="Taehong Kim"
AppPublisher="Taehong Kim"
UninstallDisplayIcon="{app}\PyWinAgent.exe"
Compression=lzma2/max
SolidCompression=yes
OutputDir=".dist"
OutputBaseFilename="PyWinAgent-0.2.2-Setup"
; VersionInfoVersion="0.2.2"
VersionInfoProductVersion="0.2.2"
VersionInfoCompany="Taehong Kim"
VersionInfoCopyright="Taehong Kim"
ArchitecturesInstallIn64BitMode="x64compatible"
CloseApplications=force
RestartApplications=no

[Files]
Source: ".dist\*"; DestDir: "{app}"; Flags: recursesubdirs

[Icons]
Name: "{group}\PyWinAgent"; Filename: "{app}\PyWinAgent.exe"
Name: "{commondesktop}\PyWinAgent"; Filename: "{app}\PyWinAgent.exe"

[Run]
; Explorer starts it with a clean environment. After an in-app update Setup has the one of the
; old copy, and a onefile exe would look for that copy's files. makebuild.py renames {win}\name.exe
Filename: "{%WINDIR}\explorer.exe"; Parameters: """{app}\PyWinAgent.exe"""; Description: "Launch PyWinAgent"; Flags: nowait postinstall skipifsilent
