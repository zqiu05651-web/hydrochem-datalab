"""Isolated batch3 entry. Earlier launchers remain unchanged."""
import sys
import streamlit as st

st.set_page_config(page_title='HydroChem DataLab · 批次3', layout='wide')
st.markdown('''<style>.stApp{background:#F4F6F8} h1,h2,h3{color:#0B2A4A}
    [data-testid="stMetricValue"]{font-family:monospace}</style>''', unsafe_allow_html=True)
st.title('HydroChem DataLab')
st.caption('批次3 · 公式/配对、正式CBE与解释 | Python '+sys.version.split()[0])
if sys.version_info[:2] != (3, 14):
    st.error('交付目标为Python 3.14.x；其他版本尚未验证，请使用相同精确锁。')
    st.stop()
st.navigation([st.Page('pages/3_配对与CBE.py', title='输入、配对与计算', default=True)]).run()
