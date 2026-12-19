@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
title Shucun Server Deploy Verification (Patch 214)

set "REPORT=%~dp0shucun_diag_%COMPUTERNAME%.txt"
set "ERR_COUNT=0"
set "FIXABLE_COUNT=0"
set "FIX_FW5000=0"
set "FIX_FW5001=0"
set "FIX_START_BIZ=0"
set "FIX_START_SYNC=0"
set "FIX_STOP_STANDBY_BIZ=0"
set "EMERGENCY_ACTIVE=0"
set "PEER_BIZ_UP=0"
set "FIX_FAILED=0"

echo ============================================================
echo 村务综合管理系统 - 服务端部署一键核验（Patch 214）
echo Host: %COMPUTERNAME%    Time: %DATE% %TIME%
echo ============================================================
echo.

rem ---- 0. 管理员权限前置：自愈需要 netsh/net start，避免执行后仍失败 ----
fltmc >nul 2>&1
if errorlevel 1 (
    color 0E
    echo [红灯][需人工处理] 当前未以管理员身份运行，无法可靠检查/修复防火墙与服务。
    echo       处理指引：关闭本窗口，右键本脚本或开始菜单「双机部署一键核验」选择「以管理员身份运行」。
    pause
    exit /b 1
)
echo [通过] 当前以管理员身份运行
echo.

rem ---- 1. 定位安装目录与数据目录 ----
set "APP_DIR=%~dp0"
if "!APP_DIR:~-1!"=="\" set "APP_DIR=!APP_DIR:~0,-1!"
if not exist "!APP_DIR!\ShuCunDesktop.exe" (
    if exist "C:\Program Files\ShucunManagement\ShuCunDesktop.exe" set "APP_DIR=C:\Program Files\ShucunManagement"
    if exist "D:\ShucunManagement\ShuCunDesktop.exe" set "APP_DIR=D:\ShucunManagement"
)
set "DATA_DIR="
if exist "!APP_DIR!\config.ini" (
    for /f "usebackq tokens=1,* delims==" %%A in ("!APP_DIR!\config.ini") do (
        set "K=%%A"
        set "V=%%B"
        set "K=!K: =!"
        set "V=!V: =!"
        if /i "!K!"=="data_dir" set "DATA_DIR=!V!"
    )
)
if "!DATA_DIR!"=="" (
    if exist "D:\ShucunManagementData" (
        set "DATA_DIR=D:\ShucunManagementData"
    ) else (
        set "DATA_DIR=%PROGRAMDATA%\ShucunManagement"
    )
)

rem ---- 2. 读取 sync_config.ini（Patch 214 热修复：纯 cmd 解析并去除键值空格，避免 PowerShell 环境差异） ----
set "SYNC_CFG=!DATA_DIR!\sync_config.ini"
set "ROLE="
set "PEER_IP="
set "SYNC_PORT=5001"
set "BIZ_PORT=5000"
set "SYNC_TOKEN="
if exist "!SYNC_CFG!" (
    for /f "usebackq tokens=1,* delims==" %%A in ("!SYNC_CFG!") do (
        set "K=%%A"
        set "V=%%B"
        set "K=!K: =!"
        set "V=!V: =!"
        if /i "!K!"=="role" set "ROLE=!V!"
        if /i "!K!"=="peer_ip" set "PEER_IP=!V!"
        if /i "!K!"=="sync_port" set "SYNC_PORT=!V!"
        if /i "!K!"=="biz_port" set "BIZ_PORT=!V!"
        if /i "!K!"=="sync_token" set "SYNC_TOKEN=!V!"
    )
)
if /i "!ROLE!"=="secondary" set "ROLE=standby"
set "SYNC_SVC_EXISTS=0"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "if(Get-Service -Name 'ShuCunSyncAgent' -ErrorAction SilentlyContinue){'1'}else{'0'}"`) do set "SYNC_SVC_EXISTS=%%S"
if "!ROLE!"=="" (
    if exist "!SYNC_CFG!" (
        set "ROLE=UNKNOWN"
    ) else if "!SYNC_SVC_EXISTS!"=="1" (
        set "ROLE=UNKNOWN"
    ) else (
        set "ROLE=standalone"
    )
)
if /i not "!ROLE!"=="primary" if /i not "!ROLE!"=="standby" if /i not "!ROLE!"=="standalone" set "ROLE=UNKNOWN"

echo [信息] 安装目录: !APP_DIR!
echo [信息] 数据目录: !DATA_DIR!
echo [信息] 当前角色: !ROLE!    对端IP: !PEER_IP!
echo.

rem ---- 3. 检查网络配置文件（Public 仅告警不自动改） ----
set "HAS_PUBLIC=0"
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Public' }).Count"`) do set "HAS_PUBLIC=%%P"
if not "!HAS_PUBLIC!"=="0" (
    echo [红灯][需人工处理] 检测到网络配置为 Public（公用网络），Windows 防火墙可能拦截 5000/5001。
    echo       处理指引：打开「Windows 设置 - 网络和 Internet - 以太网/WLAN」，将网络改为「专用网络」。
    set /a ERR_COUNT+=1
) else (
    echo [通过] 网络配置文件正常（非公用网络）
)

