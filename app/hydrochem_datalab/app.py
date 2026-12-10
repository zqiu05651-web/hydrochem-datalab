"""Batch 1 UI. All business access goes through application.ProjectService."""
from pathlib import Path
import json
import sys
from uuid import uuid4

import pandas as pd
import streamlit as st

from application import ProjectService
from application.errors import ApplicationError, ValidationError


def command():
    return str(uuid4())


def publish(action):
    try:
        result = action()
    except ApplicationError as exc:
        st.error(str(exc))
        return
    st.session_state["notice"] = "已读取已有结果，未重复处理。" if result.reused else "已审计并发布新版本。"
    st.rerun()


def render_table(service, batch, snapshot, prefix, mapping=None):
    st.caption("原始值：白底；原文件公式：浅蓝标记；用户参考列：灰色标签。人工数值修改与BDL替代尚未接入。")
    header_row = st.session_state.get(prefix+"header", mapping["settings"]["header_row"] if mapping else
                                      (snapshot["automatic_layout"]["header_rows"] or [1])[-1])
    names = [f"{c+1} · {snapshot['cells'][header_row-1][c]['raw_text']}" for c in range(snapshot["max_column"])]
    offset = st.number_input("预览起始Excel行", min_value=1, max_value=snapshot["max_row"], value=1,
                             key=prefix+"preview_offset")
    displayed = snapshot["cells"][offset-1:offset+99]
    frame = pd.DataFrame([[c["raw_text"] for c in row] for row in displayed], columns=names,
                         index=range(offset, offset+len(displayed)))
    styles = pd.DataFrame("background-color:white;", index=frame.index, columns=names)
    reference_columns = {c["column"] for c in mapping["columns"] if c["role"].startswith("用户参考列")} if mapping else set()
    for r, row in enumerate(displayed):
        for c, cell in enumerate(row):
            if cell["is_formula"]:
                styles.iloc[r, c] = "background-color:#EAF2FC;"
            elif c+1 in reference_columns:
                styles.iloc[r, c] = "background-color:#ECEFF1;"
            if cell["data_type"] == "n":
                styles.iloc[r, c] += "text-align:right;font-family:Consolas,monospace;"
    left, right = st.columns([3, 2])
    mode = st.radio("追溯选择方式", ["单元格选择（原型）", "选中行＋下拉选列"], key=prefix+"selection_mode", horizontal=True)
    with left:
        selection = st.dataframe(frame.style.apply(lambda _: styles, axis=None), key=prefix+"grid", on_select="rerun", height=380,
            selection_mode="single-cell" if mode.startswith("单元格") else "single-row")
        st.caption("每页最多100行；滚动不改变源文件。列标题是Excel列号，首行内容仍原样显示。")
    with right:
        st.markdown("**原始单元格详情**")
        if mode.startswith("单元格"):
            cells = selection.selection.cells
            location = (offset + cells[0][0], names.index(cells[0][1])+1) if cells else None
        else:
            chosen_col = st.selectbox("详情列", range(1, snapshot["max_column"]+1),
                                      key=prefix+"detail_column")
            rows = selection.selection.rows
            location = (offset + rows[0], chosen_col) if rows else None
        # Accessible alternative for keyboard navigation / platforms without dataframe events.
        with st.expander("按Excel行列定位"):
            row = st.number_input("Excel行", 1, snapshot["max_row"], value=min(2, snapshot["max_row"]), key=prefix+"detail_row")
            col = st.number_input("Excel列", 1, snapshot["max_column"], value=1, key=prefix+"detail_col")
            if st.checkbox("显示指定坐标", key=prefix+"coordinate_enabled"):
                location = (row, col)
        if location:
            details = service.get_cell_details(batch, *location)
            st.write("文件：" + details["file"])
            st.write("Excel坐标：" + details["sheet"] + "!" + details["address"])
            st.caption("原始文本（只读）")
            st.code(details["raw_text"] or "（空值）", language=None)
            st.caption("解析/BDL处理：本批未接入，不生成浓度或替代值。")
            st.write("公式：" + ("此.xls读取器不可核实" if details["is_formula"] is None else
                              details["formula"] if details["is_formula"] else "非公式单元格"))
            st.caption("原始来源引用：" + details["source_ref"])
            with st.expander("来源摘要与批次审计关联"):
                st.json(details, expanded=False)
        else:
            st.info("请点选数值；若原型不可用，切换选中行＋下拉选列，或按坐标定位。")


