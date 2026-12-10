"""Guided preparation; every durable operation remains an inherited command."""
import copy
import json
import math
from uuid import uuid4

import streamlit as st

from application.calculation_reference_view import ReferenceCalculationService
from application.errors import StaleRevisionError, ValidationError


BASIS_LABELS = {'original_detection_record': '原始检测记录', 'laboratory_statement': '实验室说明',
                'user_formal_review': '用户正式核对', 'temporary_inference': '临时推断'}
SOURCE_LABELS = {'unverified': '来源未核实', 'measured': '原始实测', 'formula_derived': '公式或其他派生'}
MAPPING_KEYS = ('settings', 'column_fields', 'conflict_selections', 'extra_excluded_rows', 'exclusions_acknowledged')


def command():
    return str(uuid4())


def mapping_body(prep):
    return {key: copy.deepcopy(prep['mapping'][key]) for key in MAPPING_KEYS}


def refs_for(prep, ids):
    return [{key: e[key] for key in ('evidence_id', 'source_sha256', 'source_locator')}
            for e in prep['evidence_records'] if e['evidence_id'] in ids]


def clear_checks(draft):
    draft['checks'] = {}
    draft['ack_epoch'] = draft.get('ack_epoch', 0) + 1


def bind(name, render, *, default=None, acknowledge=False):
    """Keep drafts outside widget state so non-rendered controls may be cleaned."""
    values = draft.setdefault('checks' if acknowledge else 'values', {})
    value = values.get(name, default)
    key = prefix + (str(draft.get('ack_epoch', 0)) + ':ack:' if acknowledge else '') + name
    result = render(value, key)
    if not acknowledge and name in values and values[name] != result:
        clear_checks(draft)
    values[name] = copy.deepcopy(result)
    return result


def pick(name, label, options, default=None, **kwargs):
    options = list(options)
    return bind(name, lambda value, key: st.selectbox(label, options,
                index=options.index(value) if value in options else None, key=key, **kwargs), default=default)


def text(name, label, default='', area=False):
    return bind(name, lambda value, key: (st.text_area if area else st.text_input)(label, value=value, key=key), default=default)


def multi(name, label, options, default=(), **kwargs):
    options = list(options)
    return bind(name, lambda value, key: st.multiselect(label, options,
                default=[v for v in value if v in options], key=key, **kwargs), default=list(default))


def ack(name, label):
    return bind(name, lambda value, key: st.checkbox(label, value=bool(value), key=key),
                default=False, acknowledge=True)


def review_controls(name, targets):
    st.caption('只核对本次选中的目标；已有正式确认不会因查看而重新登记。')
    selected = multi(name + '_targets', '本次实际核对目标', targets)
    mode = pick(name + '_mode', '本次记录状态', ['provisional', 'user_confirmed'], 'provisional',
                format_func=lambda x: '临时草稿，仍待核实' if x == 'provisional' else '本次正式确认')
    basis = pick(name + '_basis', '本次依据', BASIS_LABELS, format_func=lambda x: BASIS_LABELS[x])
    reason = text(name + '_reason', '本次原因（至少5字）')
    ids = multi(name + '_refs', '引用已有依据（如适用）', [e['evidence_id'] for e in prep['evidence_records']])
    checked = ack(name + '_checked', '我已核对上述本次目标、选择和依据')
    ready = bool(selected and basis and len(reason.strip()) >= 5 and checked)
    if mode == 'user_confirmed' and basis == 'temporary_inference':
        st.warning('临时推断不能登记为正式确认。')
        ready = False
    return selected, {'review_state': mode, 'basis_type': basis, 'reason': reason,
                      'evidence_refs': refs_for(prep, ids)}, ready


def perform(call):
    try:
        if draft.get('stale') or service.get_project_view().revision_id != draft['revision_id']:
            raise StaleRevisionError('此编辑版本已过期，拒绝覆盖新版本；请重新读取后核对。')
        result = call()
        ctx['last_read_revision'] = result.revision_id
        ctx['drafts'].clear()
        ctx['notice'] = ('warning', '操作已阻断，未产生成功计算结果。') if result.outcome == 'blocked' else (
            'success', '已复用已保存结果，审计未重复。' if result.reused else '本次操作已保存；请按下一步提示继续。')
        st.rerun()
    except Exception as exc:
        st.error(f'未保存：{type(exc).__name__}：{exc}；已保存版本保持原状，请核查项目状态。')


