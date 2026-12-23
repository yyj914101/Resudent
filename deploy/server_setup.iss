; Resudent 社区综合管理系统 — 服务端安装脚本（Inno Setup 6 · Patch 193A / 204 / 208）
; 特性：
;   1. 共享运行库 --onedir（体积最小、启动秒开）
;   2. 安装向导自动探测首个非 C 盘固定分区，单分区电脑回退到 %PROGRAMDATA%\ShucunManagement
;   3. 安装向导可选「办公楼主用机(主机1) / 服务大厅备用机(主机2) / 单机部署」并写 <DataDir>\sync_config.ini
;   4. 主机1/单机：ShuCunManagementService 设开机自启(auto)；主机2：设手动(manual)彻底防双写
;   5. 主机1/主机2：ShuCunSyncAgent(5001) 均设开机自启(auto)，防火墙 5001 仅放行对端固定 IP
;   6. config.ini 使用 onlyifdoesntexist，覆盖升级不丢用户配置；卸载自动清服务与防火墙

#define MyAppName "社区综合管理系统"
#ifndef MyAppVersion
#define MyAppVersion "2.45.15"
#endif
#define MyAppExeName "ShuCunDesktop.exe"

[Setup]
AppId={{7B6F1E2A-4F8C-4D32-9C21-5192A3F8E901}
AppName={#MyAppName}（服务端）
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription=社区综合管理系统（服务端）安装程序
VersionInfoProductName=社区综合管理系统（服务端）
DefaultDirName={autopf}\ShucunManagement
DefaultGroupName={#MyAppName}
OutputDir=..\dist\installers
OutputBaseFilename=社区综合管理系统服务端_Setup_V{#MyAppVersion}
Compression=lzma2/fast
SolidCompression=no
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
SetupIconFile=..\static\favicon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
; Inno Setup 6 官方安装包不带简体中文；语言文件随仓库携带，避免每台打包机手工拷贝。
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式（双击直接进入系统，无需另装客户端）"; GroupDescription: "附加任务:"
Name: "firewall"; Description: "自动配置 Windows 防火墙（放行内网 5000 业务端口与 5001 同步端口）"; GroupDescription: "网络配置:"
Name: "verifyadmin"; Description: "「双机部署一键核验」快捷方式以管理员身份运行（推荐）"; GroupDescription: "运维工具:"

[Files]
Source: "..\dist\ShucunServer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "config.ini.default"; DestDir: "{app}"; DestName: "config.ini"; Flags: onlyifdoesntexist
Source: "verify_server_deploy.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "uninstall_server_services.bat"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; 覆盖升级清理旧版「村务综合管理系统」桌面与开始菜单快捷方式，避免出现双图标
Type: files; Name: "{autodesktop}\村务综合管理系统.lnk"
Type: files; Name: "{commonprograms}\村务综合管理系统\村务综合管理系统.lnk"
Type: filesandordirs; Name: "{commonprograms}\村务综合管理系统"
Type: filesandordirs; Name: "{userprograms}\村务综合管理系统"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{group}\双机部署一键核验"; Filename: "{app}\verify_server_deploy.bat"; Tasks: verifyadmin
Name: "{group}\服务端残留诊断与安全卸载"; Filename: "{app}\uninstall_server_services.bat"; Tasks: verifyadmin

[Code]
const
  DRIVE_FIXED = 3;

var
  DataDirPage: TInputDirWizardPage;
  RolePage: TInputOptionWizardPage;
  SyncPage: TInputQueryWizardPage;
  DataDirPrefilledFromExisting: Boolean;
  UpgradeAttemptId, UpgradeTargetVersion, UpgradeDataDir,
    UpgradeLogPath, UpgradeResultPath, UpgradeProgressPath: String;
  UpgradeTracking, UpgradeCompleted, UpgradePreBizRunning,
    UpgradePreSyncRunning: Boolean;

function DetectDefaultDataDir(): String; forward;

function JsonBool(Value: Boolean): String;
begin
  if Value then Result := 'true' else Result := 'false';
end;

function HexDigit(Value: Integer): Char;
begin
  if Value < 10 then
    Result := Chr(Ord('0') + Value)
  else
    Result := Chr(Ord('A') + Value - 10);
end;

function Hex4(Value: Integer): String;
begin
  Result :=
    HexDigit((Value div 4096) mod 16) +
    HexDigit((Value div 256) mod 16) +
    HexDigit((Value div 16) mod 16) +
    HexDigit(Value mod 16);
end;

function JsonEscape(const Value: String): String;
var
  I, Code: Integer;
  Ch: Char;
begin
  Result := '';
  for I := 1 to Length(Value) do
  begin
    Ch := Value[I];
    Code := Ord(Ch);
    if Ch = '"' then
      Result := Result + '\"'
    else if Ch = '\' then
      Result := Result + '\\'
    else if Code < 32 then
      Result := Result + ' '
    else if Code > 126 then
      Result := Result + '\u' + Hex4(Code)
    else
      Result := Result + Ch;
  end;
end;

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

function IsNamedServiceRunning(const ServiceName: String): Boolean;
var
  ResultCode: Integer;
  Command: String;
begin
  Command :=
    '-NoProfile -NonInteractive -Command "try{' +
    'if((Get-Service -Name ''' + ServiceName + ''' -ErrorAction Stop).Status -eq ''Running''){exit 0}' +
    '}catch{};exit 1"';
  Exec('powershell.exe', Command, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := (ResultCode = 0);
end;

procedure StopInstallDirProcesses();
var
  ResultCode: Integer;
  DirPrefix, Script, Command: String;
begin
  DirPrefix := RemoveBackslashUnlessRoot(ExpandConstant('{app}')) + '\';
  Script :=
    'Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.ExecutablePath -and ' +
    '$_.ExecutablePath.StartsWith(''' + PsSingleQuote(DirPrefix) + ''', ' +
    '[StringComparison]::OrdinalIgnoreCase) } | ' +
    'ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }';
  Command := '-NoProfile -NonInteractive -Command "' + Script + '"';
  Exec('powershell.exe', Command, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CaptureUpgradeContext();
begin
  UpgradeAttemptId := Trim(ExpandConstant('{param:ATTEMPTID|}'));
  UpgradeTargetVersion := Trim(ExpandConstant('{param:TARGETVER|}'));
  UpgradeTracking := (UpgradeAttemptId <> '');
  UpgradeCompleted := False;
  if not UpgradeTracking then
    Exit;

  UpgradePreSyncRunning := IsNamedServiceRunning('ShuCunSyncAgent');
  UpgradePreBizRunning := IsNamedServiceRunning('ShuCunManagementService');
  UpgradeDataDir := Trim(GetIniString('server', 'data_dir', '',
    ExpandConstant('{app}\config.ini')));
  if UpgradeDataDir = '' then
    UpgradeDataDir := DetectDefaultDataDir();
  UpgradeDataDir := RemoveBackslashUnlessRoot(UpgradeDataDir);
  ForceDirectories(UpgradeDataDir + '\logs');
  UpgradeLogPath := UpgradeDataDir + '\logs\update_install.log';
  UpgradeResultPath := UpgradeDataDir + '\logs\update_last_result.json';
  UpgradeProgressPath := UpgradeDataDir + '\logs\update_progress.json';
end;

procedure WriteUpgradeProgress(const Stage: String; Percent: Integer;
  const Message: String; ExitCodeValue: Integer; IncludeExitCode: Boolean);
var
  DataJson, ExitPart: String;
begin
  if not UpgradeTracking then
    Exit;
  if IncludeExitCode then
    ExitPart := ',"exit_code":' + IntToStr(ExitCodeValue)
  else
    ExitPart := '';
  DataJson :=
    '{' +
    '"schema_version":2,' +
    '"attempt_id":"' + JsonEscape(UpgradeAttemptId) + '",' +
    '"stage":"' + JsonEscape(Stage) + '",' +
    '"percent":' + IntToStr(Percent) + ',' +
    '"target_version":"' + JsonEscape(UpgradeTargetVersion) + '",' +
    '"log_path":"' + JsonEscape(UpgradeLogPath) + '",' +
    '"message":"' + JsonEscape(Message) + '"' +
    ExitPart + ',' +
    '"updated_at":"' + GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + '"' +
    '}';
  SaveStringToFile(UpgradeProgressPath, DataJson, False);
end;

procedure WriteUpgradeResult(Success: Boolean);
var
  DataJson, StatusText: String;
  ExitCodeValue: Integer;
begin
  if not UpgradeTracking then
    Exit;
  if Success then
  begin
    StatusText := 'succeeded';
    ExitCodeValue := 0;
  end
  else
  begin
    StatusText := 'failed';
    ExitCodeValue := 1;
  end;
  DataJson :=
    '{' +
    '"schema_version":2,' +
    '"attempt_id":"' + JsonEscape(UpgradeAttemptId) + '",' +
    '"target_version":"' + JsonEscape(UpgradeTargetVersion) + '",' +
    '"source":"inno-uac",' +
    '"install_dir":"' + JsonEscape(ExpandConstant('{app}')) + '",' +
    '"log_path":"' + JsonEscape(UpgradeLogPath) + '",' +
    '"exit_code":' + IntToStr(ExitCodeValue) + ',' +
    '"succeeded":' + JsonBool(Success) + ',' +
    '"status":"' + StatusText + '",' +
    '"biz_was_running":' + JsonBool(UpgradePreBizRunning) + ',' +
    '"sync_was_running":' + JsonBool(UpgradePreSyncRunning) + ',' +
    '"recovery_attempted":' + JsonBool((not Success) and
      (UpgradePreBizRunning or UpgradePreSyncRunning)) + ',' +
    '"recovered_services":[],' +
    '"finished_at":"' + GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + '"' +
    '}';
  SaveStringToFile(UpgradeResultPath, DataJson, False);
end;

function GetDriveTypeW(lpRootPathName: String): UINT;
  external 'GetDriveTypeW@kernel32.dll stdcall';

function DetectDefaultDataDir(): String;
var
  DriveCode: Integer;
  Root: String;
  FreeMB, TotalMB: Cardinal;
begin
  // D..Z：只选固定本地磁盘；写入探针由服务首次启动完成，安装器先按空间筛选。
  for DriveCode := Ord('D') to Ord('Z') do
  begin
    Root := Chr(DriveCode) + ':\';
    if (GetDriveTypeW(Root) = DRIVE_FIXED) and DirExists(Root) then
    begin
      if GetSpaceOnDisk(Root, True, FreeMB, TotalMB) and (FreeMB >= 200) then
      begin
        Result := Root + 'ShucunManagementData';
        Exit;
      end;
    end;
  end;
  Result := ExpandConstant('{commonappdata}\ShucunManagement');
end;

procedure InitializeWizard();
begin
  DataDirPrefilledFromExisting := False;
  UpgradeTracking := False;
  UpgradeCompleted := False;

  DataDirPage := CreateInputDirPage(
    wpSelectDir,
    '选择业务数据存放根目录',
    '建议把数据库、附件和备份放在非 C 盘，重装系统时不会丢失业务数据',
    '默认自动选择首个可用非 C 盘固定分区；只有 C 盘的电脑自动回退到 C:\ProgramData\ShucunManagement。升级旧版本时，服务首次启动会把原 C 盘数据接续复制到新目录，旧目录保留不删。',
    False,
    ''
  );
  DataDirPage.Add('业务数据根目录（数据库、附件、密钥与双机配置均存放在此）：');
  DataDirPage.Values[0] := DetectDefaultDataDir();

  RolePage := CreateInputOptionPage(
    DataDirPage.ID,
    '选择本机部署角色',
    '请根据当前电脑所在办公区域选择角色（安装后桌面将生成唯一入口图标）',
    '提示：主机1与主机2均直接使用桌面图标办公，无需额外安装客户端。',
    True, False
  );
  RolePage.Add('办公楼主用机（主机1 · 默认固定 IP：192.168.1.100 · 开机自启业务与同步）');
  RolePage.Add('服务大厅备用机（主机2 · 默认固定 IP：192.168.1.101 · 仅开机自启同步防双写）');
  RolePage.Add('单机部署（仅本机使用，不启用双机同步）');
  RolePage.SelectedValueIndex := 0;

  SyncPage := CreateInputQueryPage(
    RolePage.ID,
    '配置双机热备参数',
    '确认对端主机固定 IP 与同步密钥（每 15 分钟自动增量热备）',
    '主机1与主机2必须填写相同的内部同步密钥；单机部署可直接下一步。'
  );
  SyncPage.Add('对端主机固定 IP（主机1填 192.168.1.101，主机2填 192.168.1.100）：', False);
  SyncPage.Add('内部同步密钥（两台主机保持一致）：', False);
  SyncPage.Values[0] := '192.168.1.101';
  SyncPage.Values[1] := 'ShucunSync2026';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if (PageID = SyncPage.ID) and (RolePage.SelectedValueIndex = 2) then
    Result := True;
end;

function IsLocalMachineIp(const Ip: String): Boolean;
var
  Cmd: String;
  ResultCode: Integer;
begin
  Result := False;
  if Ip = '' then Exit;
  if (Lowercase(Ip) = 'localhost') or (Ip = '127.0.0.1') or (Ip = '0.0.0.0') then
  begin
    Result := True;
    Exit;
  end;
  Cmd := '-NoProfile -Command "if ((Get-NetIPAddress -AddressFamily IPv4).IPAddress -contains ''' + Ip + ''') { exit 1 } else { exit 0 }"';
  if Exec('powershell.exe', Cmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := (ResultCode = 1);
end;

function IsValidIPv4(const Ip: String): Boolean;
var
  I, DotCount, Octet: Integer;
  Part: String;
begin
  Result := False;
  if Ip = '' then Exit;
  DotCount := 0;
  Part := '';
  for I := 1 to Length(Ip) do
  begin
    if Ip[I] = '.' then
    begin
      if (Part = '') or (Length(Part) > 3) then Exit;
      Octet := StrToIntDef(Part, -1);
      if (Octet < 0) or (Octet > 255) then Exit;
      Inc(DotCount);
      Part := '';
    end
    else if (Ip[I] >= '0') and (Ip[I] <= '9') then
      Part := Part + Ip[I]
    else
      Exit;
  end;
  if (Part = '') or (Length(Part) > 3) then Exit;
  Octet := StrToIntDef(Part, -1);
  if (Octet < 0) or (Octet > 255) then Exit;
  Result := (DotCount = 3);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  DataDir, PeerIp, SyncTok: String;
begin
  Result := True;
  if CurPageID = DataDirPage.ID then
  begin
    DataDir := RemoveBackslashUnlessRoot(Trim(DataDirPage.Values[0]));
    if DataDir = '' then
    begin
      MsgBox('请指定有效的业务数据存放目录。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    // 不允许把业务数据直接散落到磁盘根目录。
    if (Length(DataDir) = 3) and (Copy(DataDir, 2, 2) = ':\') then
    begin
      MsgBox('请选择磁盘下的具体文件夹，不能直接使用磁盘根目录。', mbError, MB_OK);
      Result := False;
    end;
  end
  else if (CurPageID = SyncPage.ID) and (RolePage.SelectedValueIndex <> 2) then
  begin
    PeerIp := Trim(SyncPage.Values[0]);
    SyncTok := Trim(SyncPage.Values[1]);
    if PeerIp = '' then
    begin
      MsgBox('双机部署必须填写对端主机固定 IP（主机1填 192.168.1.101，主机2填 192.168.1.100）。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if not IsValidIPv4(PeerIp) then
    begin
      MsgBox('对端主机 IP 必须是标准 IPv4 地址（例如 192.168.1.100），不能填写域名或其它文本。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if IsLocalMachineIp(PeerIp) then
    begin
      MsgBox('对端主机 IP（' + PeerIp + '）与本机当前 IP 相同！请填写另一台主机的固定 IP，不能填本机自己。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if Length(SyncTok) < 8 then
    begin
      MsgBox('内部同步密钥长度不能少于 8 位，且主机1与主机2必须保持一致。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  AppCfgPath, ExistingDataDir: String;
begin
  if (CurPageID = DataDirPage.ID) and (not DataDirPrefilledFromExisting) then
  begin
    DataDirPrefilledFromExisting := True;
    AppCfgPath := ExpandConstant('{app}\config.ini');
    if FileExists(AppCfgPath) then
    begin
      ExistingDataDir := Trim(GetIniString('server', 'data_dir', '', AppCfgPath));
      if ExistingDataDir <> '' then
        DataDirPage.Values[0] := ExistingDataDir;
    end;
  end;

  if CurPageID = SyncPage.ID then
  begin
    if RolePage.SelectedValueIndex = 0 then
      SyncPage.Values[0] := '192.168.1.101'
    else if RolePage.SelectedValueIndex = 1 then
      SyncPage.Values[0] := '192.168.1.100';
  end;
end;

function GetSelectedRole(): String;
begin
  if RolePage.SelectedValueIndex = 0 then Result := 'primary'
  else if RolePage.SelectedValueIndex = 1 then Result := 'standby'
  else Result := 'standalone';
end;

function GetPeerIp(): String;
begin
  if RolePage.SelectedValueIndex = 2 then Result := ''
  else Result := Trim(SyncPage.Values[0]);
end;

function GetSyncToken(): String;
begin
  Result := Trim(SyncPage.Values[1]);
end;

function IsStandbyRole(): Boolean;
begin
  Result := (RolePage.SelectedValueIndex = 1);
end;

function IsDualRole(): Boolean;
begin
  Result := (RolePage.SelectedValueIndex = 0) or (RolePage.SelectedValueIndex = 1);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  AppCfgPath, LegacyDataDir, ExistingSyncPath, DataDir, CfgPath, Content,
    ExistingRole, ExistingPeer, PeerIpEffective, ServiceStart: String;
  IsStandbyEffective, IsDualEffective: Boolean;
  ResultCode: Integer;
begin
  // Patch 196/216：覆盖升级前先停止服务并释放桌面端/控制台残留进程对 {app}\_internal\ 的句柄锁
  if CurStep = ssInstall then
  begin
    CaptureUpgradeContext();
    // Patch 217：非管理员 UAC 安装前先写入 stopping 并留出界面接管时间。
    if UpgradeTracking then
    begin
      WriteUpgradeProgress('stopping', 20, '正在关闭旧版程序与后台服务…', 0, False);
      Sleep(2000);
    end;
    Exec('net.exe', 'stop ShuCunSyncAgent /y', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec('net.exe', 'stop ShuCunManagementService /y', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    StopInstallDirProcesses();
    Sleep(1500);
    if UpgradeTracking then
      WriteUpgradeProgress('installing', 45, '正在安装新版本，请勿关闭电脑…', 0, False);
  end;

  if CurStep = ssPostInstall then
  begin
    AppCfgPath := ExpandConstant('{app}\config.ini');
    LegacyDataDir := ExpandConstant('{commonappdata}\ShucunManagement');

    // Patch 204：先确定数据根目录，再写回安装目录 config.ini。
    // 静默升级若旧配置没有 data_dir，也优先迁往新盘；只有单分区回退路径会与旧目录相同。
    if WizardSilent() then
    begin
      DataDir := Trim(GetIniString('server', 'data_dir', '', AppCfgPath));
      if DataDir = '' then
        DataDir := DetectDefaultDataDir();
    end
    else
    begin
      DataDir := RemoveBackslashUnlessRoot(Trim(DataDirPage.Values[0]));
      if DataDir = '' then
        DataDir := DetectDefaultDataDir();
    end;
    DataDir := RemoveBackslashUnlessRoot(DataDir);

    SetIniString('server', 'data_dir', DataDir, AppCfgPath);
    ForceDirectories(DataDir);
    CfgPath := DataDir + '\sync_config.ini';

    // 静默升级优先保留目标目录配置；迁移到新盘时回读旧 ProgramData 角色/IP。
    ExistingSyncPath := CfgPath;
    if WizardSilent() and (not FileExists(ExistingSyncPath)) then
      ExistingSyncPath := LegacyDataDir + '\sync_config.ini';

    // Patch 196/204：静默升级严禁覆盖原主机角色与对端 IP。
    if WizardSilent() and FileExists(ExistingSyncPath) then
    begin
      ExistingRole := Lowercase(Trim(GetIniString('sync', 'role', 'standalone', ExistingSyncPath)));
      if ExistingRole = 'secondary' then
        ExistingRole := 'standby';
      ExistingPeer := Trim(GetIniString('sync', 'peer_ip', '', ExistingSyncPath));
      Content :=
        '[sync]' + #13#10 +
        'role = ' + ExistingRole + #13#10 +
        'peer_ip = ' + ExistingPeer + #13#10 +
        'sync_port = ' + Trim(GetIniString('sync', 'sync_port', '5001', ExistingSyncPath)) + #13#10 +
        'biz_port = ' + Trim(GetIniString('sync', 'biz_port', '5000', ExistingSyncPath)) + #13#10 +
        'sync_token = ' + Trim(GetIniString('sync', 'sync_token', '', ExistingSyncPath)) + #13#10 +
        'interval_sec = ' + Trim(GetIniString('sync', 'interval_sec', '900', ExistingSyncPath)) + #13#10;
      if ExistingSyncPath <> CfgPath then
        SaveStringToFile(CfgPath, Content, False);
      IsStandbyEffective := (ExistingRole = 'standby');
      IsDualEffective := (ExistingRole = 'primary') or (ExistingRole = 'standby');
      PeerIpEffective := ExistingPeer;
    end
    else
    begin
      Content :=
        '[sync]' + #13#10 +
        'role = ' + GetSelectedRole() + #13#10 +
        'peer_ip = ' + GetPeerIp() + #13#10 +
        'sync_port = 5001' + #13#10 +
        'biz_port = 5000' + #13#10 +
        'sync_token = ' + GetSyncToken() + #13#10 +
        'interval_sec = 900' + #13#10;
      SaveStringToFile(CfgPath, Content, False);
      IsStandbyEffective := IsStandbyRole();
      IsDualEffective := IsDualRole();
      PeerIpEffective := GetPeerIp();
    end;

    // 注册后台业务服务（主机1/单机=auto，主机2=manual防双写）
    // Patch 239：优先 sc create/config 直接注册（避免启动完整冻结 EXE）；失败再回退 --startup install
    if IsStandbyEffective then
      ServiceStart := 'demand'
    else
      ServiceStart := 'auto';
    Exec(ExpandConstant('{sys}\sc.exe'), 'create ShuCunManagementService binPath= "' +
      ExpandConstant('{app}\ShuCunManagementService.exe') + '" start= ' + ServiceStart +
      ' DisplayName= "社区综合管理系统后台服务"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if ResultCode <> 0 then
      Exec(ExpandConstant('{sys}\sc.exe'), 'config ShuCunManagementService binPath= "' +
        ExpandConstant('{app}\ShuCunManagementService.exe') + '" start= ' + ServiceStart,
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if ResultCode <> 0 then
    begin
      if IsStandbyEffective then
        Exec(ExpandConstant('{app}\ShuCunManagementService.exe'), '--startup manual install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode)
      else
        Exec(ExpandConstant('{app}\ShuCunManagementService.exe'), '--startup auto install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    end;
    if ResultCode <> 0 then
    begin
      if WizardSilent() then
        Log('后台业务服务注册返回码异常：' + IntToStr(ResultCode))
      else
        MsgBox('提示：后台业务服务注册返回码异常（' + IntToStr(ResultCode) + '），请在安装完成后运行「双机部署一键核验」排查。', mbInformation, MB_OK);
    end;

    // 覆盖升级时服务内部名保持不变；InstallService 不会刷新既有显示名，须显式更新。
    Exec('sc.exe', 'config ShuCunManagementService DisplayName= "社区综合管理系统后台服务"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec('sc.exe', 'config ShuCunManagementService Description= "社区综合管理系统后台服务（Resudent 本地 B/S 混合桌面服务）"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Exec('sc.exe', 'failure ShuCunManagementService reset= 86400 actions= restart/60000/restart/60000/restart/60000', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

    if not IsStandbyEffective then
      Exec('sc.exe', 'start ShuCunManagementService', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

    // 双机模式下注册并启动 5001 同步服务
    if IsDualEffective then
    begin
      Exec(ExpandConstant('{app}\ShuCunSyncAgent.exe'), '--startup auto install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      if ResultCode <> 0 then
      begin
        if WizardSilent() then
          Log('主备同步服务注册返回码异常：' + IntToStr(ResultCode))
        else
          MsgBox('提示：主备同步服务注册返回码异常（' + IntToStr(ResultCode) + '），请在安装完成后运行「双机部署一键核验」排查。', mbInformation, MB_OK);
      end;
      Exec('sc.exe', 'config ShuCunSyncAgent DisplayName= "社区综合管理系统主备同步服务"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec('sc.exe', 'config ShuCunSyncAgent Description= "社区综合管理系统主备同步服务（Resudent 本地 B/S 混合桌面服务）"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec('sc.exe', 'failure ShuCunSyncAgent reset= 86400 actions= restart/60000/restart/60000/restart/60000', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec('sc.exe', 'start ShuCunSyncAgent', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    end;

    // 防火墙：仅执行用户明确勾选的任务；系统更新静默升级会传入 /MERGETASKS=!firewall
    if WizardIsTaskSelected('firewall') then
    begin
      Exec('netsh.exe', 'advfirewall firewall delete rule name="ShuCunBiz5000"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Exec('netsh.exe', 'advfirewall firewall add rule name="ShuCunBiz5000" dir=in action=allow protocol=TCP localport=5000 profile=private,domain', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      if IsDualEffective and (PeerIpEffective <> '') then
      begin
        Exec('netsh.exe', 'advfirewall firewall delete rule name="ShuCunSync5001"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
        Exec('netsh.exe', 'advfirewall firewall add rule name="ShuCunSync5001" dir=in action=allow protocol=TCP localport=5001 remoteip=' + PeerIpEffective + ' profile=private,domain', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      end;
    end;
    if UpgradeTracking then
    begin
      UpgradeCompleted := True;
      WriteUpgradeProgress('restarting', 90, '安装完成，正在启动新版后台服务…', 0, False);
    end;
  end;
end;

procedure DeinitializeSetup();
var
  ResultCode: Integer;
begin
  if UpgradeTracking and (not UpgradeCompleted) then
  begin
    if UpgradePreSyncRunning then
      Exec('sc.exe', 'start ShuCunSyncAgent', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    if UpgradePreBizRunning then
      Exec('sc.exe', 'start ShuCunManagementService', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    WriteUpgradeProgress('failed', 62, '系统更新未完成', 1, True);
  end;
  if UpgradeTracking then
    WriteUpgradeResult(UpgradeCompleted);
end;

[UninstallRun]
Filename: "sc.exe"; Parameters: "stop ShuCunManagementService"; Flags: runhidden
Filename: "{app}\ShuCunManagementService.exe"; Parameters: "remove"; Flags: runhidden
Filename: "sc.exe"; Parameters: "stop ShuCunSyncAgent"; Flags: runhidden
Filename: "{app}\ShuCunSyncAgent.exe"; Parameters: "remove"; Flags: runhidden
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""ShuCunBiz5000"""; Flags: runhidden
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""ShuCunSync5001"""; Flags: runhidden

[Run]
Filename: "{app}\verify_server_deploy.bat"; Description: "运行双机部署一键核验（推荐，绿灯自动提示退出）"; Flags: shellexec postinstall skipifsilent unchecked
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动{#MyAppName}"; Flags: nowait postinstall skipifsilent unchecked
