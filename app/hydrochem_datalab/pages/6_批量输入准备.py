"""One scope, one set of declarations, one explicit confirmation."""
from uuid import uuid4

import streamlit as st

from application.bulk_preparation import (bulk_review, declaration_rows, mapping_body,
    meq_rows, prepare_numeric_inputs, structure_review)
from application.calculation_reference_view import ReferenceCalculationService
from application.errors import StaleRevisionError, ValidationError


def save(payload):
    if service.get_project_view().revision_id != view.revision_id:
        raise StaleRevisionError('版本已变化，拒绝覆盖；请重新读取后核对')
    if not payload.get('reviews'):
        st.info('这些声明已正式保存，本次没有重复登记。')
        return
    result = service.save_mapping_review(bid, payload, command_id=str(uuid4()),
                                        expected_revision=view.revision_id)
    ctx['last_read_revision'] = result.revision_id
    ctx['drafts'].clear()
    ctx['bulk_notice'] = '已保存本次整组声明；各列仍保留独立核对记录，无需重复填写。'
    st.rerun()


def options(label, values, key, current=None):
    values = list(values)
    return st.selectbox(label, values, index=values.index(current) if current in values else None, key=key)


st.title('批量输入准备')
st.caption('相同情况只填一次。先看适用列和例外，再统一确认。已保存声明会在下表显示。')
ctx = st.session_state.get('hydro_guided_context', {})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在左侧新建或打开本版本项目。旧版项目请使用原入口；本版新建项目重新导入。')
    st.stop()
service = ReferenceCalculationService.open_project(ctx['project_path'], actor=ctx['actor'])
view = service.get_project_view()
if view.state is None or view.project_id != ctx.get('project_id'):
    st.error('项目身份或证据不可核验，不能继续。')
    st.stop()
# Keep the element position stable across the save-triggered rerun. Otherwise
# old widget deltas can survive beside widgets for the new project revision.
notice_slot = st.empty()
notice = ctx.pop('bulk_notice', None)
if notice:
    notice_slot.success(notice)
if not view.writes_allowed:
    st.error('项目已锁写：' + '；'.join(view.blockers))
    st.stop()

bid = ctx.get('batch_id')
with st.expander('1. 导入Excel', expanded=not view.state['batches']):
    source = st.text_input('原始Excel完整路径', key='bulk_source')
    if st.button('导入只读副本', key='bulk_register', disabled=not source.strip()):
        try:
            result = service.register_source(source.strip(), command_id=str(uuid4()), expected_revision=view.revision_id)
            ctx['last_read_revision'] = result.revision_id
            ctx['bulk_notice'] = '只读副本已登记，请在左侧选择并采用工作批次。'
            st.rerun()
        except Exception as exc:
            st.error('导入未完成：' + str(exc))
if bid not in view.state['batches']:
    st.info('在左侧选择刚导入的“当前批次”，再点击“采用所选批次”。')
    st.stop()
batch = view.state['batches'][bid]
data = service.get_preparation_view(bid)
if data['revision_id'] != view.revision_id:
    st.error('读取期间版本变化，请重新读取。')
    st.stop()
prep = data['preparation']
prefix = 'bulk:' + view.project_id + ':' + bid + ':' + view.revision_id + ':' + ctx['actor'] + ':'