def render_references():
    with st.expander('非离子参考指标：原值、单位与来源（只读）'):
        projection = service.get_non_ion_reference_view(bid, expected_revision=view.revision_id)
        st.caption(projection['notice'])
        st.caption('TEMP确认仅用于来源/单位登记，不代表温度合理性检查。本版未接入QC。单位修改请进入“单位与来源”。')
        rows = projection['records']
        if not rows:
            st.info('尚无已映射非离子记录；请先指定指标，未映射指标不会自动获配单位。')
            return
        ordered = sorted(rows, key=lambda r: (r['metric'], r['sample_id'] or '', r['excel_row']))
        st.dataframe([{k: r[k] for k in ('reference_id', 'sample_id', 'metric', 'cell', 'raw_text',
            'unit_selection', 'effective_unit', 'unit_review_state', 'source_nature_review_state', 'row_included')}
                      for r in ordered], hide_index=True)
        ids = [r['reference_id'] for r in ordered]
        chosen = st.selectbox('参考详情（按原单元格标识选择，排序不改变定位）', ids, index=None,
            format_func=lambda rid: next(r['metric'] + ' · ' + r['cell'] + ' · ' + (r['sample_id'] or '无样品编号')
                                        for r in ordered if r['reference_id'] == rid), key=prefix + 'reference')
        if chosen:
            st.json(service.get_non_ion_reference_details(bid, chosen, expected_revision=view.revision_id))


def cleaning_blockers(data, policy):
    """Do not publish the frozen cleaner's known no-value BDL/measured legacy case."""
    blockers = []
    interpretations = data['preparation'].get('interpretations', {})
    units = {d['metric_selection']: d['effective']['unit'] for d in data['preparation']['input_declarations']}
    for t in data['trace_records']:
        if t['formula'] is not None:
            continue
        meaning = interpretations.get(t['trace_id'], {}).get('meaning')
        if meaning == 'invalid_result':
            continue
        marker = t['marker_type']
        is_nd = marker in ('nd_en', 'nd_zh') or (marker == 'dash' and meaning == 'nd')
        limit = policy['limits'].get(t['trace_id'])
        valid_limit = (isinstance(limit, dict) and type(limit.get('value')) in (int, float)
            and math.isfinite(limit['value']) and limit['value'] > 0
            and limit.get('unit') == units.get(t['ion']) and units.get(t['ion']) is not None)
        if marker == 'unknown_limit' or (is_nd and (policy['method'] == 0 or not valid_limit)) or (
                meaning == 'detected_below_quantification' and marker == 'less_than'):
            blockers.append(t['cell_address'] + '：无可安全发布的数值BDL；保留原文，当前清洗阻断，不能标成实测。')
    return blockers


st.title('输入准备')
ctx = st.session_state.get('hydro_guided_context', {})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在左侧新建或打开本版本项目。')
    st.stop()
service = ReferenceCalculationService.open_project(ctx['project_path'], actor=ctx['actor'])
view = service.get_project_view()
if view.state is None or view.project_id != ctx.get('project_id'):
    st.error('项目身份或证据不可核验；不能继续输入。')
    st.stop()
if ctx.get('_page') != 'prepare':
    for d in ctx.get('drafts', {}).values():
        clear_checks(d)
    ctx['_page'] = 'prepare'
if ctx.get('notice'):
    level, notice = ctx.pop('notice')
    if level == 'warning':
        st.warning(notice)
    else:
        st.success(notice)
with st.expander('添加原始Excel', expanded=not view.state['batches']):
    source = st.text_input('原始Excel完整路径', key='guided_source')
    if st.button('登记只读原件副本', key='guided_register', disabled=not view.writes_allowed or not source.strip()):
        try:
            result = service.register_source(source.strip(), command_id=command(), expected_revision=view.revision_id)
            ctx['last_read_revision'] = result.revision_id
            ctx['notice'] = ('success', '原件副本已登记；请在左侧明确选择并采用工作批次。')
            st.rerun()
        except Exception as exc:
            st.error(f'登记未完成：{exc}')
