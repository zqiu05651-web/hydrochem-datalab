"""One scope, one set of declarations, one explicit confirmation."""
from uuid import uuid4

import streamlit as st

from application.bulk_preparation import (bulk_review, declaration_rows, mapping_body,
    meq_rows, prepare_numeric_inputs, structure_review)
from ui_external_inputs import (
    adoption_payload, current_registrations, registered_columns, external_metadata)
from quality_service import QualityService as ReferenceCalculationService
from ui_approved_calculation import current_authorizations, authorization_metadata, NOTICE
from application.errors import StaleRevisionError, ValidationError
from ui_r3_components import STEPS, progress, declaration_blockers, render_fields, render_details
from core.reporting_basis import (BASIS_SENSITIVE_IONS, allowed_bases,
                                  basis_label, resolve_declaration_basis)

import sys as _sys
from pathlib import Path as _Path

_HERE = _Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parents[1] / 'hydrochem_datalab')):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from subpage_layout import page_banner, section_card, status_strip, subpage_css

subpage_css()


def render_external_adoption():
    pending = {c: d for c, d in declarations.items() if d['effective']['source_nature'] is None}
    records = current_registrations(prep, view.project_id, bid)
    saved = registered_columns(prep, view.project_id, bid)
    if saved:
        st.success(f'已登记 {len(saved)} 列外部处理结果；采用版本已保存，修正依据未独立核实。无需逐列重复登记。')
        for record in records:
            with st.expander('查看已保存外部来源：' + record['metadata']['provider']):
                st.write('提供者：' + record['metadata']['provider'] + '（用户转述）')
                st.write('用户说明：' + record['metadata']['user_note'])
                st.write('采用状态：用户已采用此文件版本；修正依据：未独立核实；正式计算授权：未授予。')
                st.caption('文件SHA256：' + record['metadata']['scope']['source_sha256'])
                st.write('适用列：' + '、'.join(declarations[c]['column_letter'] for c in record['columns']))
                st.caption('全部原格摘录已随记录保存，公式和缓存数值保留在原件及导入快照中。')
    with section_card('外部处理结果：整组登记（提供者已处理，但你不知道修正依据时）'):
        if not pending:
            st.caption('当前没有来源待核实列，本入口无需填写且不能覆盖已有正式来源。')
            return
        st.write('适用于师姐、同事或其他提供者交付的处理后浓度。只需核对采用版本和适用范围，不要求你解释不知道的系数。')
        st.info('采用文件版本与核实修正依据分别保存。本登记不会把公式列确认为原始实测，也不会解除正式计算门禁。')
        summary = []
        for column, d in pending.items():
            summary.append({'列': d['column_letter'], '指标': d['metric_selection'],
                            '已保存单位': d['effective']['unit'] or '待确认',
                            '含公式的Excel行': '、'.join(map(str, d['source_observations']['formula_rows'])) or '当前未检测到公式',
                            '登记状态': '已登记，依据未核实' if column in saved else '未登记'})
        st.dataframe(summary, hide_index=True)
        registrable = {c: d for c, d in pending.items() if c not in saved}
        if not registrable:
            st.caption('当前待核实列均已有外部来源登记，无需重复填写。换文件版本后请重新解析并核对范围。')
            return
        with st.form(prefix + 'external_adoption'):
            columns = st.multiselect('本次登记外部处理结果的列', list(registrable),
                default=[c for c in registrable if registrable[c]['metric_selection'] in ions_metrics],
                format_func=lambda c: pending[c]['column_letter'] + ' · ' + pending[c]['metric_selection'],
                key=prefix + 'external_columns', disabled=not pending)
            provider = st.text_input('数据提供者（例如：师姐）', key=prefix + 'external_provider', disabled=not pending)
            note = st.text_area('采用说明（不知道的修正依据可以如实保留未知）',
                value='采用提供者交付的最终浓度；修正依据未独立核实。', key=prefix + 'external_note', disabled=not pending)
            ack = st.checkbox('我确认采用当前文件版本及所选范围，知道这不等于修正依据已核实或正式计算获准',
                key=prefix + 'external_ack', disabled=not pending)
            submit = st.form_submit_button('一次登记所选列的外部来源', disabled=not pending)
        if submit:
            if not ack:
                st.warning('请先核对本次采用的文件版本和适用范围，再勾选确认。')
            else:
                try:
                    payload = adoption_payload(prep, batch, project_id=view.project_id, batch_id=bid,
                        columns=columns, provider=provider, note=note, actor=ctx['actor'])
                    if payload is None:
                        st.info('相同外部来源已登记，本次没有重复写入或增加审计。')
                    else:
                        result = service.save_mapping_review(bid, payload, command_id=str(uuid4()), expected_revision=view.revision_id)
                        ctx['last_read_revision'] = result.revision_id
                        ctx['drafts'].clear()
                        ctx['bulk_notice'] = '外部来源整组登记已保存；修正依据保持未独立核实，原有正式计算门禁保留。'
                        st.rerun()
                except Exception as exc:
                    st.error('外部来源未保存：' + str(exc))