with st.expander('2. 工作表、样品范围与字段', expanded=not prep.get('mapping')):
    sheet_names = service.list_source_sheets(bid)
    saved_sheet = batch.get('import_parse', {}).get('snapshot', {}).get('sheet')
    sheet = options('选择工作表', sheet_names, prefix + 'sheet', saved_sheet)
    if st.button('读取工作表', key=prefix + 'parse', disabled=sheet is None):
        try:
            result = service.parse_source(bid, sheet, command_id=str(uuid4()), expected_revision=view.revision_id)
            ctx['last_read_revision'] = result.revision_id
            ctx['drafts'].clear()
            st.rerun()
        except Exception as exc:
            st.error('读取未完成：' + str(exc))
    if 'import_parse' in batch:
        snapshot = batch['import_parse']['snapshot']
        saved = prep.get('mapping') or {}
        settings = saved.get('settings', {})
        st.caption('每行一个样品。无样品编号的行会列为排除候选；原件不修改。')
        a, b, c = st.columns(3)
        header = a.number_input('表头行', min_value=1, max_value=snapshot['max_row'], value=settings.get('header_row', 1), key=prefix + 'header')
        start = b.number_input('数据起始行', min_value=1, max_value=snapshot['max_row'], value=settings.get('data_start_row', min(2, snapshot['max_row'])), key=prefix + 'start')
        end = c.number_input('数据结束行', min_value=1, max_value=snapshot['max_row'], value=settings.get('data_end_row', snapshot['max_row']), key=prefix + 'end')
        sample = options('样品编号列（明确指定）', range(1, snapshot['max_column'] + 1), prefix + 'sample', settings.get('sample_column'))
        unitrow = options('单位行（无则留空）', range(1, snapshot['max_row'] + 1), prefix + 'unitrow', settings.get('unit_row'))
        marks = st.checkbox('原表格式标记有业务含义（颜色等请自行记录）', value=settings.get('format_marks_reported', False), key=prefix + 'marks')
        if sample is not None:
            candidate = {'settings': {'header_row': int(header), 'data_start_row': int(start), 'data_end_row': int(end),
                'sample_column': sample, 'unit_row': unitrow, 'format_marks_reported': marks},
                'column_fields': {}, 'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': True}
            try:
                proposal = service.preview_mapping(bid, candidate['settings'])
                rows = [{'列': col['letter'], '原表头': col['header'], '指标': saved.get('column_fields', {}).get(str(col['column']), col['field']) or '保留为参考列'}
                        for col in proposal['columns'] if col['column'] != sample]
                edited = st.data_editor(rows, hide_index=True, disabled=['列', '原表头'],
                    column_config={'指标': st.column_config.SelectboxColumn('指标', options=['保留为参考列', *service.get_preparation_options()['fields']], required=True)},
                    key=prefix + 'mapping')
                field_by_letter = {r['列']: None if r['指标'] == '保留为参考列' else r['指标'] for r in edited}
                candidate['column_fields'] = {str(col['column']): None if col['column'] == sample else field_by_letter[col['letter']] for col in proposal['columns']}
                proposal = service.preview_mapping(bid, candidate['settings'], column_fields=candidate['column_fields'])
                for group in proposal['conflicts']:
                    choice = options('冲突 ' + group['field'] + '：选择实际输入列（0=全部参考）', [0, *group['columns']], prefix + 'conflict:' + group['field'], saved.get('conflict_selections', {}).get(group['field']))
                    if choice is not None:
                        candidate['conflict_selections'][group['field']] = choice
                    st.caption('比值只能提示换算关系，不能证明单位或实测来源。')
                for warning in proposal['warnings']:
                    st.warning(warning)
                st.caption(proposal['format_notice'])
                candidate['extra_excluded_rows'] = st.multiselect('额外排除的样品行（保留原文）', proposal['included_rows'], default=saved.get('extra_excluded_rows', []), key=prefix + 'extra')
                st.write('无编号等排除候选', proposal['excluded_rows'] or '当前范围没有排除候选')
                preview = service.preview_preparation(bid, candidate)
                st.write('本次样品行数：', preview['mapping']['sample_row_count'])
                st.caption('一次确认本表的结构、样品范围、排除行及上述字段；单位和来源在下一组单独声明。')
                with st.form(prefix + 'structure_form'):
                    acknowledged = st.checkbox('我已核对上述结构、样品范围、全部排除行和字段', key=prefix + 'structure_ack')
                    submit_structure = st.form_submit_button('确认字段，进入整组声明')
                if submit_structure:
                    if not acknowledged:
                        st.warning('请先核对并勾选结构确认。')
                    else:
                        save(structure_review(preview))
            except (ValidationError, StaleRevisionError) as exc:
                st.warning('结构预览未完成：' + str(exc))
            except Exception as exc:
                st.error('本次结构未保存：' + str(exc))
        else:
            st.info('请选择样品编号列，软件不自动猜测。')

if not prep.get('mapping'):
    st.info('完成第2组后，可一次填写全部离子的单位和共同来源。')
    st.stop()

st.subheader('3. 相同情况一次声明')
rows = declaration_rows(prep)
st.dataframe([{k: v for k, v in row.items() if k != 'column'} for row in rows], hide_index=True)
declarations = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
ions = [column for column, d in declarations.items() if d['metric_selection'] not in ('TDS', 'EC', 'pH', 'TEMP')]
formula_columns = [d['column_letter'] for d in declarations.values() if d['source_observations']['formula_rows']]
if formula_columns:
    st.warning('含公式的列：' + '、'.join(formula_columns) + '。可以统一确认单位，来源仍需实际依据；不能统一声明为原始实测。')
