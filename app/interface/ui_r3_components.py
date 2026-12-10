"""Real-data UI projections; no business writes or scientific calculations."""
import streamlit as st
from ui_theme_stage4_r3 import html, tag
from ui_external_inputs import current_registrations, external_metadata
from ui_approved_calculation import current_authorizations, NOTICE

STEPS = ('项目与原件', '结构与字段', '单位与来源', '追溯与问题', '清洗与交接')
SOURCE_LABELS = {'measured': '原始实测', 'formula_derived': '公式派生'}


def progress(current):
    # A step is a location, not proof that previous steps have passed.
    parts = []
    for index, name in enumerate(STEPS):
        if index:
            parts.append('<div class="hc-step-arrow future" aria-hidden="true"><svg viewBox="0 0 100 16" '
                         'preserveAspectRatio="none"><path d="M1 8 H96 M89 2 L96 8 L89 14"/></svg></div>')
        parts.append('<div class="hc-step ' + ('active' if index == current else 'future')
                     + '"><span>' + str(index + 1) + '</span>' + html(name) + '</div>')
    st.markdown('<div class="hc-progress"><div class="hc-progress-head">输入准备 · 当前步骤'
                '<strong>第 ' + str(current + 1) + ' 步 / 第 5 步</strong></div><div class="hc-steps">'
                + ''.join(parts) + '</div></div>', unsafe_allow_html=True)


def declaration_blockers(prep):
    reasons = []
    for d in prep.get('input_declarations', []):
        if d['column_role'] != 'input':
            continue
        for axis, label in (('metric', '指标'), ('unit', '单位'), ('source_nature', '来源')):
            if d['effective'].get(axis) is None:
                reasons.append((d['column_index'], d['column_letter'] + ' · '
                                + str(d['metric_selection'] or '未映射') + '：' + label + '待正式确认'))
    return reasons


def source_cell(batch, declaration, row):
    snapshot = batch.get('import_parse', {}).get('snapshot', {})
    cells = snapshot.get('cells', [])
    if not 1 <= row <= len(cells):
        return None
    return cells[row - 1][declaration['column_index'] - 1]


def render_fields(prep, batch, row, focus, on_focus):
    st.subheader('字段与来源')
    st.caption('点击样例值查看真实原格。来源性质与清洗处理分开显示；选中范围不改变全局门禁。')
    records = {r['cell_address']: r for r in prep.get('_records', [])}
    for d in prep['input_declarations']:
        if d['column_role'] != 'input':
            continue
        cell = source_cell(batch, d, row)
        raw = cell.get('raw_text', '') if cell else ''
        record = records.get(cell['address']) if cell else None
        state = '已确认' if all(d['effective'].get(a) is not None for a in ('metric', 'unit', 'source_nature')) else '待确认'
        adopted = d['column_index'] in prep.get('_adopted_columns', ())
        approved = d['column_index'] in prep.get('_approved_columns', ())
        if adopted:
            state = '已登记·待正式确认'
        if approved:
            state = '已批准用于计算'
        if record and not record.get('is_current'):
            process = '已失效'
        elif record and record.get('is_bdl_replacement'):
            process = 'BDL替代值'
        elif record:
            process = '原值保留' if record.get('value_type') == 'measured' else str(record.get('value_type', '未清洗'))
        else:
            process = '尚未清洗'
        with st.container(border=True):
            cols = st.columns([1.5, 1.3, 1.2, 1.2, 1.1])
            cols[0].write(d['column_letter'] + ' · ' + str(d['metric_selection'] or '未映射'))
            if cols[1].button(raw or '空白', key=f'r3_cell_{d["column_index"]}', width='stretch'):
                on_focus(d['column_index'])
            cols[2].caption(d['effective'].get('unit') or '单位待确认')
            cols[3].markdown(tag('外部处理·用户已采用' if approved else '外部处理·依据未核实' if adopted else SOURCE_LABELS.get(d['effective'].get('source_nature'), '待确认')), unsafe_allow_html=True)
            cols[4].markdown(tag(state), unsafe_allow_html=True)
            st.caption('处理：' + process + (' · 当前查看' if focus == d['column_index'] else ''))


def render_details(service, bid, view, data, batch, column, row):
    st.subheader('追溯详情')
    d = next((d for d in data['preparation']['input_declarations'] if d['column_index'] == column), None)
    if not d:
        st.info('点击左侧字段的数值，查看原始文本和确认记录。')
        return
    cell = source_cell(batch, d, row)
    if not cell:
        st.info('当前行没有可展示的原格。')
        return
    st.markdown('<div class="hc-current"><strong>' + html(d['column_letter']) + ' · '
                + html(d['metric_selection']) + '</strong></div>', unsafe_allow_html=True)
    st.write('文件：' + batch['source']['filename'])
    st.write('工作表：' + d['sheet'] + ' · 单元格：' + cell['address'])
    st.write('原始文本：' + (cell.get('raw_text') or '空白'))
    st.write('原解析值：', cell.get('value'))
    st.write('公式：', cell.get('formula') or '当前读取结果无公式')
    if not d['source_capabilities']['formulas_available']:
        st.warning('此 .xls 读取器不提供公式，不能据此认定为原始实测。')
    st.caption('来源 SHA256：' + batch['source']['sha256'])
    trace = next((t for t in data['trace_records'] if t['excel_column'] == column and t['cell_address'] == cell['address']), None)
    if trace:
        st.json(service.get_preparation_cell_details(bid, trace['trace_id'], revision_id=view.revision_id), expanded=False)
    else:
        st.info('尚未建立此离子格的追溯对象；这里展示原件快照，不冒充已保存 trace。')
    with st.expander('逐轴确认与来源依据'):
        st.json({'effective': d['effective'], 'axis_reviews': d['axis_reviews'],
                 'reviews': [r for r in data['preparation']['review_records'] if r['review_id'] in d['axis_reviews'].values()]})
        st.caption('临时推断保持 provisional；一个审计事件可能关联多个确认目标。')
    registrations = current_registrations(data['preparation'], view.project_id, bid)
    for approval in current_authorizations(data['preparation'],view.project_id,bid):
        if column in approval['columns']:
            st.info(NOTICE)
            st.caption('提供者：'+approval['metadata']['provider']+'；用户批准记录：'+approval['evidence']['evidence_id'])
    for record in registrations:
        if column in record['columns']:
            st.info('来源已登记：' + record['metadata']['provider'] + '提供的外部处理结果；修正依据未独立核实。')
            st.caption('这是采用版本的用户记录，不是原始实测确认，也不是公式修正有效性的证明。')