def render_basis_controls(decls, key_suffix):
    """批 B（R02）：基准敏感列逐列基准选择 + 冲突覆盖理由入口。

    必须在表单外渲染：改选基准即时刷新理由框，提交前可见。
    返回 (bases, basis_override_reasons)，键为 column_index；
    理由仅冲突列出现，保存时随声明提交（通用说明不代替）。
    """
    bases, reasons = {}, {}
    sensitive = [d for d in decls
                 if d['metric_selection'] in BASIS_SENSITIVE_IONS]
    if not sensitive:
        return bases, reasons
    st.caption('报告基准：硝酸盐/铵/亚硝酸盐以离子计还是以元素 N 计相差数倍，'
               '总碱度以 CaCO3 计/滴定碱度为派生 HCO3 当量、非实测；'
               '请逐列核对实验室报告口径（随下方统一确认一并保存）。')
    for d in sensitive:
        options = [None, *allowed_bases(d['metric_selection'])]
        current = (d['effective'].get('reporting_basis')
                   or d.get('reporting_basis_selection')
                   or d.get('reporting_basis_suggestion'))
        sel = st.selectbox(
            d['column_letter'] + ' · ' + d['metric_selection'] + ' 报告基准',
            options, index=options.index(current) if current in options else 0,
            format_func=lambda v, m=d['metric_selection']:
                '请选择基准' if v is None else basis_label(m, v),
            key=prefix + 'basis' + key_suffix + str(d['column_index']))
        if sel:
            bases[d['column_index']] = sel
            probe = dict(d)
            probe['reporting_basis_override_reason'] = None
            resolved = resolve_declaration_basis(
                probe, [], effective_basis=sel)
            if resolved['basis_conflict']:
                st.warning(
                    d['column_letter'] + ' 列基准冲突：'
                    + resolved['basis_conflict']['header_evidence']
                    + '，但声明为 ' + basis_label(d['metric_selection'], sel)
                    + '。请改按表头证据声明，或填写覆盖理由说明依据。')
                reasons[d['column_index']] = st.text_input(
                    d['column_letter'] + ' · ' + d['metric_selection']
                    + ' 基准冲突覆盖理由（必填）',
                    value=d.get('reporting_basis_override_reason') or '',
                    key=prefix + 'basisreason' + key_suffix
                    + str(d['column_index']),
                    help='例如：已核对实验室原始记录，表头为误标，'
                         '数值确按所选基准报告。通用说明不能代替此理由。')
    return bases, reasons

def save(payload, next_step=None, notice=None):
    if service.get_project_view().revision_id != view.revision_id:
        raise StaleRevisionError('版本已变化，拒绝覆盖；请重新读取后核对')
    if not payload.get('reviews'):
        st.info('本次所选的单位/声明已保存，没有重复写入；来源仍按已保存状态显示。')
        return
    result = service.save_mapping_review(bid, payload, command_id=str(uuid4()),
                                        expected_revision=view.revision_id)
    ctx['last_read_revision'] = result.revision_id
    ctx['drafts'].clear()
    if next_step:
        ctx['r3_step'] = next_step
        ctx['r3_nav_epoch'] = ctx.get('r3_nav_epoch', 0) + 1
    ctx['bulk_notice'] = notice or '已保存本次整组声明；各列仍保留独立核对记录，无需重复填写。'
    st.rerun()


def options(label, values, key, current=None):
    values = list(values)
    return st.selectbox(label, values, index=values.index(current) if current in values else None, key=key)


def common_unit(declarations):
    values={d['effective']['unit'] for d in declarations}
    return next(iter(values)) if len(values)==1 and None not in values else None