rem ---- 4. 检查双机配置防呆（peer_ip 与 sync_token 仅告警不擅改） ----
set "IS_DUAL=0"
if /i "!ROLE!"=="primary" set "IS_DUAL=1"
if /i "!ROLE!"=="standby" set "IS_DUAL=1"

if "!IS_DUAL!"=="1" (
    if "!PEER_IP!"=="" (
        echo [红灯][需人工处理] sync_config.ini 未配置 peer_ip。
        set /a ERR_COUNT+=1
    ) else (
        set "SELF_MATCH=0"
        for /f "usebackq delims=" %%M in (`powershell -NoProfile -Command "if ((Get-NetIPAddress -AddressFamily IPv4).IPAddress -contains '!PEER_IP!') { '1' } else { '0' }"`) do set "SELF_MATCH=%%M"
        if "!SELF_MATCH!"=="1" (
            echo [红灯][需人工处理] peer_ip（!PEER_IP!）误填成了本机 IP！请修改 !SYNC_CFG! 为另一台主机固定 IP。
            set /a ERR_COUNT+=1
        ) else (
            echo [通过] peer_ip（!PEER_IP!）未与本机 IP 冲突
        )
    )

    set "TOK_LEN=0"
    for /f "usebackq delims=" %%L in (`powershell -NoProfile -Command "('!SYNC_TOKEN!').Length"`) do set "TOK_LEN=%%L"
    if !TOK_LEN! LSS 8 (
        echo [红灯][需人工处理] sync_token 长度不足 8 位（当前 !TOK_LEN! 位），请在双机 sync_config.ini 保持一致且 ^>= 8 位。
        set /a ERR_COUNT+=1
    ) else (
        echo [通过] sync_token 长度合规（!TOK_LEN! 位，请确保与对端主机一致）
    )
)

rem ---- 5. 检查 Windows 服务状态 ----
set "BIZ_STATE=MISSING"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "$s=Get-Service -Name 'ShuCunManagementService' -ErrorAction SilentlyContinue; if($s){$s.Status}else{'MISSING'}"`) do set "BIZ_STATE=%%S"

set "SYNC_STATE=MISSING"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "$s=Get-Service -Name 'ShuCunSyncAgent' -ErrorAction SilentlyContinue; if($s){$s.Status}else{'MISSING'}"`) do set "SYNC_STATE=%%S"