bid = ctx.get('batch_id')
if bid not in view.state['batches']:
    st.info('下一步：在左侧选择并采用工作批次。不会自动选用第一批数据。')
    st.stop()
batch = view.state['batches'][bid]
data = service.get_preparation_view(bid)
if data['revision_id'] != view.revision_id:
    st.error('读取期间版本变化；请重新读取。')
    st.stop()
prep = data['preparation']
step = st.radio('当前任务', ['结构与字段', '单位与来源', '清洗'], horizontal=True,
                index=['结构与字段', '单位与来源', '清洗'].index(ctx.get('prepare_step', '结构与字段')), key='guided_step')
scope = f"{view.project_id}:{bid}:{view.revision_id}"
draft = ctx.setdefault('drafts', {}).setdefault(scope, {'project_id': view.project_id, 'batch_id': bid,
    'revision_id': view.revision_id, 'actor': ctx['actor'], 'values': {}, 'checks': {}, 'stale': False})
if ctx.get('prepare_step') != step:
    clear_checks(draft)
ctx['prepare_step'] = step
prefix = 'gp:' + scope + ':' + step + ':'
st.caption('当前任务：' + step + ' · 版本 ' + view.revision_id[:8])
st.write('已保存步骤状态', prep['steps'])
if not view.writes_allowed:
    st.error('项目锁写：' + '；'.join(view.blockers))

if step == '结构与字段':
    st.info('完成条件：明确工作表、样品列、字段、冲突与排除行，再分别核对结构和指标。下一步：单位与来源。')
    sheets = service.list_source_sheets(bid)
    saved_sheet = batch.get('import_parse', {}).get('snapshot', {}).get('sheet')
    sheet = pick('sheet', '工作表（请明确选择）', sheets, saved_sheet)
    if st.button('解析所选工作表', key=prefix + 'parse', disabled=not view.writes_allowed or sheet is None):
        perform(lambda: service.parse_source(bid, sheet, command_id=command(), expected_revision=view.revision_id))
    if 'import_parse' not in batch:
        st.info('未完成原因：尚未解析工作表。')
        st.stop()
    snapshot = batch['import_parse']['snapshot']
    saved = prep.get('mapping') or {}
    settings = saved.get('settings', {})
    st.caption(f"原表 {snapshot['max_row']} × {snapshot['max_column']}；原值不换算。")
    st.caption('纵向/多行表头请先手动指定范围；仍不适配时，另存副本整理为每行一个样品并重导入，保留原件。')
    with st.expander('工作表结构', expanded=not saved):
        header = pick('header', '表头行', range(1, snapshot['max_row'] + 1), settings.get('header_row', 1))
        start = pick('start', '数据起始行', range(1, snapshot['max_row'] + 1), settings.get('data_start_row', min(2, snapshot['max_row'])))
        end = pick('end', '数据结束行', range(1, snapshot['max_row'] + 1), settings.get('data_end_row', snapshot['max_row']))
        sample = pick('sample', '样品编号列（不自动猜测）', range(1, snapshot['max_column'] + 1), settings.get('sample_column'))
        unit_row = pick('unitrow', '单位行（无则留空）', [None, *range(1, snapshot['max_row'] + 1)], settings.get('unit_row'))
        marks = bind('marks', lambda v, k: st.checkbox('原表存在有含义的格式标记', value=v, key=k),
                     default=settings.get('format_marks_reported', False))
    if sample is None:
        st.warning('未完成原因：请手动指定样品列，以其非空性确定候选样品行。')
        st.stop()
    body = {'settings': {'header_row': header, 'data_start_row': start, 'data_end_row': end,
            'sample_column': sample, 'unit_row': unit_row, 'format_marks_reported': marks},
            'column_fields': {}, 'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': False}
    try:
        proposal = service.preview_mapping(bid, body['settings'])
        with st.expander('逐列指定字段', expanded=not saved):
            for col in proposal['columns']:
                body['column_fields'][str(col['column'])] = None if col['column'] == sample else pick(
                    'metric' + str(col['column']), f"{col['letter']} · {col['header']}（空白=参考列）",
                    service.get_preparation_options()['fields'], saved.get('column_fields', {}).get(str(col['column']), col['field']))
        proposal = service.preview_mapping(bid, body['settings'], column_fields=body['column_fields'])
        for group in proposal['conflicts']:
            choice = pick('conflict' + group['field'], '冲突 ' + group['field'] + '：逐组选输入列（0=全部参考）',
                          [0, *group['columns']], saved.get('conflict_selections', {}).get(group['field']))
            if choice is not None:
                body['conflict_selections'][group['field']] = choice
            st.caption('比值建议只提示换算关系，不证明 mmol/L 或 meq/L，也不证明来源；必须明确选择。')
            st.json(group.get('suggestions', []))
        for warning in proposal['warnings']:
            st.warning(warning)
        st.caption(proposal['format_notice'])
        st.dataframe([{'row': r['row'], 'reason': r['reason'], '原始内容': json.dumps(r.get('values', []), ensure_ascii=False, default=str)}
                      for r in proposal['excluded_rows']], hide_index=True)
        body['extra_excluded_rows'] = multi('extra', '额外排除的候选样品行（保留原文）', proposal['included_rows'], saved.get('extra_excluded_rows', []))
        body['exclusions_acknowledged'] = ack('structure', '已逐项核对样品范围和全部排除行（含无编号表尾行）')
        preview = service.preview_preparation(bid, body)
        targets = ['结构与排除行', *[f"{d['column_index']}:metric" for d in preview['declarations'] if d['column_role'] == 'input']]
        chosen, rr, ready = review_controls('structure', targets)
        st.caption('单位可暂留未知；本步骤不会确认单位或来源。未提交编辑只在会话内，刷新或关闭可能丢失。')
        if st.button('保存本次结构/指标核对', key=prefix + 'save_structure', disabled=not(view.writes_allowed and ready)):
            body['reviews'] = [{'target': {'axis': 'structure'} if t == '结构与排除行' else
                                {'column': int(t.split(':')[0]), 'axis': 'metric'}, **rr} for t in chosen]
            perform(lambda: service.save_mapping_review(bid, body, command_id=command(), expected_revision=view.revision_id))
    except (ValidationError, StaleRevisionError) as exc:
        st.warning('结构预览未完成：' + str(exc))

