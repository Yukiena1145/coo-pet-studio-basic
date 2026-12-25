@echo off
chcp 65001 >nul
title 形象工坊 - 免费开源基础版
cd /d "%~dp0"
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  where python >nul 2>nul
  if errorlevel 1 (
    echo 未找到 Python。请安装 Python 3.11+，并重新运行此文件。
    pause
    exit /b 1
  )
  set "PYTHON=python"
)
set PYTHONUTF8=1
set PET_STUDIO_EDITION=basic
echo.
echo   形象工坊 - 免费开源基础版
echo   浏览器打开 http://127.0.0.1:8800
echo   关闭本窗口即可停止服务
echo.
"%PYTHON%" server.py
pause
