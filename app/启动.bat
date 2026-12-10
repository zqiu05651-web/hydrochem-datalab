@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 -B launch.py
) else (
  py -3.14 -V >nul 2>nul
  if errorlevel 1 (
    python -X utf8 -B launch.py
  ) else (
    py -3.14 -X utf8 -B launch.py
  )
)
if errorlevel 1 (
  echo 启动未完成。请查看上方提示，首次使用请先运行 安装依赖.bat。
  pause
  exit /b 1
)
endlocal
