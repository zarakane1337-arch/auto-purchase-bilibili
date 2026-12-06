@echo off
chcp 65001 >nul
cd /d "%~dp0"

title bilibili 会员购 · 自动抢票

rem ---- 便携布局：run.bat 与 runtime\ 同级（解压后的目录）----
set "RUNTIME=%~dp0runtime\python.exe"
if exist "%RUNTIME%" goto :runbundled

rem ---- 开发模式兜底：本机 Python，先确认 >= 3.10（顺带挡掉 Microsoft Store 的别名桩）----
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 goto :runpy
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 goto :runlauncher

echo 没有找到可用的 Python 运行时。
echo 便携包：请确认解压完整（run.bat 同级应有 runtime\python.exe），重新解压一次即可。
echo 开发模式：请安装 Python 3.10 或更高版本，安装时勾选 "Add Python to PATH"。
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
