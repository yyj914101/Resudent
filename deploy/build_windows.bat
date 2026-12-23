@echo off
chcp 65001 >nul
echo ============================================================
echo   Resudent 社区综合管理系统 一键打包脚本 (Patch 193A)
echo ============================================================
cd /d "%~dp0.."

for /f "delims=" %%V in ('python -c "from utils.version import APP_VERSION; print(APP_VERSION)" 2^>nul') do set "APP_VER=%%V"
if not defined APP_VER set "APP_VER=2.45.15"
echo   当前打包版本：V%APP_VER%（来源：utils\version.py）

echo [1/4] 打包服务端共享运行库 (--onedir: Service + SyncAgent + Desktop)...
pyinstaller --clean --noconfirm deploy\server.spec
if errorlevel 1 goto :fail

echo [2/4] 打包极简局域网客户端 (--onedir: ShucunClient\ShuCunClient.exe)...
if exist "dist\ShuCunClient.exe" del /f /q "dist\ShuCunClient.exe"
if exist "dist\ShuCunClient.exe" (
    echo [错误] 无法清理旧版单文件 dist\ShuCunClient.exe，请先结束占用该文件的进程。
    goto :fail
)
pyinstaller --clean --noconfirm deploy\client.spec
if errorlevel 1 goto :fail

echo [校验] 检查 4 个 exe 的 Windows 文件版本均为 V%APP_VER% ...
python scripts\verify_binary_versions.py dist\ShucunServer\ShuCunManagementService.exe dist\ShucunServer\ShuCunSyncAgent.exe dist\ShucunServer\ShuCunDesktop.exe dist\ShucunClient\ShuCunClient.exe
if errorlevel 1 goto :fail

echo [3/4] 使用 Inno Setup 生成 社区综合管理系统服务端_Setup_V%APP_VER%.exe ...
rem Inno Setup 6 默认装在用户目录，不会自动进 PATH；这里按常见位置兜底查找。
set "ISCC="
for /f "delims=" %%I in ('where iscc 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC (
    echo [提示] 未找到 Inno Setup 6 的 ISCC.exe，请安装后重试，或用 Inno Setup 打开 deploy\server_setup.iss 与 deploy\client_setup.iss 手动编译。
    goto :done
)
"%ISCC%" /DMyAppVersion=%APP_VER% deploy\server_setup.iss
if errorlevel 1 goto :fail

echo [4/4] 使用 Inno Setup 生成 社区综合管理系统客户端_Setup_V%APP_VER%.exe ...
"%ISCC%" /DMyAppVersion=%APP_VER% deploy\client_setup.iss
if errorlevel 1 goto :fail

echo [校验] 检查 2 个安装包的 Windows 文件版本均为 V%APP_VER% ...
python scripts\verify_binary_versions.py dist\installers\社区综合管理系统服务端_Setup_V%APP_VER%.exe dist\installers\社区综合管理系统客户端_Setup_V%APP_VER%.exe
if errorlevel 1 goto :fail

:done
echo ============================================================
echo   打包完成！安装包输出目录：dist\installers\
echo     - 社区综合管理系统服务端_Setup_V%APP_VER%.exe
echo     - 社区综合管理系统客户端_Setup_V%APP_VER%.exe
echo ============================================================
exit /b 0

:fail
echo [错误] 打包失败，请检查上方报错信息。
exit /b 1
