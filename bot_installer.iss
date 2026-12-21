[Setup]
AppId={{6F1D2B7C-8A4E-4C59-9E3B-5A7C1D2E4F60}
AppName=MyDot Bot
AppVersion=1.0
DefaultDirName={localappdata}\MyDotBot
DefaultGroupName=MyDot Bot
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=MyDotBot-Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\MyDotBot.exe
SetupIconFile=bot.ico

[Tasks]
Name: "startup"; Description: "Start automatically (hidden) when Windows starts"

[Files]
Source: "dist\MyDotBot.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userstartup}\MyDot Bot"; Filename: "{app}\MyDotBot.exe"; WorkingDir: "{app}"; Tasks: startup
Name: "{autoprograms}\MyDot Bot\Start bot"; Filename: "{app}\MyDotBot.exe"; WorkingDir: "{app}"
Name: "{autoprograms}\MyDot Bot\Stop bot"; Filename: "{sys}\taskkill.exe"; Parameters: "/f /im MyDotBot.exe"; IconFilename: "{app}\MyDotBot.exe"; Flags: runminimized
Name: "{autoprograms}\MyDot Bot\Edit settings"; Filename: "{sys}\notepad.exe"; Parameters: """{userappdata}\MyDotBot\config.json"""
Name: "{autoprograms}\MyDot Bot\View log"; Filename: "{sys}\notepad.exe"; Parameters: """{userappdata}\MyDotBot\bot_log.txt"""

[Run]
Filename: "{app}\MyDotBot.exe"; Description: "Start the bot now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{userappdata}\MyDotBot\config.json"
Type: files; Name: "{userappdata}\MyDotBot\mydot_cookie_*.txt"

[Code]
procedure KillBot();
var
  rc: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im MyDotBot.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    KillBot();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    KillBot();
end;