def render_mapping(service, batch, data, writable):
    snapshot = data["snapshot"]
    prefix = batch + ":" + data["revision_id"] + ":"
    saved = data["mapping"]
    if saved:
        st.success("导入映射已确认；清洗与计算尚未接入，本页完成不代表允许正式计算。")
        st.dataframe(pd.DataFrame(saved["columns"])[["letter", "header", "role", "confirmed_unit", "reference_note"]], hide_index=True)
    render_table(service, batch, snapshot, prefix, saved)
    if saved:
        st.caption(f"已保存设置：样品列={saved['settings']['sample_column']}，单位行={saved['settings']['unit_row'] or '无'}，"
                   f"样品行数={saved['sample_row_count']}，不同样品编号数={len(saved['sample_ids'])}。")
        st.info("下方为编辑草稿；当前已保存版本继续保留。修改后须逐项重新确认，提交成功才发布新版本。")
    st.markdown("**横向版面与样品范围**")
    layout = snapshot["automatic_layout"]
    st.caption(f"识别结果：{layout['layout_type_label']}；仅为建议。若不合适，请明确指定表头行、数据范围和样品列。")
    if layout["layout_type"] != "horizontal":
        st.warning("当前自动版面不能直接采用。可在下方指定横向表头、数据范围和样品列；若为离子逐行的纵向表，请先在原文件副本整理成每行一个样品后重导入。")
    settings = saved["settings"] if saved else {}
    a, b, c, d = st.columns(4)
    with a:
        header = st.number_input("表头行", 1, snapshot["max_row"], value=settings.get("header_row", 1), key=prefix+"header")
    with b:
        start = st.number_input("数据起始行", 1, snapshot["max_row"], value=settings.get("data_start_row", min(header+1, snapshot["max_row"])), key=prefix+"start")
    with c:
        end = st.number_input("数据结束行", 1, snapshot["max_row"], value=settings.get("data_end_row", snapshot["max_row"]), key=prefix+"end")
    with d:
        unit_rows = list(range(1, snapshot["max_row"]+1))
        saved_unit_row = settings.get("unit_row")
        unit_row = st.selectbox("单位行（无则留空）", unit_rows,
                                 index=unit_rows.index(saved_unit_row) if saved_unit_row in unit_rows else None,
                                 key=prefix+"unit_row", placeholder="无单位行")
    labels = {c: f"{c} · {snapshot['cells'][header-1][c-1]['raw_text']}" for c in range(1, snapshot["max_column"]+1)}
    saved_sample = settings.get("sample_column")
    sample = st.selectbox("样品编号列（必须明确选择）", list(labels),
                          index=list(labels).index(saved_sample) if saved_sample in labels else None,
                          format_func=labels.__getitem__, key=prefix+"sample")
    marks = st.checkbox("我在原文件/截图中看到格式标记；其含义另行记录",
                        value=settings.get("format_marks_reported",False), key=prefix+"format_marks")
    settings = dict(header_row=header, data_start_row=start, data_end_row=end, sample_column=sample,
                    unit_row=unit_row, format_marks_reported=marks)
    try:
        initial = service.preview_mapping(batch, settings)
    except ApplicationError as exc:
        st.error(str(exc))
        return
    options = service.get_import_options()
    fields = {str(c["column"]):c["field"] for c in saved["columns"]} if saved else dict(initial["column_fields"])
    conflict_cols = {c for g in initial["conflicts"] for c in g["columns"]}
    with st.expander("核对/更改标准字段映射（未识别列保留参考）"):
        for col in initial["columns"]:
            n = col["column"]
            if n == sample:
                st.caption(labels[n] + " → 样品编号")
            elif col["header"] in options["reference_headers"]:
                st.caption(labels[n] + " → 用户自算参考列；误差保留小数形式，不覆盖")
            elif n in conflict_cols:
                st.caption(labels[n] + f" → {col['field']}（须在下方冲突组逐项选择）")
            else:
                choices = [None, *options["fields"]]
                fields[str(n)] = st.selectbox(labels[n], choices, index=choices.index(fields[str(n)]),
                    format_func=lambda x: x or "用户参考列（保留，不作为输入）", key=prefix+"field_"+str(n))
    proposal = service.preview_mapping(batch, settings, column_fields=fields)
    st.info(proposal["formula_notice"])
    for warning in proposal["warnings"]:
        st.warning(warning)
    st.caption(proposal["format_notice"])
    st.markdown("**逐组解决冲突**")
    selections = {}
    for group in proposal["conflicts"]:
        field = group["field"]
        st.markdown(f"**{field}：" + " / ".join(labels[c] for c in group["columns"]) + "**")
        if group["suggestions"]:
            for hint in group["suggestions"]:
                st.info(f"建议提示：{labels[hint['possible_meq_column']]} 疑似 meq/L。"
                        f"配对数={hint['pairs']}，比值中位数={hint['median_ratio']:.6g}，"
                        f"|z|/M={hint['expected_ratio']:.6g}，相对容差={hint['relative_tolerance']:.0%}。仅提示，不证明单位。")
        else:
            st.caption("有效正数配对不足，或比值未接近 |z|/M；无法给出单位建议。")
        choices = [0, *group["columns"]]
        previous_choice = saved["decisions"]["conflict_selections"].get(field) if saved else None
        choice = st.selectbox(f"{field} 使用哪列？", choices,
            index=choices.index(previous_choice) if previous_choice in choices else None,
            format_func=lambda n: "全部仅作参考（不纳入输入）" if n == 0 else labels[n], key=prefix+"conflict_"+field)
        if choice is not None:
            selections[field] = choice
    st.markdown("**样品与排除行**")
    st.write(f"候选样品行：{len(proposal['included_rows'])}；待确认排除行：{len(proposal['excluded_rows'])}。")
    st.dataframe(pd.DataFrame([{"Excel行": r["row"], "排除原因": r["reason"],
                               "原始值（只读）": json.dumps(r["values"], ensure_ascii=False)}
                              for r in proposal["excluded_rows"]]), hide_index=True)
    previous_extra = saved["decisions"].get("extra_excluded_rows",[]) if saved else []
    extra = st.multiselect("另外明确排除样品候选行（如未识别的平均值行）", proposal["included_rows"],
                           default=[r for r in previous_extra if r in proposal["included_rows"]], key=prefix+"extra_rows")
    st.markdown("**单位确认（不做换算）**")
    bulk = st.selectbox("为选中离子与TDS中缺失的单位一次性设置", options["bulk_units"], index=None,
                        key=prefix+"bulk_unit", placeholder="必须选择，不默认mg/L")
    st.caption("只应用于选中的输入列；参考列原样保留。TDS仅接收mg/L；其他属性请逐列选择。")
    units = {}
    for col in proposal["columns"]:
        field, n = col["field"], col["column"]
        if not field or (field in {g["field"] for g in proposal["conflicts"]} and selections.get(field) != n):
            continue
        if field in ("EC", "pH", "TEMP"):
            choices = {"EC": ["µS/cm", "mS/cm"], "pH": ["无量纲"], "TEMP": ["°C"]}[field]
        else:
            choices = ["mg/L"] if field == "TDS" else list(options["bulk_units"])
        detected = col["detected_unit"]
        saved_unit = saved["decisions"]["units"].get(str(n)) if saved else None
        proposed_unit = (saved_unit if bulk is None and saved_unit in choices else
                         detected if detected in choices else bulk if not col["raw_unit"] and bulk in choices else None)
        if detected in choices and bulk and detected != bulk:
            st.caption(f"注意：{labels[n]} 原表检测为 {detected}，未被批量 {bulk} 覆盖，请核对本列。")
        if col["raw_unit"] and detected not in choices:
            st.warning(f"{labels[n]} 原单位 {col['raw_unit']} 不在本批支持范围，批量设置未覆盖；请核实单位，当前不做换算。")
        override = st.selectbox(labels[n] + " 单位", [None, *choices], index=([None, *choices].index(proposed_unit)),
                               key=prefix+"unit_"+str(n)+":"+str(bulk)+":"+str(field), format_func=lambda u: u or "待明确")
        if override:
            units[str(n)] = override
    review_identity = json.dumps({"proposal": proposal["proposal_id"], "selections": selections,
                                  "units": units, "extra": extra}, sort_keys=True)
    identity_key = prefix+"review_identity"
    if st.session_state.get(identity_key) != review_identity:
        for name in ("mapping_ok", "rows_ok", "units_ok"):
            st.session_state[prefix+name] = False
        st.session_state[identity_key] = review_identity
    mapping_ok = st.checkbox("我已逐组选择并核对字段映射、样品列和范围", key=prefix+"mapping_ok")
    rows_ok = st.checkbox("我已核对排除清单，原始行保留，仅不作为样品输入", key=prefix+"rows_ok")
    units_ok = st.checkbox("我明确确认上述单位；参考列不使用此单位批量设置", key=prefix+"units_ok")
    basis = st.selectbox("确认依据类型", options["basis_types"], index=None, key=prefix+"basis")
    reason = st.text_input("确认原因（至少5字）", key=prefix+"reason")
    decisions = dict(proposal_id=proposal["proposal_id"], conflict_selections=selections, units=units,
        mapping_confirmed=mapping_ok, exclusions_confirmed=rows_ok, units_confirmed=units_ok,
        basis_type=basis, reason=reason, extra_excluded_rows=extra)
    blockers = []
    try:
        service.check_mapping(batch, settings, fields, decisions)
    except ApplicationError as exc:
        blockers.append(str(exc))
    for issue in (*proposal["blockers"], *blockers):
        st.warning(issue)
    if st.button("确认并保存导入映射", disabled=not writable or bool(blockers), key=prefix+"confirm"):
        publish(lambda: service.confirm_mapping(batch, settings, fields, decisions,
            command_id=command(), expected_revision=data["revision_id"]))
    st.button("后续清洗与计算（本批未接入）", disabled=True, key=prefix+"next")


