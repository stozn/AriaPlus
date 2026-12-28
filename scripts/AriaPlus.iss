; Generated payload is the same clean, tested directory used for the portable ZIP.
#define Payload "..\.build\stage\AriaPlus"
[Setup]
AppId=stozn.AriaPlus
AppName=AriaPlus
AppVersion={#Version}
VersionInfoVersion={#Version}.0
AppPublisher=stozn
AppPublisherURL=https://github.com/stozn/AriaPlus
AppUpdatesURL=https://github.com/stozn/AriaPlus/releases
DefaultDirName={localappdata}\Programs\AriaPlus
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
AllowNoIcons=yes
DisableDirPage=auto
DisableWelcomePage=no
WizardStyle=modern dynamic
SetupIconFile=..\.build\ariaplus.ico
UninstallDisplayIcon={app}\AriaPlus.exe
AppMutex=AriaPlus.Installed.Desktop
CloseApplications=no
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=AriaPlus-{#Version}-Setup
Compression=lzma2/fast
SolidCompression=yes

[Languages]
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Messages]
SetupAppRunningError=请先右键单击托盘中的 %1，选择“退出”以保存下载进度，再继续安装。
UninstallAppRunningError=请先从系统托盘退出 %1，再继续卸载。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式"
Name: "startup"; Description: "登录 Windows 后自动启动并缩至托盘"; GroupDescription: "启动选项"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Excludes: "data\*"; Flags: ignoreversion recursesubdirs
Source: "..\.build\installed.flag"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\AriaPlus"; Filename: "{app}\AriaPlus.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\AriaPlus"; Filename: "{app}\AriaPlus.exe"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{userstartup}\AriaPlus"; Filename: "{app}\AriaPlus.exe"; Parameters: "--tray"; WorkingDir: "{app}"; Tasks: startup

[Run]
Filename: "{app}\AriaPlus.exe"; Description: "启动 AriaPlus"; Flags: postinstall nowait skipifsilent
Filename: "{app}\AriaPlus.exe"; Flags: nowait skipifnotsilent; Check: Updating

[UninstallRun]
Filename: "{app}\AriaPlus.exe"; Parameters: "--unregister-browser"; Flags: runhidden skipifdoesntexist; RunOnceId: "RemoveOwnedChromeHost"

[Code]
function Updating: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/UPDATE') = 0 then
      Result := True;
end;

function InitializeSetup: Boolean;
var
  I: Integer;
begin
  if Updating then
    for I := 1 to 100 do begin
      if not CheckForMutexes('AriaPlus.Installed.Desktop') then
        Break;
      Sleep(100);
    end;
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not FileExists(ExpandConstant('{app}\installed.flag')) and
     (DirExists(ExpandConstant('{app}\data')) or FileExists(ExpandConstant('{app}\AriaPlus.exe'))) then
    Result := '请选择单独的安装目录。首次启动时可从便携版导入数据。';
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  P: String;
begin
  if (Step <> usPostUninstall) or UninstallSilent then
    Exit;
  P := ExpandConstant('{localappdata}\AriaPlus\profile\');
  if not DirExists(P) then
    Exit;
  if MsgBox('是否同时删除安装版的设置、任务记录、续传信息和更新缓存？' + #13#10 +
            '选择“否”可在重新安装后继续使用。不会删除下载的文件或便携版数据。',
            mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Exit;
  DeleteFile(P + 'config.json');
  DeleteFile(P + 'meta.json');
  DeleteFile(P + 'last-check');
  DeleteFile(P + 'desktop.lock');
  DeleteFile(P + 'browser.session');
  DeleteFile(P + 'com.stozn.ariaplus.json');
  DeleteFile(P + 'engine_data\aria2.session');
  DeleteFile(P + 'engine_data\aria2.pending');
  DeleteFile(P + 'engine_data\updates\selected.json');
  DeleteFile(P + 'engine_data\updates\failed.json');
  DelTree(P + 'engine_data\updates\aria2c-*.exe', False, True, False);
  DelTree(P + 'packages\AriaPlus-*-Setup.exe', False, True, False);
  RemoveDir(P + 'engine_data\updates');
  RemoveDir(P + 'engine_data');
  RemoveDir(P + 'packages');
  RemoveDir(P);
end;
