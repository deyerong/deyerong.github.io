@echo off
title 德业荣的照片墙 - 本地预览
cd /d "%~dp0"

echo.
echo   ============================================
echo     德业荣的照片墙 - 本地预览
echo   ============================================
echo.
echo   正在生成页面...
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

%PY% "%~dp0生成网页.py" --preview
if errorlevel 1 (
  echo.
  echo   [X] 生成失败，请看上面的提示。
  echo.
  pause
  exit /b 1
)

cd "%~dp0.."
start "" /min %PY% -m http.server 8899 --bind 127.0.0.1
timeout /t 2 /nobreak >nul
start "" http://127.0.0.1:8899/

echo.
echo   预览地址 http://127.0.0.1:8899/
echo   （最小化的那个黑窗口是服务，关掉它即可停止预览）
echo.
pause