def render_calculation_approval():
    grants=current_authorizations(prep,view.project_id,bid)
    approved={c for g in grants for c in g['columns']}
    if approved:
        st.success(f'已批准 {len(approved)} 列外部结果用于计算；无需补交未知的修正依据。')
        st.caption(NOTICE)
    candidates={c:d for c,d in declarations.items() if c not in approved and (
        d['effective']['source_nature'] is None or d['source_nature_selection']=='formula_derived')}
    if not candidates:
        return
    with section_card('采用师姐提供的结果继续计算（无需编造修正依据）'):
        st.write('这是对使用结果的明确批准。不会把数据标为原始实测，也不代表上游修正依据已核实。')
        provider=next((g['metadata']['provider'] for g in current_registrations(prep,view.project_id,bid)),'')
        appr_bases, appr_reasons = render_basis_controls(
            list(candidates.values()), 'appr:')
        with st.form(prefix+'approve_calculation'):
            cols=st.multiselect('批准用于计算的输入列',list(candidates),default=list(candidates),
                format_func=lambda c:candidates[c]['column_letter']+' · '+candidates[c]['metric_selection'],key=prefix+'approval_columns')
            who=st.text_input('外部结果提供者',value=provider,key=prefix+'approval_provider')
            ion_unit=options('这些离子的最终输入单位',service.get_preparation_options()['units'],prefix+'approval_unit',common_unit([d for d in candidates.values() if d['metric_selection'] in ions_metrics]))
            units={c:ion_unit if d['metric_selection'] in ions_metrics else d['effective']['unit'] for c,d in candidates.items()}
            for metric in ('TDS','pH','EC','TEMP'):
                related=[d for d in candidates.values() if d['metric_selection']==metric]
                if related:
                    unit=options(metric+'最终输入单位',service.get_reference_unit_options(metric),prefix+'approval_'+metric+'_unit',common_unit(related))
                    units.update({d['column_index']:unit for d in related})
            note=st.text_area('采用说明',value='我确认采用提供者交付的处理后结果用于计算；上游修正依据未独立核实。',key=prefix+'approval_note')
            ack=st.checkbox('我明确批准所选结果和单位用于计算；不再重复应用上游修正，结果保留未核实说明',key=prefix+'approval_ack')
            submitted=st.form_submit_button('批准外部结果并继续',key=prefix+'approve_and_continue')
        if submitted:
            try:
                result=service.approve_external_inputs(bid,columns=cols,units={c:units[c] for c in cols},
                    bases={c: appr_bases[c] for c in cols if c in appr_bases},
                    basis_override_reasons={c: appr_reasons[c] for c in cols
                                            if c in appr_reasons},
                    provider=who,note=note,acknowledged=ack,command_id=str(uuid4()),expected_revision=view.revision_id)
                ctx['last_read_revision']=result.revision_id
                ctx['r3_step']=STEPS[4]
                ctx['r3_nav_epoch']=ctx.get('r3_nav_epoch',0)+1
                ctx['bulk_notice']='用户计算使用批准已保存；修正依据保持未独立核实。下一步按原模块准备与换算。'
                st.rerun()
            except Exception as exc:
                st.error('计算使用批准未保存：'+str(exc))


page_banner('水样分析工作台 · R3 整组声明', '输入准备',
            '相同情况只填一次。先看适用列和例外，再统一确认。已保存声明会在下表显示。')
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

step = st.radio('准备步骤', STEPS, index=STEPS.index(ctx.get('r3_step', STEPS[0])),
                horizontal=True, key='r3_step_nav_' + str(ctx.get('r3_nav_epoch', 0)))
ctx['r3_step'] = step
progress(STEPS.index(step))
bid = ctx.get('batch_id')
if step == STEPS[0]:
    with section_card('1. 导入Excel'):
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

if step == STEPS[1]:
    with section_card('2. 工作表、样品范围与字段'):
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
                            save(structure_review(preview), next_step=STEPS[2])
                except (ValidationError, StaleRevisionError) as exc:
                    st.warning('结构预览未完成：' + str(exc))
                except Exception as exc:
                    st.error('本次结构未保存：' + str(exc))
            else:
                st.info('请选择样品编号列，软件不自动猜测。')

if step == STEPS[0]:
    st.success('当前已打开项目；原件和批次以左侧已采用记录为准。')
    st.info('下一步：点击“结构与字段”，读取工作表并核对样品范围。')
    st.stop()
if step == STEPS[1]:
    st.stop()
if not prep.get('mapping'):
    st.info('请先完成“结构与字段”，再进入单位、来源和清洗。')
    st.stop()

