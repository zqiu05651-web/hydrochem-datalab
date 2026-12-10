@echo off
setlocal
set PYTHONDONTWRITEBYTECODE=1
if not defined HYDROCHEM_PYTHON (
  echo Please set HYDROCHEM_PYTHON to the external Python 3.14 venv's Scripts\python.exe.
  pause
  exit /b 1
)
if not exist "%HYDROCHEM_PYTHON%" exit /b 1
"%HYDROCHEM_PYTHON%" -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,14) else 1)"
if errorlevel 1 exit /b 1
cd /d "%~dp0"
"%HYDROCHEM_PYTHON%" -m streamlit run "%~dp0app_stage4_batch3_bulk.py" --server.address 127.0.0.1 --server.port 8502 --server.showEmailPrompt false --browser.gatherUsageStats false
