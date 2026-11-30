; 超级清单 Windows 安装包（Inno Setup 6）。由 .github/workflows/windows.yml 构建：
;   iscc /DAppVersion=0.3.0 /DSource=..\dist\Xinxiang windows\installer.iss
; 装在当前用户下，不需要管理员权限。数据在 %LOCALAPPDATA%\Xinxiang，卸载时不删。
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Source
  #define Source "..\dist\Xinxiang"
#endif

[Setup]
AppId={{6B0B3C52-6D0E-4E0B-9C1D-7A3E5F2B8A41}
AppName=超级清单
AppVersion={#AppVersion}
AppPublisher=agent-matrix
DefaultDirName={localappdata}\Programs\Xinxiang
DefaultGroupName=超级清单
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Xinxiang-Setup-{#AppVersion}
SetupIconFile={#Source}\xinxiang.ico
UninstallDisplayIcon={app}\xinxiang.ico
UninstallDisplayName=超级清单
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面放一个图标"
Name: "autostart"; Description: "开机自动启动（只进托盘，不弹窗口）"

[InstallDelete]
; 覆盖安装前把旧版本的程序文件清干净（数据不在这里），否则旧版本的文件和版本记录会留下来
Type: filesandordirs; Name: "{app}\python"
; 改名前（心响、小波）的快捷方式
Type: files; Name: "{autoprograms}\小波.lnk"
Type: files; Name: "{autodesktop}\小波.lnk"
Type: files; Name: "{userstartup}\小波.lnk"
Type: files; Name: "{autoprograms}\心响.lnk"
Type: files; Name: "{autodesktop}\心响.lnk"
Type: files; Name: "{userstartup}\心响.lnk"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\超级清单"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -X utf8 -m agent_matrix.winclient"; WorkingDir: "{app}"; IconFilename: "{app}\xinxiang.ico"
Name: "{autodesktop}\超级清单"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -X utf8 -m agent_matrix.winclient"; WorkingDir: "{app}"; IconFilename: "{app}\xinxiang.ico"; Tasks: desktopicon
Name: "{userstartup}\超级清单"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -X utf8 -m agent_matrix.winclient --no-window"; WorkingDir: "{app}"; IconFilename: "{app}\xinxiang.ico"; Tasks: autostart

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-I -X utf8 -m agent_matrix.winclient"; WorkingDir: "{app}"; Description: "现在打开超级清单"; Flags: nowait postinstall skipifsilent; Check: RuntimeReady

[Code]
var
  RuntimeFailed: Boolean;

function RuntimeReady: Boolean;
begin
  Result := not RuntimeFailed;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Code: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    RuntimeFailed := not Exec(ExpandConstant('{app}\python\python.exe'),
      '-I -X utf8 -m agent_matrix.winclient --check-runtime',
      ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
    if Code <> 0 then RuntimeFailed := True;
    if RuntimeFailed then Log('Windows runtime check failed: ' + IntToStr(Code));
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and RuntimeFailed then
  begin
    WizardForm.FinishedHeadingLabel.Caption := '超级清单未通过安装检查';
    WizardForm.FinishedLabel.Caption :=
      '运行组件无法加载。请重新下载 Windows 安装包，覆盖安装。已有清单会保留。';
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if RuntimeFailed then Result := 10 else Result := 0;
end;

// 升级安装前先停掉正在运行的超级清单（只停装在这个目录里的那一份）
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec('powershell.exe', ExpandConstant('-NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like ''{app}\python\*'' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}"'), '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like '{app}\python\*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}"""; Flags: runhidden; RunOnceId: "stop"
