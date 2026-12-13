@echo off
chcp 65001 >nul
title 复利引擎 Quant Compound Engine
cd /d "%~dp0"

echo ============================================================
echo   复利引擎 Quant Compound Engine
echo   正在启动本地服务，请勿关闭本窗口
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未检测到 python，请先安装 Python 3.9+ 并加入 PATH
  pause
  exit /b 1
)

start "" http://127.0.0.1:3000
python server.py
pause
