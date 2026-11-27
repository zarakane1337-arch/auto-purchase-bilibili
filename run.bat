@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 安装向导拉起时用最小化窗口运行：父进程开一个最小化的新窗口后立即退出，
rem 子进程靠继承的环境变量 AP_MINIMIZED 认出自己，不会无限递归。
if not defined AP_MINIMIZED (
    set "AP_MINIMIZED=1"
    start "bilibili 会员购 · 自动抢票" /min "%~f0" %*
    exit /b 0
)

title bilibili 会员购 · 自动抢票

rem ---- 安装布局：{app}\app\run.bat 搭配 {app}\runtime\python.exe ----
set "RUNTIME=%~dp0..\runtime\python.exe"
if exist "%RUNTIME%" goto :runbundled

rem ---- 运行时与 server.py 同级的布局 ----
set "RUNTIME=%~dp0runtime\python.exe"
if exist "%RUNTIME%" goto :runbundled

rem ---- 开发模式兜底：本机 Python，先确认 >= 3.10（顺带挡掉 Microsoft Store 的别名桩）----
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 goto :runpy
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 goto :runlauncher

echo 没有找到可用的 Python 运行时。
echo 安装版请重新运行安装程序；开发模式请安装 Python 3.10 或更高版本，安装时勾选 "Add Python to PATH"。
echo 下载地址：https://www.python.org/downloads/
echo.
echo 服务已退出，按任意键关闭窗口。
pause >nul
exit /b 1

:runbundled
"%RUNTIME%" server.py %*
goto :done

:runpy
python server.py %*
goto :done

:runlauncher
py -3 server.py %*
goto :done

:done
echo.
echo 服务已退出，按任意键关闭窗口。
pause >nul