if /i "!ROLE!"=="UNKNOWN" (
    echo [红灯][需人工处理] 无法从 !SYNC_CFG! 识别有效节点角色（primary/standby/standalone），已禁止自动启停业务服务！
    echo       处理指引：请检查 !SYNC_CFG! 的 [sync] role 配置或重新运行服务端安装包后再核验。
    set /a ERR_COUNT+=1
) else if /i "!BIZ_STATE!"=="MISSING" (
    echo [红灯][需人工处理] 业务服务 ShuCunManagementService 未注册，请以管理员身份重新运行服务端安装包。
    set /a ERR_COUNT+=1
) else if /i "!ROLE!"=="standby" (
    if /i "!BIZ_STATE!"=="Running" (
        rem 检查是否标记了 emergency_active
        if exist "!DATA_DIR!\sync_state.json" (
            for /f "usebackq delims=" %%E in (`powershell -NoProfile -Command "$j=Get-Content '!DATA_DIR!\sync_state.json' -Raw | ConvertFrom-Json; if($j.emergency_active){'1'}else{'0'}"`) do set "EMERGENCY_ACTIVE=%%E"
        )
        for /f "usebackq delims=" %%U in (`powershell -NoProfile -Command "if((Test-NetConnection -ComputerName '!PEER_IP!' -Port !BIZ_PORT! -WarningAction SilentlyContinue).TcpTestSucceeded){'1'}else{'0'}"`) do set "PEER_BIZ_UP=%%U"
        if "!EMERGENCY_ACTIVE!"=="1" (
            echo [红灯][需人工处理] 备用机当前处于应急办公状态（emergency_active=true），严禁自动停服！
            echo       处理指引：请在主机 1 桌面端点击「一键回迁」安全拉回应急数据后再停备机 5000。
            set /a ERR_COUNT+=1
        ) else if "!PEER_BIZ_UP!"=="1" (
            echo [红灯][可一键修复] 备用机本机 5000 正在运行且主机 1（!PEER_IP!）在线，导致主备同步已暂停！
            set "FIX_STOP_STANDBY_BIZ=1"
            set /a ERR_COUNT+=1
            set /a FIXABLE_COUNT+=1
        ) else (
            echo [通过] 备用机本机 5000 正在运行（主机 1 当前离线，处于本地应急可用态）
        )
    ) else (
        echo [通过] 备用机业务服务 ShuCunManagementService 已停止（防双写正常）
    )
) else (
    if /i "!BIZ_STATE!"=="Running" (
        echo [通过] 主用机业务服务 ShuCunManagementService 正在运行
    ) else (
        echo [红灯][可一键修复] 业务服务 ShuCunManagementService 当前未运行（!BIZ_STATE!）。
        set "FIX_START_BIZ=1"
        set /a ERR_COUNT+=1
        set /a FIXABLE_COUNT+=1
    )
)

if "!IS_DUAL!"=="1" (
    if /i "!SYNC_STATE!"=="MISSING" (
        echo [红灯][需人工处理] 同步服务 ShuCunSyncAgent 未注册，请以管理员身份重新运行服务端安装包。
        set /a ERR_COUNT+=1
    ) else if /i "!SYNC_STATE!"=="Running" (
        echo [通过] 双机同步服务 ShuCunSyncAgent 正在运行
    ) else (
        echo [红灯][可一键修复] 双机同步服务 ShuCunSyncAgent 当前未运行（!SYNC_STATE!）。
        set "FIX_START_SYNC=1"
        set /a ERR_COUNT+=1
        set /a FIXABLE_COUNT+=1
    )
)

rem ---- 6. 检查防火墙入站规则与 remoteip 一致性 ----
netsh advfirewall firewall show rule name="ShuCunBiz5000" >nul 2>&1
if errorlevel 1 (
    echo [红灯][可一键修复] 缺少防火墙入站规则 ShuCunBiz5000（TCP !BIZ_PORT!）。
    set "FIX_FW5000=1"
    set /a ERR_COUNT+=1
    set /a FIXABLE_COUNT+=1
) else (
    echo [通过] 防火墙规则 ShuCunBiz5000 已存在
)

if "!IS_DUAL!"=="1" (
    if not "!PEER_IP!"=="" (
        set "FW5001_OK=0"
        for /f "usebackq delims=" %%F in (`powershell -NoProfile -Command "$out = netsh advfirewall firewall show rule name='ShuCunSync5001' 2>&1 | Out-String; if ($out -match [regex]::Escape('!PEER_IP!')) { '1' } else { '0' }"`) do set "FW5001_OK=%%F"
        if "!FW5001_OK!"=="1" (
            echo [通过] 防火墙规则 ShuCunSync5001 已正确放行对端 !PEER_IP!
        ) else (
            echo [红灯][可一键修复] 防火墙规则 ShuCunSync5001 缺失或远程 IP 未指向 !PEER_IP!。
            set "FIX_FW5001=1"
            set /a ERR_COUNT+=1
            set /a FIXABLE_COUNT+=1
        )
    )
)