# Field focus is scoped to project, batch and revision, never a visible row index.
focus_key = prefix + 'focus'
first = next((d['column_index'] for d in prep['input_declarations'] if d['column_role'] == 'input'), None)
focus = ctx.setdefault('r3_focus', {}).get(focus_key, first)
def focus_column(column):
    ctx['r3_focus'][focus_key] = column
    st.rerun()

if step in (STEPS[2], STEPS[3]):
    row_choices = prep['mapping'].get('included_rows', [])
    if row_choices:
        selected_row = st.selectbox('预览Excel行（原始物理行号）', row_choices, key=prefix+'preview_row')
        left, right = st.columns([1.8, 1], gap='medium')
        with left:
            with st.container(height=410, border=True, key='r3-fields-card'):
                render_fields({**prep, '_records': data['records'],
                    '_adopted_columns': registered_columns(prep, view.project_id, bid),
                    '_approved_columns': {c for g in current_authorizations(prep,view.project_id,bid) for c in g['columns']}},
                    batch, selected_row, focus, focus_column)
        with right:
            with st.container(height=410, border=True, key='r3-trace-card'):
                render_details(service, bid, view, data, batch, focus, selected_row)
    else:
        st.warning('当前没有已纳入的样品行；请返回结构与字段核对。')
    if step == STEPS[3]:
        st.page_link('pages/4_分步输入准备.py', label='处理表注、ND界限或重复等例外')

if step == STEPS[2]:
    st.subheader('相同情况一次声明')
    rows = declaration_rows(prep)
    with section_card('全部已保存声明'):
        st.dataframe([{k: v for k, v in row.items() if k != 'column'} for row in rows], hide_index=True)
    declarations = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
    ions_metrics = set(service.get_preparation_options()['fields']) - {'TDS', 'EC', 'pH', 'TEMP'}
    ions = [column for column, d in declarations.items() if d['metric_selection'] not in ('TDS', 'EC', 'pH', 'TEMP')]
    formula_columns = [d['column_letter'] for d in declarations.values() if d['source_observations']['formula_rows']]
    if formula_columns:
        st.warning('含公式的列：' + '、'.join(formula_columns) + '。可以统一确认单位，来源仍需实际依据；不能统一声明为原始实测。')
    # Keep the surrounding form's position stable when pending sources become
    # confirmed and the registration panel no longer has editable contents.
    with st.container(key='external-adoption-panel'):
        render_external_adoption()
    with st.container(key='external-calculation-approval-panel'):
        render_calculation_approval()
    st.subheader('单位与已核实来源的批量确认')
    st.caption('下表是已保存状态。只有本次选中的列和有明确选择的项目才会改变；留空表示保留当前声明。')
    st.caption('未提交的表单内容尚未保存，切页、刷新或关闭可能丢失；只有成功保存的声明才会恢复。')
    bulk_bases, bulk_reasons = render_basis_controls(
        list(declarations.values()), 'bulk:')
    with st.form(prefix + 'bulk_form'):
        selected = st.multiselect('本次适用列（请核对预览范围）', list(declarations), default=list(declarations),
            format_func=lambda col: declarations[col]['column_letter'] + ' · ' + declarations[col]['metric_selection'], key=prefix + 'columns')
        ion_unit = options('所选离子统一原始单位', service.get_preparation_options()['units'], prefix + 'ion_unit', common_unit([d for d in declarations.values() if d['metric_selection'] in ions_metrics]))
        reference_units = {}
        for metric in ('TDS', 'EC', 'pH', 'TEMP'):
            if any(d['metric_selection'] == metric for d in declarations.values()):
                reference_units[metric] = options(metric + '原始单位（仅适用于该指标）', service.get_reference_unit_options(metric), prefix + metric + '_unit', common_unit([d for d in declarations.values() if d['metric_selection']==metric]))
        forbidden_measured=any(declarations[c]['source_observations']['formula_rows'] or c in registered_columns(prep,view.project_id,bid) or any(c in g['columns'] for g in current_authorizations(prep,view.project_id,bid)) for c in selected)
        nature = st.selectbox('所选列的共同来源', [None,'formula_derived'] if forbidden_measured else [None, 'measured', 'formula_derived'], index=0,
            format_func=lambda n: {None: '本次不确认来源，保留待核实/已有状态', 'measured': '原始实测（确认所选列均无公式且确属实测）',
                                  'formula_derived': '公式或其他派生（需选择真实依据）'}[n], key=prefix + 'nature')
        evidence = st.multiselect('派生来源的已有依据（仅有实际记录时选择）',
            [e for e in prep['evidence_records'] if not external_metadata(e) and not authorization_metadata(e)],
            format_func=lambda e: e['original_excerpt'], key=prefix + 'evidence')
        st.caption('本次依据为“用户正式核对”，核对原因由所选列及声明自动记录；无需每列重复填理由。单位和来源仍分别保存正式记录。')
        acknowledged = st.checkbox('我已核对适用列及本次保存内容；只保存单位不会确认来源', key=prefix + 'bulk_ack')
        units_only = st.form_submit_button('只保存单位（来源保持不变）',key=prefix+'save_units')
        submitted = st.form_submit_button('统一确认并保存所选列')
    if submitted or units_only:
        if not acknowledged:
            st.warning('请先核对适用列和声明，再勾选确认。')
        else:
            units = {col: reference_units.get(d['metric_selection']) if d['metric_selection'] in reference_units else ion_unit
                     for col, d in declarations.items() if col in selected}
            refs = [{k: e[k] for k in ('evidence_id', 'source_sha256', 'source_locator')} for e in evidence]
            try:
                save(bulk_review(prep, selected, units, None if units_only else nature, [] if units_only else refs,
                    bases={} if units_only else {c: bulk_bases[c] for c in selected
                                                 if c in bulk_bases},
                    basis_override_reasons={} if units_only else {
                        c: bulk_reasons[c] for c in selected
                        if c in bulk_reasons}),
                    notice='单位已保存，来源保持原状。外部结果如需计算，请使用“批准外部结果并继续”。' if units_only else None)
            except Exception as exc:
                st.error('本组未保存：' + str(exc))

