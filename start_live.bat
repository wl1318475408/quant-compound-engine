@echo off
chcp 65001 >nul
title 复利引擎 · QMT 实盘
cd /d "%~dp0"

echo ============================================================
echo   复利引擎 Quant Compound Engine - QMT 实盘模式
echo   前置：券商 QMT mini 客户端已启动并登录
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未检测到 python，请先安装 Python 3.9+ 并加入 PATH
  pause
  exit /b 1
)

python tools\run_live.py
if errorlevel 1 (
  echo.
  echo [提示] 未启动。先配置：python tools\setup_qmt.py
  echo        或用模拟撮合：双击 start.bat
)
pause
