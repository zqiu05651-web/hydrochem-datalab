"""Usability repair entry. The registered scientific backend is unchanged."""
import sys
import os
from pathlib import Path
import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'hydrochem_datalab'))
from workspace_theme import CSS
import workspace_ui
from workspace_ui import render_workspace
import deepseek_service
import writing_rules
from academic_charts_ext import detect_extension as _detect_charts_ext
from academic_charts_ext import status_label as _charts_status_label
from phreeqc_si_ext import detect_extension as _detect_si_ext
from phreeqc_si_ext import status_label as _si_status_label


def _extension_status_captions():
    """侧边栏「扩展功能」区三项状态文案。

    学术图件 / 饱和指数 SI：相对程序根目录（workspace_ui.PROGRAM_HOME）
    检测扩展本体——绝不能用会被入口改写为数据主目录的 APP_HOME（r4.1
    教训）。论文初稿：与 DeepSeek 连通状态绑定。检测只是几个文件存在性
    检查；任何异常都降级为「未就绪」文案，绝不让侧边栏渲染失败。
    """
    try:
        charts = _charts_status_label(
            _detect_charts_ext(workspace_ui.PROGRAM_HOME)['status'])
    except Exception:
        charts = '⚪ 未就绪'
    try:
        si = _si_status_label(
            _detect_si_ext(workspace_ui.PROGRAM_HOME)['status'])
    except Exception:
        si = '⚪ 未就绪'
    try:
        try:
            _secrets_obj = st.secrets
        except Exception:
            _secrets_obj = None
        _cfg = deepseek_service.resolve_config(
            deepseek_service.effective_secrets(_secrets_obj),
            overrides=st.session_state.get('ds_overrides'))
        _verified = bool(_cfg['configured'] and
                         st.session_state.get('ds_verified_key') == _cfg['api_key'])
        writing = writing_rules.writing_status_label(_cfg['configured'], _verified)
    except Exception:
        writing = '⚪ 未就绪'
    return charts, si, writing

# Keep delivery data separate from any prior workbench preferences/projects.
if os.environ.get('HYDROCHEM_DATA_HOME'):
    data_home = Path(os.environ['HYDROCHEM_DATA_HOME']).resolve()
    workspace_ui.APP_HOME = data_home
    workspace_ui.PREFERENCES = data_home / 'local_preferences.json'
    workspace_ui.PROJECTS = data_home / 'projects'
    workspace_ui.EXPORTS = data_home / 'exports'
    # v4.3：数据保存位置的「默认位置」同步为数据主目录，保证恢复默认时
    # 回到这里，而不是 workspace_ui 模块内的写死路径。
    workspace_ui.DEFAULT_PROJECTS = workspace_ui.PROJECTS
    workspace_ui.DEFAULT_EXPORTS = workspace_ui.EXPORTS


try:
    from PIL import Image as _PilImage
    _PAGE_ICON = _PilImage.open(HERE / 'assets' / 'hydrochem_logo.png')
except Exception:
    _PAGE_ICON = '💧'
st.set_page_config(page_title='HydroChem · 水样分析工作台', page_icon=_PAGE_ICON, layout='wide')
st.markdown(CSS, unsafe_allow_html=True)
page_workspace = st.Page(render_workspace, title='水样分析工作台', icon='💧', default=True)
page_prepare_r3 = st.Page('pages/6_R3_输入准备.py', title='详细输入准备')
page_prepare_steps = st.Page('pages/4_分步输入准备.py', title='检测限与特殊问题')
page_pairing = st.Page('pages/5_配对与CBE_分步衔接.py', title='双表配对与计算')
page_qc = st.Page('pages/7_QC与诊断.py', title='详细质量检查')
page_audit = st.Page('pages/8_审计与最小导出.py', title='完整审计与导出')
page_ai = st.Page('pages/9_DeepSeek_AI助手.py', title='AI 辅助分析（可选）', icon='🤖')
page_ext_charts = st.Page('pages/10_学术图件.py', title='学术图件（论文用）', icon='🎓')
page_ext_si = st.Page('pages/11_饱和指数SI.py', title='饱和指数 SI', icon='🧪')
page_ext_writing = st.Page('pages/12_论文初稿.py', title='论文初稿', icon='📝')
page_corrections = st.Page('pages/99_人工修正与撤销.py', title='人工修正与撤销', icon='✏️')
pages = [page_workspace, page_prepare_r3, page_prepare_steps, page_pairing,
         page_qc, page_audit, page_ai, page_ext_charts, page_ext_si,
         page_ext_writing, page_corrections]
navigation = st.navigation(pages, position='hidden')
with st.sidebar:
    st.page_link(page_workspace, label='水样分析工作台', icon='💧')
    st.page_link(page_ai, label='AI 辅助分析（可选）', icon='🤖')
    with st.expander('🧩 扩展功能'):
        _charts_cap, _si_cap, _writing_cap = _extension_status_captions()
        st.page_link(page_ext_charts, label='学术图件（论文用）', icon='🎓')
        st.caption('学术图件：' + _charts_cap)
        st.page_link(page_ext_si, label='饱和指数 SI', icon='🧪')
        st.caption('饱和指数 SI：' + _si_cap)
        st.page_link(page_ext_writing, label='论文初稿', icon='📝')
        st.caption('论文初稿：' + _writing_cap)
    with st.expander('本版功能范围'):
        st.caption('本版支持新建项目的导入、确认、CBE、QC、诊断、导出与人工修正/撤销。')
        st.caption('人工修正与撤销已实现（Batch6）；重要历史项目兼容未在本版验收。')
        st.page_link(page_corrections, label='打开人工修正与撤销')

if navigation.title != '水样分析工作台':
    with st.sidebar:
        st.page_link(page_workspace, label='← 返回水样分析工作台')
        st.caption('这里是特殊问题的详细工具；普通流程可随时返回工作台继续。')
navigation.run()