st.caption('下表是已保存状态。只有本次选中的列和有明确选择的项目才会改变；留空表示保留当前声明。')
st.caption('未提交的表单内容尚未保存，切页、刷新或关闭可能丢失；只有成功保存的声明才会恢复。')
with st.form(prefix + 'bulk_form'):
    selected = st.multiselect('本次适用列（请核对预览范围）', list(declarations), default=list(declarations),
        format_func=lambda col: declarations[col]['column_letter'] + ' · ' + declarations[col]['metric_selection'], key=prefix + 'columns')
    ion_unit = options('所选离子统一原始单位', service.get_preparation_options()['units'], prefix + 'ion_unit')
    reference_units = {}
    for metric in ('TDS', 'EC', 'pH', 'TEMP'):
        if any(d['metric_selection'] == metric for d in declarations.values()):
            reference_units[metric] = options(metric + '原始单位（仅适用于该指标）', service.get_reference_unit_options(metric), prefix + metric + '_unit')
    nature = st.selectbox('所选列的共同来源', [None, 'measured', 'formula_derived'], index=0,
        format_func=lambda n: {None: '本次不确认来源，保留待核实/已有状态', 'measured': '原始实测（确认所选列均无公式且确属实测）',
                              'formula_derived': '公式或其他派生（需选择真实依据）'}[n], key=prefix + 'nature')
    evidence = st.multiselect('派生来源的已有依据（仅有实际记录时选择）', prep['evidence_records'],
        format_func=lambda e: e['original_excerpt'], key=prefix + 'evidence')
    st.caption('本次依据为“用户正式核对”，核对原因由所选列及声明自动记录；无需每列重复填理由。单位和来源仍分别保存正式记录。')
    acknowledged = st.checkbox('我已核对适用列及本次填写的单位、来源；未确定的项目保持待核实', key=prefix + 'bulk_ack')
    submitted = st.form_submit_button('统一确认并保存所选列')
if submitted:
    if not acknowledged:
        st.warning('请先核对适用列和声明，再勾选确认。')
    else:
        units = {col: reference_units.get(d['metric_selection']) if d['metric_selection'] in reference_units else ion_unit
                 for col, d in declarations.items() if col in selected}
        refs = [{k: e[k] for k in ('evidence_id', 'source_sha256', 'source_locator')} for e in evidence]
        try:
            save(bulk_review(prep, selected, units, nature, refs))
        except Exception as exc:
            st.error('本组未保存：' + str(exc))

st.subheader('4. 下一步：查看离子当量浓度（meq/L）')
st.caption('仅离子参与换算；TDS、EC、pH、温度保留原值和单位。普通数值表复用原追溯、清洗与换算入口，不修改原值。')
st.caption('ND、<限值、破折号、空白、重复来源或公式会转入逐项处理。本快捷路径没有BDL替代，不自动填零。各步骤分别保存，失败时显示已保存状态，不宣称整条流程已完成。')
if st.button('下一步：准备正式输入并查看meq/L', key=prefix + 'prepare'):
    try:
        revision, preview = prepare_numeric_inputs(service, bid, expected_revision=view.revision_id)
        ctx['last_read_revision'] = revision
        if preview['ready']:
            ctx['bulk_result'] = {'project_id': view.project_id, 'batch_id': bid, 'revision_id': revision}
            st.rerun()
        else:
            st.warning('尚未完成：' + '；'.join(preview['reasons']))
    except Exception as exc:
        st.error('尚未完成换算：' + str(exc))
        st.info('先前成功保存的声明/追溯仍保留；请到“逐项处理”核对例外。')
result = ctx.get('bulk_result', {})
if result.get('project_id') == view.project_id and result.get('batch_id') == bid:
    if result.get('revision_id') != view.revision_id:
        st.warning('上游版本已变化，旧换算显示已失效；请重新读取正式输入。')
    else:
        preview = service.preview_calculation_inputs(bid, 'raw', expected_revision=view.revision_id)
        if preview['ready']:
            st.success('当前正式输入已准备好。下表为离子当量浓度，统一单位meq/L。')
            st.dataframe(meq_rows(preview), hide_index=True)
            st.caption('换算由原有模块执行；原始值、单位、单元格和检测状态继续保留。')
        else:
            st.warning('当前输入已不可用：' + '；'.join(preview['reasons']))
st.page_link('pages/4_分步输入准备.py', label='逐项处理例外、表注或ND界限（仅有例外时使用）')
st.page_link('pages/5_配对与CBE_分步衔接.py', label='继续配对与CBE（使用已保存正式输入）')
