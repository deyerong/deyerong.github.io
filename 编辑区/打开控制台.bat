@echo off
chcp 65001 >nul
title 德业荣的照片墙 - 控制台
cd /d "%~dp0"

echo.
echo   正在启动控制台...
echo   浏览器会自动打开面板地址；关闭本窗口即退出。
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo   [X] 没找到 python，请先安装 Python 并勾选 "Add to PATH"
  pause
  exit /b 1
)

python "%~dp0控制台.py" --port 8890
pause