elif step == '单位与来源':
    st.info('完成条件：逐列明确单位和来源，并分别核对对应轴。单位未知可以先存草稿。下一步：清洗。')
    if not prep.get('mapping'):
        st.warning('未完成原因：请先保存结构与字段。')
        st.stop()
    declarations = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
    column = pick('declaration', '本次处理的输入列', declarations,
                  format_func=lambda c: declarations[c]['column_letter'] + ' · ' + str(declarations[c]['metric_selection']))
    if column is not None:
        declaration = declarations[column]
        st.write('各轴当前有效状态', declaration['effective'])
        if declaration['metric_selection'] is None:
            st.warning('请先指定指标；未映射指标不提供默认单位。')
        else:
            unit = pick('unit' + str(column), '原始单位（尚未知可留空）', service.get_reference_unit_options(declaration['metric_selection']), declaration['unit_selection'])
            nature = pick('nature' + str(column), '来源性质', SOURCE_LABELS, declaration['source_nature_selection'], format_func=lambda x: SOURCE_LABELS[x])
            if declaration['metric_selection'] == 'TEMP':
                st.caption('TEMP确认仅用于来源/单位登记，不代表温度合理性检查。')
            st.caption('.xlsx/.xlsm可读公式文本与已有缓存；.xls不可判定公式，缓存数值不能当作已核实实测。')
            chosen, rr, ready = review_controls('axes' + str(column), ['unit', 'source_nature'])
            if st.button('保存此列本次核对', key=prefix + 'save_axis', disabled=not(view.writes_allowed and ready)):
                body = mapping_body(prep)
                body.update(declarations={str(column): {'unit_selection': unit, 'source_nature_selection': nature}},
                            reviews=[{'target': {'axis': axis, 'column': column}, **rr} for axis in chosen])
                perform(lambda: service.save_mapping_review(bid, body, command_id=command(), expected_revision=view.revision_id))
    with st.expander('一次填写多个离子列的单位候选（不默认、不含非离子）'):
        ions = [c for c, d in declarations.items() if d['metric_selection'] not in ('TDS', 'pH', 'EC', 'TEMP')]
        selected = multi('bulk_columns', '明确选择适用的离子列', ions)
        bulk_unit = pick('bulk_unit', '批量候选单位', service.get_preparation_options()['units'])
        if st.button('填入本次会话候选', key=prefix + 'bulk', disabled=not(selected and bulk_unit)):
            clear_checks(draft)
            for col in selected:
                draft['values']['unit' + str(col)] = bulk_unit
                st.session_state.pop(prefix + 'unit' + str(col), None)
            st.rerun()
        st.caption('这里只填候选；仍需逐列明确保存与核对，不覆盖未选列。')
    with st.expander('登记真实表注/实验室说明及其精确适用目标'):
        target_kind = pick('ev_target_kind', '依据核对目标', ['列来源性质', '原始标记含义'])
        source_file = text('ev_file', '依据原件完整路径（当前Excel可填 batch_source）')
        kind = pick('ev_kind', '说明类型', ['report_note', 'laboratory_statement', 'data_dictionary'])
        excerpt = text('ev_excerpt', '原文片段及来源链说明', area=True)
        locator = text('ev_locator', '原文位置（单元格/页码/条目）')
        cols = multi('ev_columns', '实际适用列', range(1, batch['import_parse']['snapshot']['max_column'] + 1))
        rows = multi('ev_rows', '实际适用样品行', prep['mapping']['included_rows'])
        target_col = pick('ev_column', '本次核对来源列', declarations) if target_kind == '列来源性质' else None
        traces = {t['trace_id']: t for t in data['trace_records']}
        tid = pick('ev_trace', '本次解释原始格', traces, format_func=lambda t: traces[t]['cell_address'] + ' · ' + traces[t]['raw_text']) if target_kind == '原始标记含义' else None
        meanings = {'missing': '未测/缺失', 'nd': '未检出', 'not_applicable': '不适用', 'invalid_result': '结果无效', 'detected_below_quantification': '检出但定量不足'}
        meaning = pick('ev_meaning', '原文支持的含义', meanings, format_func=lambda x: meanings[x]) if target_kind == '原始标记含义' else None
        ev_nature = pick('ev_nature', '原文支持的来源性质', SOURCE_LABELS, format_func=lambda x: SOURCE_LABELS[x]) if target_kind == '列来源性质' else None
        mode = pick('ev_mode', '解释状态', ['provisional', 'user_confirmed'], 'provisional')
        basis = pick('ev_basis', '解释依据', BASIS_LABELS, format_func=lambda x: BASIS_LABELS[x])
        reason = text('ev_reason', '解释原因（至少5字）')
        explicit = ack('evidence', '已核对原文、适用范围及本次精确目标')
        target_ready = (target_col is not None and ev_nature is not None) if target_kind == '列来源性质' else (tid is not None and meaning is not None)
        if st.button('保存此项依据及核对', key=prefix + 'evidence_save', disabled=not(view.writes_allowed and source_file and kind and excerpt.strip() and locator.strip() and cols and rows and target_ready and basis and len(reason.strip()) >= 5 and explicit)):
            try:
                info = service.get_evidence_source_info(bid, source_file)
                evidence = {'evidence_id': command(), 'evidence_kind': kind, **info,
                    'applies_to': {'source_sha256': batch['source']['sha256'], 'sheet': batch['import_parse']['snapshot']['sheet'], 'columns': cols, 'rows': rows},
                    'original_excerpt': excerpt, 'source_locator': {'description': locator}}
                body = mapping_body(prep)
                rr = {'review_state': mode, 'basis_type': basis, 'reason': reason,
                      'evidence_refs': [{k: evidence[k] for k in ('evidence_id', 'source_sha256', 'source_locator')}]}
                if target_kind == '列来源性质':
                    body['declarations'] = {str(target_col): {'source_nature_selection': ev_nature}}
                    rr['target'] = {'axis': 'source_nature', 'column': target_col}
                else:
                    rr.update(target={'axis': 'marker', 'trace_id': tid}, decision=meaning)
                body.update(evidence_records=[evidence], reviews=[rr])
                perform(lambda: service.save_mapping_review(bid, body, command_id=command(), expected_revision=view.revision_id))
            except Exception as exc:
                st.error(str(exc))
    render_references()

