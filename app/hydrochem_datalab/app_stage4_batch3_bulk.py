"""Bulk Stage 4 entrypoint; the verified application service owns all writes."""
import sys
from uuid import uuid4

import streamlit as st

from application.calculation_reference_view import ReferenceCalculationService


st.set_page_config(page_title="HydroChem DataLab · Bulk", layout="wide")
st.title("HydroChem DataLab")
st.caption("Stage 4 · Batch confirmation | Python " + sys.version.split()[0])
if sys.version_info[:2] != (3, 14):
    st.error("交付目标为 Python 3.14.x；当前版本尚未验证，请使用本版精确依赖锁。")
    st.stop()

context = st.session_state.setdefault("hydro_guided_context", {
    "project_path": None, "project_id": None, "actor": None, "batch_id": None,
    "last_read_revision": None, "drafts": {}, "route": "prepare", "stale_notice": None,
})
context.setdefault("drafts", {})
context.setdefault("route", "prepare")

with st.sidebar:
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
                selected = st.selectbox("当前批次", options,
                    index=(options.index(current) if current in options else 0), key="guided_batch_selection")
                if st.button("采用所选批次", key="guided_adopt_batch", disabled=selected not in batches):
                    if context.get("batch_id") != selected:
                        context["drafts"] = {k: v for k, v in context["drafts"].items()
                                             if v.get("project_id") == view.project_id and v.get("batch_id") == selected
                                             and v.get("revision_id") == view.revision_id}
                    context["batch_id"] = selected
                    context["last_read_revision"] = view.revision_id
                    context["stale_notice"] = None
                    st.rerun()
            elif view is not None:
                st.error("项目状态不可核验，业务写入已锁定。请保留项目目录并联系复核。")
        except Exception as exc:
            st.error(f"当前项目无法重新核验：{exc}")
            service = view = None

if context.get("stale_notice"):
    st.warning(context["stale_notice"])
if view is not None:
    st.caption(f"项目 {view.project_id} · 版本 {view.revision_id} · 操作者 {context['actor']}")
    if not view.writes_allowed:
        st.error("项目处于锁写状态；可查看已核验内容，但不能执行业务写入。")
    if context.get("batch_id"):
        st.caption("批次 " + context["batch_id"])
else:
    st.info("先在左侧新建或打开本版本项目。版本不匹配时不会迁移旧项目。")

pages = [
    st.Page("pages/6_批量输入准备.py", title="批量输入准备", icon="🧭", default=True),
    st.Page("pages/4_分步输入准备.py", title="逐项处理（例外时使用）", icon="🔎"),
    st.Page("pages/5_配对与CBE_分步衔接.py", title="配对与CBE", icon="🧪"),
]
st.navigation(pages).run()
