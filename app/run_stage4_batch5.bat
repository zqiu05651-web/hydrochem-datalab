@echo off
cd /d "%~dp0"
set PYTHONDONTWRITEBYTECODE=1
set STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
set STREAMLIT_SERVER_SHOW_EMAIL_PROMPT=false
python -B -m streamlit run interface\app_stage4_batch5.py