reasons = declaration_blockers(prep)
with st.container(border=True, key='r3-gate'):
    st.markdown('**正式输入门禁** · ' + str(len(reasons)) + ' 项声明待确认')
    st.caption('核验全部输入列；取消本次适用列不解除阻断。清洗与计算仍须完整预检。')
    adopted = registered_columns(prep, view.project_id, bid)
    if adopted:
        st.info(f'其中 {len(adopted)} 列外部来源已保存，仍缺已核实的修正依据。不是保存失败，无需重新填写；正式计算继续阻断。')
        st.info('若你已决定采用这些结果，返回“单位与来源”，使用“采用师姐提供的结果继续计算”。无需编造修正依据。')
    if reasons:
        with st.container(height=90, border=False, key='r3-gate-reasons'):
            for start in range(0, len(reasons), 3):
                slots = st.columns(3)
                for slot, (column, reason) in zip(slots, reasons[start:start+3]):
                    if slot.button(reason, key=prefix+'blocker:'+str(column)+':'+reason, width='stretch'):
                        ctx['r3_focus'][focus_key] = column
                        ctx['r3_step'] = STEPS[2]
                        ctx['r3_nav_epoch'] = ctx.get('r3_nav_epoch', 0) + 1
                        st.rerun()
    else:
        st.success('全部输入列已满足本版计算使用条件；仍须执行清洗与计算预检。外部数据的修正核验状态单独保留。')
    if step != STEPS[4]:
        if st.button('进入清洗与交接', type='primary', disabled=bool(reasons), key=prefix+'go_handoff'):
            ctx['r3_step'] = STEPS[4]
            ctx['r3_nav_epoch'] = ctx.get('r3_nav_epoch', 0) + 1
            st.rerun()
if step == STEPS[4]:
    st.subheader('清洗与交接：离子当量浓度（meq/L）')
    st.caption('仅离子参与换算；TDS、EC、pH、温度保留原值和单位。普通数值表复用原追溯、清洗与换算入口，不修改原值。')
    st.caption('已明确批准的外部结果可使用原件中的公式缓存接续计算，不再次应用上游修正。ND、<限值、破折号、空白和重复来源仍按原政策处理。各步骤分别保存，失败时显示已保存状态，不自动填零。')
    grants=current_authorizations(prep,view.project_id,bid)
    if grants:
        st.info(NOTICE)
    if st.button('下一步：准备正式输入并查看meq/L', type='primary', key=prefix + 'prepare', disabled=bool(reasons)):
        try:
            revision, preview = (service.prepare_approved_inputs(bid,expected_revision=view.revision_id) if grants
                else prepare_numeric_inputs(service, bid, expected_revision=view.revision_id))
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
