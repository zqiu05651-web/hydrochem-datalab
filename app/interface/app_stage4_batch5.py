"""Bulk Stage 4 entrypoint; the verified application service owns all writes."""
import sys
from pathlib import Path
from uuid import uuid4

# The UI is a separately registered release. The unchanged sibling backend
# keeps its own original baseline and enforces its original project identity.
BACKEND = Path(__file__).resolve().parents[1] / 'hydrochem_datalab'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import streamlit as st

from quality_service import QualityService as ReferenceCalculationService
from ui_theme_stage4_r3 import CSS, html, theme_css


st.set_page_config(page_title="HydroChem DataLab · Batch5 Audit & Export", layout="wide")
pages = [
    st.Page("pages/8_审计与最小导出.py", title="全局审计与最小导出", icon="📦"),
    st.Page("pages/7_QC与诊断.py", title="QC与诊断", icon="🔬"),
    st.Page("pages/6_R3_输入准备.py", title="输入准备", icon="🧭", default=True),
    st.Page("pages/4_分步输入准备.py", title="逐项处理（例外时使用）", icon="🔎"),
    st.Page("pages/5_配对与CBE_分步衔接.py", title="配对与CBE", icon="🧪"),
]
navigation = st.navigation(pages, position='hidden')
if sys.version_info[:2] != (3, 14):
    st.error("交付目标为 Python 3.14.x；当前版本尚未验证，请使用本版精确依赖锁。")
    st.stop()

context = st.session_state.setdefault("hydro_guided_context", {
    "project_path": None, "project_id": None, "actor": None, "batch_id": None,
    "last_read_revision": None, "drafts": {}, "route": "prepare", "stale_notice": None,
    "theme_mode": "system",
})
context.setdefault("drafts", {})
context.setdefault("route", "prepare")
context.setdefault("theme_mode", "system")
st.markdown(CSS + theme_css(context['theme_mode']), unsafe_allow_html=True)

