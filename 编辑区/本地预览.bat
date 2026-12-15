@echo off
chcp 65001 >nul
title 德业荣的照片墙 - 本地预览
cd /d "%~dp0"

echo.
echo   生成中...
python "%~dp0生成网页.py" --preview
if errorlevel 1 (
  echo   [X] 生成失败
  pause
  exit /b 1
)

echo.
echo   本地预览地址 http://127.0.0.1:8899/
echo   关掉这个黑窗口就停止预览
echo.
start http://127.0.0.1:8899/
cd "%~dp0..\site"
python -m http.server 8899
pause