def main():
    st.set_page_config(page_title="HydroChem DataLab", layout="wide")
    st.markdown("<style>.stApp{background:#F4F6F8} h1,h2,h3{color:#0B2A4A} code{font-variant-numeric:tabular-nums}</style>", unsafe_allow_html=True)
    st.title("HydroChem DataLab")
    st.caption("批次1 · 项目 / 原件导入 / 人工映射 | 原始文件只读 | 后续步骤尚未接入")
    st.caption(f"交付目标：Python 3.14.x；当前运行 {sys.version.split()[0]}。仅验证3.14.6。")
    if sys.version_info[:2] != (3, 14):
        st.error("请使用已锁定的Python 3.14环境启动，本版本不声明其他解释器兼容。")
        return
    actor = st.text_input("实际操作者", key="actor")
    path = st.text_input("本机项目目录（源码目录之外）", key="project_path")
    create, open_ = st.columns(2)
    try:
        if create.button("新建项目", key="create_project"):
            ProjectService.create_project(path, actor=actor, command_id=command())
            st.session_state["active_path"] = str(Path(path).resolve())
        if open_.button("打开项目", key="open_project"):
            st.session_state["active_path"] = str(Path(path).resolve())
        if "active_path" not in st.session_state:
            st.info("先新建或打开本机项目，再选择Excel文件。")
            return
        service = ProjectService.open_project(st.session_state["active_path"], actor=actor)
        view = service.get_project_view()
        if notice := st.session_state.pop("notice", None):
            st.success(notice)
        for blocker in view.blockers:
            st.error("已锁写：" + blocker)
        if view.state is None:
            return
        st.write("项目：", view.project_id, "当前版本：", view.revision_id)
        st.caption("工作流：项目已打开 → 原件登记 → 工作表解析 → 待确认/已确认映射 → 清洗/计算未接入")
        source = st.text_input("原始Excel完整路径（支持中文文件名）", key="source_path")
        if st.button("登记原件只读副本", disabled=not view.writes_allowed, key="register_source"):
            publish(lambda: service.register_source(source, command_id=command(), expected_revision=view.revision_id))
        batches = view.state["batches"]
        if not batches:
            st.info("尚未登记原件；本步复制并校验SHA256，不覆盖原始Excel。")
            return
        batch = st.selectbox("当前批次", list(batches), format_func=lambda k: batches[k]["source"]["filename"]+" · "+k[:8], key="batch")
        st.caption("原件SHA256：" + batches[batch]["source"]["sha256"])
        sheets = service.list_source_sheets(batch)
        sheet = st.selectbox("选择工作表", sheets, key="sheet_"+batch)
        if st.button("解析选中工作表", disabled=not view.writes_allowed, key="parse"):
            publish(lambda: service.parse_source(batch, sheet, command_id=command(), expected_revision=view.revision_id))
        if "import_parse" in batches[batch]:
            render_mapping(service, batch, service.get_import_view(batch), view.writes_allowed)
    except ApplicationError as exc:
        st.error(str(exc))
    except OSError as exc:
        st.error(f"文件操作失败，未显示为成功：{exc}。如原件被占用，请关闭Excel后再试。")


if __name__ == "__main__":
    main()
