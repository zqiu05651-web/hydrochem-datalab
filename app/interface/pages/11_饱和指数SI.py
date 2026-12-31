"""扩展功能 ② 饱和指数 SI（PHREEQC 可插拔扩展，参考结果）。

最终版起，SI 区块从工作台结果页移入左侧边栏「扩展功能」区的独立
页面；渲染函数仍是 phreeqc_si_ext.render_phreeqc_si_block，结果仍
存入会话 phreeqc_si_runs（键与工作台报告取数键完全一致），在本页算
完后，工作台图文分析报告会自动带上 SI 一节——键不变，报告集成不变。
扩展检测仍相对程序根目录（PROGRAM_HOME，即本文件 parents[3]）。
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

from phreeqc_si_ext import render_phreeqc_si_block  # noqa: E402
from derived_binding import verify_snapshot  # noqa: E402

st.set_page_config(page_title='HydroChem · 饱和指数 SI（扩展）', page_icon='🧪', layout='wide')

try:
    from workspace_theme import CSS as _WORKSPACE_CSS
    st.markdown(_WORKSPACE_CSS, unsafe_allow_html=True)
except Exception:
    pass

st.title('🧪 饱和指数 SI')
st.caption('扩展功能 · USGS PHREEQC 计算方解石 / 白云石 / 石膏 / 岩盐饱和指数；'
           'SI 为参考结果，不进入审计链；在本页算完后会自动带入工作台的图文分析报告。')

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
            '「4 结果与导出」，再回到本页计算饱和指数。')
    st.stop()

st.caption(f"当前批次：{batch.get('project_name', '')} · {batch.get('batch_name', '')}"
           f"（{len(profiles)} 个样品，已核验结果）")
st.caption('本页输入为已核验剖面（报告基准已在核对步骤规范化为离子基准 mg/L）；'
           '以元素 N/S 计的原始值入口仅脚本可达（extensions/phreeqc_si/run_si.py '
           '的 CSV 基准列或命令行参数），本页不另设元素基准选择。')
render_phreeqc_si_block(profiles, app_home=PROGRAM_HOME,
                        state_key=batch.get('state_key', ''), binding=_binding)