else:
    st.info('完成条件：当前有效追溯、精确重复来源和完整BDL策略。保存清洗成功后进入“配对与CBE”。报告仍有问题时按具体原因处理。')
    if not prep.get('mapping'):
        st.warning('未完成原因：请先保存结构、字段及各轴核对。')
        st.stop()
    if st.button('建立当前版本追溯', key=prefix + 'traces', disabled=not view.writes_allowed):
        perform(lambda: service.build_trace_artifact(bid, command_id=command(), expected_revision=view.revision_id))
    trace_artifact = prep['artifacts'].get('traces')
    if not trace_artifact or trace_artifact['status'] != 'completed':
        st.warning('未完成原因：追溯尚未建立或已失效，不能提交清洗。')
        render_references()
        st.stop()
    with st.expander('逐项处理重复来源（保留原格）'):
        duplicates = {d['event_id']: d for d in data['duplicate_events']}
        event = pick('dup_event', '重复事件', duplicates, format_func=lambda e: duplicates[e]['sample_id'] + ' · ' + duplicates[e]['ion'])
        choice = pick('dup_choice', '明确选来源或不参与', ['不参与计算', *(duplicates[event]['trace_ids'] if event else [])])
        basis = pick('dup_basis', '重复依据', BASIS_LABELS, format_func=lambda x: BASIS_LABELS[x])
        reason = text('dup_reason', '重复原因（至少5字）')
        explicit = ack('duplicate', '本次仅确认所选重复事件')
        if st.button('保存此重复来源', key=prefix + 'duplicates', disabled=not(view.writes_allowed and event and choice and basis and basis != 'temporary_inference' and len(reason.strip()) >= 5 and explicit)):
            payload = [{'event_id': event, 'selected_trace_id': None if choice == '不参与计算' else choice,
                        'review': {'review_state': 'user_confirmed', 'basis_type': basis, 'reason': reason, 'evidence_refs': []}}]
            perform(lambda: service.confirm_duplicates(bid, payload, command_id=command(), expected_revision=view.revision_id))
    saved_policy = copy.deepcopy(prep['artifacts'].get('cleaning', {}).get('policy', {}))
    candidate = draft.setdefault('policy', {'method': saved_policy.get('method'), 'limits': copy.deepcopy(saved_policy.get('limits', {}))})
    st.subheader('完整BDL策略')
    st.write('已保存策略', saved_policy or '尚无')
    method = pick('method', '本批明确采用的方法', [0, 1, 2], candidate['method'], format_func=lambda x: {0: '0（ND禁止）', 1: 'DL的一半', 2: 'DL'}[x])
    if method != candidate['method']:
        clear_checks(draft)
        candidate['method'] = method
    candidates = {t['trace_id']: t for t in data['trace_records'] if t['marker_type'] in ('nd_en', 'nd_zh') or
                  (t['marker_type'] == 'dash' and prep.get('interpretations', {}).get(t['trace_id'], {}).get('meaning') == 'nd')}
    with st.expander('逐项填写ND界限到本次候选（尚未写入项目）'):
        tid = pick('limit_trace', '本次填写的ND原格', candidates, format_func=lambda t: candidates[t]['cell_address'] + ' · ' + candidates[t]['sample_id'])
        if tid:
            old = candidate['limits'].get(tid, {})
            value = bind('limit_value' + tid, lambda v, k: st.number_input('报告界限（有限正数）', min_value=0.0, value=float(v), key=k), default=old.get('value', 0))
            metric = candidates[tid]['ion']
            unit = pick('limit_unit' + tid, '界限原始单位', service.get_reference_unit_options(metric), old.get('unit'))
            limit_type = pick('limit_type' + tid, '报告界限类型', ['MDL', 'LOD', 'LOQ', 'MQL', 'RL', 'unknown'], old.get('limit_type'))
            ids = multi('limit_refs' + tid, '适用的真实依据', [e['evidence_id'] for e in prep['evidence_records']], [r['evidence_id'] for r in old.get('evidence_refs', [])])
            basis = pick('limit_basis' + tid, '界限依据', [x for x in BASIS_LABELS if x != 'temporary_inference'], old.get('basis_type'), format_func=lambda x: BASIS_LABELS[x])
            reason = text('limit_reason' + tid, '界限原因（至少5字）', old.get('reason', ''))
            if st.button('更新本次候选中的这一项（未保存）', key=prefix + 'candidate_add', disabled=not(value > 0 and math.isfinite(value) and unit and limit_type and ids and basis and len(reason.strip()) >= 5)):
                candidate['limits'][tid] = {'value': value, 'unit': unit, 'limit_type': limit_type,
                    'review_state': 'user_confirmed', 'basis_type': basis, 'reason': reason, 'evidence_refs': refs_for(prep, ids)}
                clear_checks(draft)
                st.rerun()
    remove = multi('remove_limits', '明确从本次策略移除的界限（历史保留）', candidate['limits'])
    if st.button('移出本次候选', key=prefix + 'remove', disabled=not remove):
        for tid in remove:
            candidate['limits'].pop(tid, None)
        draft['values']['remove_limits'] = []
        st.session_state.pop(prefix + 'remove_limits', None)
        clear_checks(draft)
        st.rerun()
    old_limits = saved_policy.get('limits', {})
    st.write('本次完整候选', candidate)
    st.write('保留', [t for t, v in candidate['limits'].items() if old_limits.get(t) == v])
    st.write('新增/更改', [t for t, v in candidate['limits'].items() if old_limits.get(t) != v])
    st.write('明确移除', [t for t in old_limits if t not in candidate['limits']])
    unavailable = [t for t in candidate['limits'] if t not in candidates]
    st.write('无法继续使用（需逐项处理）', unavailable)
    st.warning('这里填写的检出限尚未保存。核对完整策略并执行清洗成功后，才会写入项目。刷新、关闭页面或会话中断可能丢失未提交内容；单纯往返页面不表示已经保存。')
    st.caption('空白不填数；无表注破折号请核实原表注；ND禁止方法0；文字“<检出限”无数值界限不得替代。检测状态独立于替代值。')
    checked = [ack('limit:' + tid, '本次重新核对界限 ' + (candidates.get(tid, {}).get('cell_address') or tid) + ' 及其完整依据') for tid in candidate['limits']]
    all_checked = ack('policy', '已核对本次整体方法、全部保留/新增/移除项及缺界限影响')
    blockers = cleaning_blockers(data, candidate)
    for blocker in blockers:
        st.error(blocker)
    if blockers:
        st.caption('旧清洗器存在无数值BDL仍标measured的遗留情况。本新流程在发布前阻断；本轮不修改旧文件，不假装已修复。')
    if st.button('核对完整策略并执行清洗', key=prefix + 'clean', disabled=not(view.writes_allowed and method is not None and all(checked) and all_checked and not unavailable and not blockers)):
        perform(lambda: service.run_cleaning(bid, copy.deepcopy(candidate), command_id=command(), expected_revision=view.revision_id))
    if data['records']:
        current_rows = [r for r in data['records'] if r['is_current']]
        st.dataframe([{k: r[k] for k in ('sample_id', 'ion', 'raw_text', 'analysis_value', 'effective_unit', 'value_type', 'trace_id')}
                      for r in current_rows], hide_index=True)
        if not current_rows:
            st.warning('清洗结果已失效，不能作为当前正式输入。')
        tids = {t['trace_id']: t for t in data['trace_records']}
        trace = pick('trace_detail', '追溯详情（按原格标识选择）', tids, format_func=lambda t: tids[t]['cell_address'] + ' · ' + tids[t]['sample_id'])
        if trace:
            st.json(service.get_preparation_cell_details(bid, trace, revision_id=view.revision_id))
        st.json(prep['artifacts']['cleaning']['detection_states'])
        st.json(prep['artifacts']['cleaning']['report']['payload'])
    render_references()

st.page_link('pages/5_配对与CBE_分步衔接.py', label='下一步：配对与CBE（仍按正式输入门禁核对）')
