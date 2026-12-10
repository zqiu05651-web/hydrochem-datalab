@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
py -3.14 -V >nul 2>nul
if errorlevel 1 (
  echo 请先安装 Python 3.14，并启用 Python Launcher。
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" py -3.14 -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo 创建运行环境失败。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -B -m pip install -r requirements.txt
if errorlevel 1 (
  echo 安装未完成，请保留错误信息。本步骤需要联网。
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -B launch.py --check
pause