rem ---- 7. 跨机端口连通性与同步报错只读检查 ----
if "!IS_DUAL!"=="1" (
    if not "!PEER_IP!"=="" (
        set "TCP5001_OK=0"
        for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command "if((Test-NetConnection -ComputerName '!PEER_IP!' -Port !SYNC_PORT! -WarningAction SilentlyContinue).TcpTestSucceeded){'1'}else{'0'}"`) do set "TCP5001_OK=%%T"
        if "!TCP5001_OK!"=="1" (
            echo [通过] 跨机同步端口 !PEER_IP!:!SYNC_PORT! 连通正常
        ) else (
            echo [红灯][需人工处理] 无法连接对端同步端口 !PEER_IP!:!SYNC_PORT!（请确认对端已开机并在对端运行本脚本）。
            set /a ERR_COUNT+=1
        )
    )
)

echo.
echo ============================================================
if "!ERR_COUNT!"=="0" (
    color 0A
    echo [全部通过] 所有核验项全部通过，系统部署正常！
    echo ============================================================
    pause
    exit /b 0
)

color 0E
echo [核验完成] 共发现 !ERR_COUNT! 项异常（其中 !FIXABLE_COUNT! 项可安全一键修复）。
echo ============================================================

if "!FIXABLE_COUNT!"=="0" (
    echo 请按上方【需人工处理】指引完成调整后，重新运行本脚本复验。
    pause
    exit /b 1
)

echo.
set /p "DO_FIX=是否立即执行【可一键修复】项（防火墙规则/拉起已停服务）？输入 Y 确认，其他键退出: "
if /i not "!DO_FIX!"=="Y" (
    echo 已取消自动修复，退出。
    pause
    exit /b 1
)

if "!FIX_FW5000!"=="1" (
    echo [修复] 补建防火墙规则 ShuCunBiz5000 ...
    netsh advfirewall firewall delete rule name="ShuCunBiz5000" >nul 2>&1
    netsh advfirewall firewall add rule name="ShuCunBiz5000" dir=in action=allow protocol=TCP localport=!BIZ_PORT! profile=private,domain
    if errorlevel 1 (
        echo [修复失败] 无法补建 ShuCunBiz5000，请检查 Windows 防火墙服务是否正常。
        set "FIX_FAILED=1"
    )
)
if "!FIX_FW5001!"=="1" (
    echo [修复] 修正防火墙规则 ShuCunSync5001 远程 IP 为 !PEER_IP! ...
    netsh advfirewall firewall delete rule name="ShuCunSync5001" >nul 2>&1
    netsh advfirewall firewall add rule name="ShuCunSync5001" dir=in action=allow protocol=TCP localport=!SYNC_PORT! remoteip=!PEER_IP! profile=private,domain
    if errorlevel 1 (
        echo [修复失败] 无法修正 ShuCunSync5001，请检查防火墙服务与对端 IP。
        set "FIX_FAILED=1"
    )
)
if "!FIX_START_BIZ!"=="1" (
    echo [修复] 启动业务服务 ShuCunManagementService ...
    net start ShuCunManagementService
    if errorlevel 1 (
        echo [修复失败] ShuCunManagementService 未能启动，请查看 Windows 事件查看器。
        set "FIX_FAILED=1"
    )
)
if "!FIX_START_SYNC!"=="1" (
    echo [修复] 启动同步服务 ShuCunSyncAgent ...
    net start ShuCunSyncAgent
    if errorlevel 1 (
        echo [修复失败] ShuCunSyncAgent 未能启动，请查看 Windows 事件查看器。
        set "FIX_FAILED=1"
    )
)
if "!FIX_STOP_STANDBY_BIZ!"=="1" (
    echo.
    echo [二次确认] 备用机本机 5000 正在运行会阻塞主备同步。
    set /p "CONFIRM_STOP=请确认本机(备用机)无未同步的新增业务数据后，输入 Y 停止本机 5000 (Y/N): "
    if /i "!CONFIRM_STOP!"=="Y" (
        net stop ShuCunManagementService
        if errorlevel 1 (
            echo [修复失败] 备用机 ShuCunManagementService 未能停止。
            set "FIX_FAILED=1"
        ) else (
            echo [完成] 已停止备用机 5000，重新双击桌面图标即可自动直连主机 1。
        )
    ) else (
        echo [跳过] 已保留备用机 5000 运行，请先完成数据回迁后再停止。
        set "FIX_FAILED=1"
    )
)

echo.
if "!FIX_FAILED!"=="1" (
    color 0C
    echo [修复未全部成功] 存在失败或跳过项，系统尚未确认正常。请按上方提示处理后重新运行本脚本。
    pause
    exit /b 1
)
color 0A
echo [修复命令执行成功] 请重新双击运行本脚本完成复验，确认全部变绿。
pause
exit /b 0
