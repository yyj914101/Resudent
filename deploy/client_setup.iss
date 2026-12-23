; Resudent 社区综合管理系统 — 局域网客户端安装脚本（Inno Setup 6 · Patch 193A / 220）
; 仅安装在普通办公/窗口电脑（主机1与主机2无需安装客户端）
; Patch 220 特性：
;   1. 切换为 --onedir 目录分发 + lzma2/fast 非固实压缩，客户端冷启动秒开
;   2. 安装流程与安装窗口对齐服务端（现代向导、校验、旧目录/任务继承、交互与静默覆盖升级）
;   3. 旧版 --onefile 升级 --onedir 防占用：仅清理 {app} 目录内客户端进程树，并等待文件锁释放
;   4. 覆盖升级自动回填并保留现有 client_config.ini 与 device_credential.json

#define MyClientName "社区综合管理系统客户端"
#ifndef MyAppVersion
#define MyAppVersion "2.45.15"
#endif
#define MyClientExe "ShuCunClient.exe"

[Setup]
; 必须保持原 AppId 与 PrivilegesRequired=lowest，确保覆盖升级精准命中旧版 HKCU 安装记录。
AppId={{9E3A4C10-5B21-48F7-A211-8892C7A1F402}
AppName={#MyClientName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription=社区综合管理系统客户端安装程序
VersionInfoProductName=社区综合管理系统客户端
DefaultDirName={autopf}\ShucunManagementClient
UsePreviousAppDir=yes
DefaultGroupName={#MyClientName}
UsePreviousGroup=yes
UsePreviousTasks=yes
OutputDir=..\dist\installers
OutputBaseFilename=社区综合管理系统客户端_Setup_V{#MyAppVersion}
Compression=lzma2/fast
SolidCompression=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no
WizardStyle=modern
SetupIconFile=..\static\client_icon.ico
UninstallDisplayIcon={app}\{#MyClientExe}

[Languages]
; Inno Setup 6 官方安装包不带简体中文；语言文件随仓库携带，避免每台打包机手工拷贝。
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "..\dist\ShucunClient\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 覆盖升级清理旧版「村务综合管理系统客户端」桌面与开始菜单快捷方式，避免出现双图标
Type: files; Name: "{autodesktop}\村务综合管理系统客户端.lnk"
Type: files; Name: "{userdesktop}\村务综合管理系统客户端.lnk"
Type: filesandordirs; Name: "{userprograms}\村务综合管理系统客户端"
Type: filesandordirs; Name: "{commonprograms}\村务综合管理系统客户端"

[Icons]
Name: "{group}\{#MyClientName}"; Filename: "{app}\{#MyClientExe}"
Name: "{autodesktop}\{#MyClientName}"; Filename: "{app}\{#MyClientExe}"; Tasks: desktopicon

[Code]
var
  ServerIpPage: TInputQueryWizardPage;
  ServerIpPrefilledFromExisting: Boolean;

function PsSingleQuote(const Value: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to Length(Value) do
  begin
    if Value[I] = '''' then
      Result := Result + ''''''
    else
      Result := Result + Value[I];
  end;
end;

procedure StopClientProcesses();
var
  ResultCode: Integer;
  DirPrefix, TargetExe, Script, Command: String;
begin
  // 仅结束 {app} 目录前缀匹配的客户端进程树（含旧版 --onefile 进程与 WebView2 子进程），
  // 不按镜像名全局结束其他目录中的同名程序。
  DirPrefix := RemoveBackslashUnlessRoot(ExpandConstant('{app}')) + '\';
  TargetExe := DirPrefix + '{#MyClientExe}';
  Script :=
    '$prefix = ''' + PsSingleQuote(DirPrefix) + '''; ' +
    'Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.ExecutablePath -and ' +
    '$_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } | ' +
    'ForEach-Object { & taskkill.exe /F /T /PID $_.ProcessId | Out-Null }; ' +
    '$exe = ''' + PsSingleQuote(TargetExe) + '''; ' +
    'if (Test-Path -LiteralPath $exe) { ' +
    '  for ($i = 0; $i -lt 20; $i++) { ' +
    '    try { $fs = [System.IO.File]::Open($exe, ''Open'', ''ReadWrite'', ''None''); $fs.Close(); break } ' +
    '    catch { Start-Sleep -Milliseconds 250 } ' +
    '  } ' +
    '}';
  Command := '-NoProfile -NonInteractive -Command "' + Script + '"';
  Exec('powershell.exe', Command, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure InitializeWizard();
begin
  ServerIpPrefilledFromExisting := False;
  ServerIpPage := CreateInputQueryPage(
    wpSelectDir,
    '预配置服务器地址',
    '设置办公楼主用机与服务大厅备用机固定 IP',
    '日常优先连接主服务器；若主服务器未开机，客户端将自动切换至备用服务器。覆盖升级时将自动回填现有配置。'
  );
  ServerIpPage.Add('主服务器 IP（办公楼主机1）：', False);
  ServerIpPage.Add('备用服务器 IP（服务大厅主机2）：', False);
  ServerIpPage.Add('端口：', False);
  ServerIpPage.Values[0] := '192.168.1.100';
  ServerIpPage.Values[1] := '192.168.1.101';
  ServerIpPage.Values[2] := '5000';
end;

procedure CurPageChanged(CurPageID: Integer);
var
  CfgPath, ExistingHost, ExistingBackup, ExistingPort: String;
begin
  if (CurPageID = ServerIpPage.ID) and (not ServerIpPrefilledFromExisting) then
  begin
    ServerIpPrefilledFromExisting := True;
    CfgPath := ExpandConstant('{localappdata}\ShucunManagementClient\client_config.ini');
    if FileExists(CfgPath) then
    begin
      ExistingHost := Trim(GetIniString('client', 'host', '', CfgPath));
      ExistingBackup := Trim(GetIniString('client', 'backup_host', '', CfgPath));
      ExistingPort := Trim(GetIniString('client', 'port', '', CfgPath));
      if ExistingHost <> '' then
        ServerIpPage.Values[0] := ExistingHost;
      if ExistingBackup <> '' then
        ServerIpPage.Values[1] := ExistingBackup;
      if ExistingPort <> '' then
        ServerIpPage.Values[2] := ExistingPort;
    end;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  HostVal, PortStr: String;
  PortNum: Integer;
begin
  Result := True;
  if CurPageID = ServerIpPage.ID then
  begin
    HostVal := Trim(ServerIpPage.Values[0]);
    if HostVal = '' then
    begin
      MsgBox('请输入主服务器 IP 地址（例如 192.168.1.100）。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    PortStr := Trim(ServerIpPage.Values[2]);
    PortNum := StrToIntDef(PortStr, -1);
    if (PortNum < 1) or (PortNum > 65535) then
    begin
      MsgBox('请输入有效的端口号（1 ~ 65535，默认 5000）。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ClientDir, CfgPath, Content, HostVal, BackupVal, PortVal: String;
begin
  // 覆盖升级写入文件前先释放安装目录内旧客户端及文件句柄。
  if CurStep = ssInstall then
  begin
    StopClientProcesses();
  end;

  if CurStep = ssPostInstall then
  begin
    ClientDir := ExpandConstant('{localappdata}\ShucunManagementClient');
    ForceDirectories(ClientDir);
    CfgPath := ClientDir + '\client_config.ini';
    // 静默覆盖升级严禁覆盖已有 client_config.ini；仅首次安装时写入默认值。
    if WizardSilent() and FileExists(CfgPath) then
      Exit;

    HostVal := Trim(ServerIpPage.Values[0]);
    BackupVal := Trim(ServerIpPage.Values[1]);
    PortVal := Trim(ServerIpPage.Values[2]);
    if HostVal = '' then
      HostVal := '192.168.1.100';
    if PortVal = '' then
      PortVal := '5000';

    if not FileExists(CfgPath) then
    begin
      Content :=
        '[client]' + #13#10 +
        'host = ' + HostVal + #13#10 +
        'backup_host = ' + BackupVal + #13#10 +
        'port = ' + PortVal + #13#10;
      SaveStringToFile(CfgPath, Content, False);
    end
    else
    begin
      // 交互式覆盖升级：写回向导确认后的地址，其余配置与 device_credential.json 保留。
      SetIniString('client', 'host', HostVal, CfgPath);
      SetIniString('client', 'backup_host', BackupVal, CfgPath);
      SetIniString('client', 'port', PortVal, CfgPath);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  // 卸载前同样只清理当前安装目录内的客户端进程树，避免全局按进程名误杀。
  if CurUninstallStep = usUninstall then
    StopClientProcesses();
end;

[Run]
Filename: "{app}\{#MyClientExe}"; Description: "立即启动{#MyClientName}"; Flags: nowait postinstall skipifsilent
