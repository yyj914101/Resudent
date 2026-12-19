; Resudent 村务综合管理系统 — 局域网客户端安装脚本（Inno Setup 6 · Patch 193A）
; 仅安装在普通办公/窗口电脑（主机1与主机2无需安装客户端）

#define MyClientName "村务综合管理系统客户端"
#ifndef MyAppVersion
#define MyAppVersion "2.45.5"
#endif
#define MyClientExe "ShuCunClient.exe"

[Setup]
AppId={{9E3A4C10-5B21-48F7-A211-8892C7A1F402}
AppName={#MyClientName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductTextVersion={#MyAppVersion}
VersionInfoDescription=村务综合管理系统客户端安装程序
VersionInfoProductName=村务综合管理系统客户端
DefaultDirName={autopf}\ShucunManagementClient
DefaultGroupName={#MyClientName}
OutputDir=..\dist\installers
OutputBaseFilename=村务系统客户端_Setup_V{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern
SetupIconFile=..\static\client_icon.ico
UninstallDisplayIcon={app}\{#MyClientExe}

[Languages]
; Inno Setup 6 官方安装包不带简体中文；语言文件随仓库携带，避免每台打包机手工拷贝。
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "..\dist\{#MyClientExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyClientName}"; Filename: "{app}\{#MyClientExe}"
Name: "{autodesktop}\{#MyClientName}"; Filename: "{app}\{#MyClientExe}"; Tasks: desktopicon

[Code]
var
  ServerIpPage: TInputQueryWizardPage;

procedure InitializeWizard();
begin
  ServerIpPage := CreateInputQueryPage(
    wpSelectDir,
    '预配置服务器地址',
    '设置办公楼主用机与服务大厅备用机固定 IP',
    '日常优先连接主服务器；若主服务器未开机，客户端将自动切换至备用服务器。'
  );
  ServerIpPage.Add('主服务器 IP（办公楼主机1）：', False);
  ServerIpPage.Add('备用服务器 IP（服务大厅主机2）：', False);
  ServerIpPage.Add('端口：', False);
  ServerIpPage.Values[0] := '192.168.1.100';
  ServerIpPage.Values[1] := '192.168.1.101';
  ServerIpPage.Values[2] := '5000';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ClientDir, CfgPath, Content: String;
begin
  if CurStep = ssPostInstall then
  begin
    ClientDir := ExpandConstant('{localappdata}\ShucunManagementClient');
    ForceDirectories(ClientDir);
    CfgPath := ClientDir + '\client_config.ini';
    if not FileExists(CfgPath) then
    begin
      Content :=
        '[client]' + #13#10 +
        'host = ' + Trim(ServerIpPage.Values[0]) + #13#10 +
        'backup_host = ' + Trim(ServerIpPage.Values[1]) + #13#10 +
        'port = ' + Trim(ServerIpPage.Values[2]) + #13#10;
      SaveStringToFile(CfgPath, Content, False);
    end;
  end;
end;

[Run]
Filename: "{app}\{#MyClientExe}"; Description: "立即启动{#MyClientName}"; Flags: nowait postinstall skipifsilent
