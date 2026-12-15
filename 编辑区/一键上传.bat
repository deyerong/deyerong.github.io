@echo off
chcp 65001 >nul
title 德业荣的照片墙 - 一键上传
cd /d "%~dp0"

echo.
echo   ============================================
echo     德业荣的照片墙 - 一键上传
echo   ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo   [X] 没找到 python，请先安装 Python 并勾选 "Add to PATH"
  pause
  exit /b 1
)

python "%~dp0生成网页.py" --publish
if errorlevel 1 (
  echo.
  echo   [X] 上传失败，详见上面的提示
  pause
  exit /b 1
)

echo.
echo   ============================================
echo     完成！线上地址 https://deyerong.github.io/
echo   ============================================
echo.
start https://deyerong.github.io/
pause
