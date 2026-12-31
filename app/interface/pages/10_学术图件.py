"""扩展功能 ① 学术图件（论文用 · WQChartPy 可插拔扩展）。

最终版起，扩展区块从工作台结果页移入左侧边栏「扩展功能」区的独立
页面；渲染函数仍是 academic_charts_ext.render_academic_charts_block，
数据仍是当前批次已核验结果（工作台进入结果页时存入会话的
workspace_current_batch），扩展检测仍相对程序根目录（PROGRAM_HOME，
即本文件 parents[3]），不受数据主目录改写影响。
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / 'hydrochem_datalab'))

#: 程序根目录（src/）：本文件在 pages/ 下，比 interface/ 内的模块多一层。
PROGRAM_HOME = Path(__file__).resolve().parents[3]

from academic_charts_ext import render_academic_charts_block  # noqa: E402
from derived_binding import verify_snapshot  # noqa: E402

st.set_page_config(page_title='HydroChem · 学术图件（扩展）', page_icon='🎓', layout='wide')

try:
    from workspace_theme import CSS as _WORKSPACE_CSS
    st.markdown(_WORKSPACE_CSS, unsafe_allow_html=True)
except Exception:
    pass

st.title('🎓 学术图件（论文用）')
st.caption('扩展功能 · WQChartPy 渲染期刊级图件（PDF / SVG / 300 dpi PNG）；与页内手绘 SVG 数据同源。')

batch = st.session_state.get('workspace_current_batch') or {}
profiles = batch.get('profiles') or []
# 批 08：扩展页入口按当前项目/批次真实状态核验快照绑定；更正/撤销/
# 切批/切项目/改地区分组后旧快照标历史，停止派生输出（原件保留）。
_status, _reasons, _binding = verify_snapshot(
    batch, st.session_state.get('hydro_guided_context') or {})
if profiles and _status != 'current':
    st.warning('当前输入快照已成为历史：' + '；'.join(_reasons)
               + '。旧派生结果原件保留，但不再作为当前结论展示/下载；'
               '请回工作台完成重新计算并进入「4 结果与导出」后再来。')
    st.stop()
if not profiles:
    st.info('尚未有已核验的批次结果。请先在「水样分析工作台」打开项目、完成 CBE 计算并进入'
            '「4 结果与导出」，再回到本页导出学术图件。扩展状态与数据包下载也需先有批次结果。')
    st.stop()

st.caption(f"当前批次：{batch.get('project_name', '')} · {batch.get('batch_name', '')}"
           f"（{len(profiles)} 个样品，已核验结果）")
render_academic_charts_block(profiles, app_home=PROGRAM_HOME,
                             state_key=batch.get('state_key', ''), binding=_binding)