with st.sidebar:
    st.markdown('<div class="hc-brand"><div class="hc-brand-mark"><div class="hc-brand-ring"></div></div>'
                '<div><div class="hc-brand-name">HydroChem</div><div class="hc-brand-sub">DATALAB</div></div></div>',
                unsafe_allow_html=True)
    st.caption('Batch5 全局审计与最小导出 · 候选待验收')
    st.caption('Python ' + sys.version.split()[0] + ' · 原计算与审计服务')
    appearance_labels = {'light':'日间模式','dark':'夜间模式','system':'跟随系统'}
    st.caption('界面外观 · 当前：' + appearance_labels[context['theme_mode']])
    appearance = st.columns(3, gap='small')
    for slot, mode, label, icon, help_text in zip(appearance,
            ('light','dark','system'), (' ',' ',' '),
            (':material/light_mode:',':material/dark_mode:',':material/computer:'),
            ('日间模式','夜间模式','跟随设备外观自动切换')):
        if slot.button(label, icon=icon, help=help_text, key='theme_'+mode,
                       type='primary' if context['theme_mode']==mode else 'secondary', width='stretch'):
            context['theme_mode'] = mode
            st.rerun()
    st.page_link(pages[2], label='1　输入准备')
    st.page_link(pages[4], label='2　配对与 CBE')
    st.page_link(pages[3], label='逐项处理例外')
    st.page_link(pages[1], label='3　QC与诊断')
    st.subheader("项目与工作批次")
    actor_input = st.text_input("实际操作者", value=context.get("actor") or "", key="guided_actor_input")
    path_input = st.text_input("源码目录之外的项目文件夹", value=context.get("project_path") or "", key="guided_path_input")
    if context.get("project_path") and context.get("actor") and actor_input.strip() != context["actor"]:
        st.warning("操作者已变化；应用后本次确认勾选将清除，未提交内容仍不会成为正式确认。")
        if st.button("应用当前操作者", key="guided_adopt_actor"):
            context["actor"] = actor_input.strip()
            context["last_read_revision"] = None
            for draft in context["drafts"].values():
                draft["checks"] = {}
                draft["ack_epoch"] = draft.get("ack_epoch", 0) + 1
                draft["actor"] = context["actor"]
            for key in list(st.session_state):
                if str(key).startswith('gc:') and str(key).endswith(':explicit'):
                    st.session_state[key] = False
            st.rerun()
    left, right = st.columns(2)
    if left.button("新建项目", key="guided_create_project", disabled=not(actor_input.strip() and path_input.strip())):
        try:
            service = ReferenceCalculationService.create_project(
                path_input.strip(), actor=actor_input.strip(), command_id=str(uuid4()))
            view = service.get_project_view()
            context.update(project_path=str(view.path), project_id=view.project_id, actor=actor_input.strip(),
                           batch_id=None, last_read_revision=view.revision_id, stale_notice=None)
            context["drafts"].clear()
            st.rerun()
        except Exception as exc:
            st.error(f"新建项目未完成：{exc}")
    if right.button("打开项目", key="guided_open_project", disabled=not(actor_input.strip() and path_input.strip())):
        try:
            service = ReferenceCalculationService.open_project(path_input.strip(), actor=actor_input.strip())
            view = service.get_project_view()
            context.update(project_path=str(view.path), project_id=view.project_id, actor=actor_input.strip(),
                           batch_id=None, last_read_revision=view.revision_id, stale_notice=None)
            context["drafts"].clear()
            st.rerun()
        except Exception as exc:
            st.error(f"项目未能打开：{exc}")

    service = None
    view = None
    if context.get("project_path") and context.get("actor"):
        try:
            service = ReferenceCalculationService.open_project(context["project_path"], actor=context["actor"])
            view = service.get_project_view()
            if context.get("project_id") != view.project_id:
                st.error("项目身份与本次会话不一致；请明确重新打开项目。")
                service = view = None
            elif context.get("last_read_revision") and context["last_read_revision"] != view.revision_id:
                prior = context["last_read_revision"]
                context["stale_notice"] = f"项目版本已从 {prior[:8]} 变为 {view.revision_id[:8]}；旧草稿和确认不可提交。"
                for draft in context["drafts"].values():
                    draft["acknowledged"] = False
                    draft["stale"] = True
                context["last_read_revision"] = view.revision_id
            if view is not None and view.state is not None:
                batches = list(view.state["batches"])
                current = context.get("batch_id")
                if current not in batches:
                    context["batch_id"] = None
                options = ["— 请选择批次 —", *batches]
                # Submit selection and adoption together. A standalone select
                # rerun can interrupt the following click during slow reads.
                # Keep the persisted context separate from the form draft.
                with st.form('guided_batch_form_' + view.project_id):
                    selected = st.selectbox("当前批次", options,
                        index=(options.index(current) if current in options else 0), key="guided_batch_selection")
                    adopt_batch = st.form_submit_button("采用所选批次", key="guided_adopt_batch", disabled=not batches)
                if adopt_batch and selected not in batches:
                    st.warning("请先选择批次，再点击采用。")
                if adopt_batch and selected in batches:
                    if context.get("batch_id") != selected:
                        context["drafts"] = {k: v for k, v in context["drafts"].items()
                                             if v.get("project_id") == view.project_id and v.get("batch_id") == selected
                                             and v.get("revision_id") == view.revision_id}
                    context["batch_id"] = selected
                    context["last_read_revision"] = view.revision_id
                    context["stale_notice"] = None
                    st.rerun()
                if context.get("batch_id") in batches:
                    st.caption("当前已采用批次：" + context["batch_id"])
            elif view is not None:
                st.error("项目状态不可核验，业务写入已锁定。请保留项目目录并联系复核。")
        except Exception as exc:
            st.error(f"当前项目无法重新核验：{exc}")
            service = view = None

if context.get("stale_notice"):
    st.warning(context["stale_notice"])
if view is not None:
    with st.sidebar:
        st.markdown('<div class="hc-project"><strong>' + html(Path(context['project_path']).name)
                    + '</strong><div class="hc-small">操作者：' + html(context['actor'])
                    + '</div></div>', unsafe_allow_html=True)
    with st.expander('当前项目身份与已保存版本'):
        st.caption(f"项目 {view.project_id} · 版本 {view.revision_id} · 操作者 {context['actor']}")
    if not view.writes_allowed:
        st.error("项目处于锁写状态；可查看已核验内容，但不能执行业务写入。")
    if context.get("batch_id"):
        st.caption("批次 " + context["batch_id"])
else:
    st.info("先在左侧新建或打开本版本项目。版本不匹配时不会迁移旧项目。")

with st.sidebar:
    st.page_link(pages[0], label='4　全局审计与最小导出')
    st.caption('后续模块')
    for number, label in enumerate(('人工数值覆盖与撤销',), 5):
        st.button(f'{number}　{label} · 尚未开发', disabled=True, key=f'r3_future_{number}', width='stretch')
    st.caption('退回旧界面：使用交付目录中的“打开旧版界面.cmd”。项目身份仍由原服务校验。')
navigation.run()
