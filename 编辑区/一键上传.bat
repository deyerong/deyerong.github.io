@echo off
title 德业荣的照片墙 - 一键上传
cd /d "%~dp0"

echo.
echo   ============================================
echo     德业荣的照片墙 - 一键上传
echo   ============================================
echo.
echo   正在生成网页并推送到 GitHub，约需 1 分钟。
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

%PY% "%~dp0生成网页.py" --publish
if errorlevel 1 (
  echo.
  echo   [X] 上传失败，请看上面的提示。
  echo.
  pause
  exit /b 1
)

echo.
echo   ============================================
echo     完成！线上地址 https://deyerong.github.io/
echo   ============================================
echo.
start "" https://deyerong.github.io/
pause
