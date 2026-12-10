@echo off
setlocal
cd /d "%~dp0"
if defined HYDROCHEM_PYTHON (
  set "QC_PYTHON=%HYDROCHEM_PYTHON%"
) else (
  set "QC_PYTHON=python"
)
set "PYTHONDONTWRITEBYTECODE=1"
set "STREAMLIT_SERVER_SHOW_EMAIL_PROMPT=false"
"%QC_PYTHON%" -B -m streamlit run interface\app_stage4_batch4.py --server.address 127.0.0.1 --server.port 8546 --browser.gatherUsageStats false
if errorlevel 1 pause
endlocal
