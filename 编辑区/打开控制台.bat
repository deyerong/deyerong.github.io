@echo off
title 德业荣的照片墙 - 可视化控制台
cd /d "%~dp0"

echo.
echo   ============================================
echo     德业荣的照片墙 - 可视化控制台
echo   ============================================
echo.
echo   正在启动，浏览器会自动打开面板。
echo   用完直接关掉这个黑窗口即可。
echo.

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  echo   [X] 没有找到 Python，请先安装并勾选 "Add to PATH"
  echo.
  pause
  exit /b 1
)

%PY% "%~dp0控制台.py" --port 8890

echo.
echo   控制台已退出。
pause
