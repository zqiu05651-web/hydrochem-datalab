"""Independent batch 2 entry; the 0.2.1 entry remains byte-for-byte intact."""
import sys
import streamlit as st
from application.preparation_service import PreparationService

st.set_page_config(page_title='HydroChem DataLab · 批次2',layout='wide')
st.markdown('''<style>:root{--primary-color:#0B2A4A} .stApp{background:#F4F6F8}
    [data-testid="stMetricValue"]{font-family:monospace} </style>''',unsafe_allow_html=True)
st.title('HydroChem DataLab')
st.caption('批次2 · 追溯、清洗与确认 | Python '+sys.version.split()[0])
if sys.version_info[:2]!=(3,14):
    st.error('交付目标为Python3.14.x；当前解释器未验证。请使用同一精确依赖锁。')
    st.stop()
page=st.navigation([st.Page('pages/2_清洗与确认.py',title='项目、输入与清洗',default=True)])
page.run()
