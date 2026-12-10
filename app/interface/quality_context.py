"""Read-only assembly from published preparation, never a raw Excel fallback."""
import copy
import math
import hashlib
import pandas as pd
from core.constants import IONS
from application import storage
from application.errors import ValidationError
from application.confirmation_policy import formal, fingerprint
from application.preparation_workflow import effective_axis, structure_target
from application.preparation_codecs import load_traces, load_cleaning, load_report
from application.calculation_codecs import load_verified
from application.calculation_workflow import artifact_current as analysis_current, check_links
from ui_approved_calculation import current_authorizations, NOTICE
from quality_models import QCInputContext, MAD_NOTICE


def assemble_context(view, batch_id, request, profile, identity):
    batch = view.state['batches'][batch_id]
    prep = batch.get('preparation', {})
    mapping = prep.get('mapping')
    if not mapping or not prep.get('mapping_valid'):
        raise ValidationError('需要当前有效的正式结构与字段映射')
    reviews = prep['review_records']
    rr = next((r for r in reviews if r['review_id'] == prep.get('structure_review_id')), None)
    if not formal(rr) or rr['target_ref'] != structure_target(batch['import_parse']['snapshot'], mapping, batch['import_parse']['fingerprint']):
        raise ValidationError('结构/排除行尚未正式确认')
    artifacts = prep.get('artifacts', {})
    if any(artifacts.get(k, {}).get('status') != 'completed' for k in ('traces', 'cleaning')):
        raise ValidationError('需要已保存的当前追溯与清洗对象')
    traces = load_traces(artifacts['traces']['value'])
    cleaning = load_cleaning(artifacts['cleaning']['value'])
    report = load_report(artifacts['cleaning']['report'])
    if traces.file_sha256 != batch['source']['sha256']:
        raise ValidationError('追溯来源不符')
    branch = request['branch']
    analysis = batch.get('analysis', {})
    source = analysis.get('artifacts', {}).get(analysis.get('current', {}).get('source_confirmation'))
    if source and source['status'] != 'invalidated' and analysis_current(view.state, source):
        report = load_report(source['report'])
    pairing = None
    if branch == 'corrected':
        pair = analysis.get('artifacts', {}).get(analysis.get('current', {}).get('pairing'))
        if not pair or pair['status'] == 'invalidated' or not analysis_current(view.state, pair):
            raise ValidationError('修正分支需要当前兼容配对对象')
        pairing = check_links(pair, load_report(pair['report']))
        for item in load_report(pair['report']).items:
            report.add(item)
    grants = current_authorizations(prep, view.project_id, batch_id)
    authorized = {c: g['evidence']['evidence_id'] for g in grants for c in g['columns']}
    declarations = [d for d in prep['input_declarations'] if d['column_role'] == 'input']
    selected = {}
    units = {}
    for d in declarations:
        metric = effective_axis(d, 'metric', reviews)
        unit = effective_axis(d, 'unit', reviews)
        nature = effective_axis(d, 'source_nature', reviews)
        external_authorization = d['column_index'] in authorized
        if metric is None or unit is None or (nature is None and not external_authorization):
            raise ValidationError('指标、单位和来源需正式确认或明确外部使用批准')
        if metric in selected:
            raise ValidationError('同指标多列必须明确选源')
        selected[metric] = d
        units[metric] = unit
    if not any(metric in IONS for metric in selected):
        raise ValidationError('尚无正式离子输入')
    frame = pd.DataFrame(float('nan'), index=mapping['sample_ids'],
                         columns=[m for m in selected if m != 'TEMP'], dtype='float64')
    cleaning_by_id = {r.trace_id: r for r in cleaning.records}
    if len(cleaning_by_id) != len(cleaning.records):
        raise ValidationError('清洗trace不唯一')
    states = {r['trace_id']: r for r in artifacts['cleaning']['detection_states']}
    selections = {(r['sample_id'], r['ion']): r for r in prep['selected_source_index']}
    if len(selections) != len(prep['selected_source_index']):
        raise ValidationError('选源索引不唯一')
    items, references, exclusions = [], [], []
    for sample in mapping['sample_ids']:
        for metric, d in selected.items():
            if metric not in IONS:
                continue
            choice = selections.get((sample, metric))
            record = {'sample_id': sample, 'metric': metric, 'source_unit': units[metric],
                      'analysis_value': None, 'selected_trace_id': None, 'eligibility': 'pending_source',
                      'reason': '未明确选择来源', 'detection_state': None}
            if choice and choice['state'] != 'awaiting_confirmation':
                found = [t for t in traces.records if t.trace_id == choice['selected_trace_id']]
                if choice['state'] == 'explicitly_excluded':
                    record.update(eligibility='missing', reason='来源已明确排除')
                elif len(found) != 1 or found[0].excel_column != d['column_index']:
                    raise ValidationError('选源与当前正式列/trace不一致')
                else:
                    t = found[0]
                    clean = cleaning_by_id.get(t.trace_id)
                    if clean is None or clean.effective_unit != units[metric]:
                        raise ValidationError('清洗记录缺失或有效单位不符')
                    value = clean.analysis_value
                    valid = type(value) in (float, int) and math.isfinite(value) and value >= 0
                    record.update(selected_trace_id=t.trace_id, physical_row=t.excel_row,
                                  source_sha256=traces.file_sha256, sheet=t.sheet, cell=t.cell_address,
                                  raw_text=t.raw_text, formula=t.formula, analysis_value=value if valid else None,
                                  value_type=clean.value_type, is_bdl_replacement=clean.is_bdl_replacement,
                                  detection_state=copy.deepcopy(states.get(t.trace_id)),
                                  eligibility='eligible' if valid else 'missing', reason='' if valid else '无可用分析数值')
                    if valid:
                        frame.loc[sample, metric] = value
            items.append(record)
    snapshot = batch['import_parse']['snapshot']
    for metric, d in selected.items():
        if metric in IONS:
            continue
        grouped = {}
        for row in mapping['included_rows']:
            cell = snapshot['cells'][row-1][d['column_index']-1]
            sample = snapshot['cells'][row-1][mapping['settings']['sample_column']-1]['raw_text'].strip()
            locator = {'source_sha256': batch['source']['sha256'], 'sheet': snapshot['sheet'], 'cell': cell['address']}
            rid = hashlib.sha256(storage.canonical_bytes(locator)).hexdigest()
            value = cell.get('cached_value') if cell.get('is_formula') else cell.get('value')
            raw = {**locator, 'reference_id': rid, 'sample_id': sample, 'metric': metric,
                   'physical_row': row, 'raw_text': cell['raw_text'], 'formula': cell.get('formula'),
                   'original_value': cell.get('value'), 'cached_value': cell.get('cached_value'),
                   'value': value, 'unit': units[metric], 'column': d['column_index'],
                   'role': 'reference_only' if metric == 'TEMP' else 'unknown'}
            references.append(raw)
            grouped.setdefault(sample, []).append(raw)
        for sample, candidates in grouped.items():
            if metric == 'TEMP':
                continue
            setting = profile.get('references', {}).get(sample + '|' + metric, {})
            chosen = [r for r in candidates if r['reference_id'] == setting.get('reference_id')] if setting.get('reference_id') else candidates
            if len(chosen) != 1:
                exclusions.append({'sample_id': sample, 'metric': metric, 'reason': '参考格不唯一，需明确选源'})
                continue
            raw = chosen[0]
            role = setting.get('role', 'unknown')
            raw['role'] = role
            excluded = setting.get('participates', True) is False or role == 'nonindependent_derived'
            if excluded:
                exclusions.append({'sample_id': sample, 'metric': metric, 'reference_id': raw['reference_id'],
                                   'reason': setting.get('reason', '') or '已确认非独立派生，不能作独立比较'})
            value = raw['value']
            if not excluded and type(value) in (float, int) and math.isfinite(value):
                frame.loc[sample, metric] = value
    cbe = None
    ca = analysis.get('artifacts', {}).get(analysis.get('current', {}).get('cbe'))
    if (ca and ca['kind'] == 'cbe' and ca['status'] == 'completed' and ca['outcome'] == 'completed'
            and ca['branch'] == branch and analysis_current(view.state, ca)):
        candidate = load_verified(ca['value'])
        if set(candidate.cbe.index) == set(frame.index):
            cbe = candidate
    water = profile.get('water_types', {}) if profile.get('review_state') == 'user_confirmed' else {}
    roles = {v.get('role', 'unknown') for v in profile.get('references', {}).values()}
    measurement_notice = ('测定独立性未知的参考值仅作数值筛查，不代表独立实验室复测通过'
                          if 'unknown' in roles or not roles else
                          '测量角色由用户对本次QC范围作出确认；软件未独立复测测定方法')
    metadata = {'schema': 1, 'project_id': view.project_id, 'batch_id': batch_id,
                'read_revision_id': view.revision_id, 'source_sha256': batch['source']['sha256'],
                'sheet': snapshot['sheet'], 'parse_fingerprint': batch['import_parse']['fingerprint'],
                'branch': branch, 'sample_ids': list(frame.index), 'sample_row_count': mapping['sample_row_count'],
                'physical_rows': mapping['included_rows'], 'ions': items, 'references': references,
                'rule_input_exclusions': exclusions, 'water_types': water,
                'mad_notice': MAD_NOTICE if set(water) != set(frame.index) else None,
                'cbe_object_id': ca['object_id'] if cbe is not None else None,
                'cbe_notice': None if cbe is not None else '缺少当前有效CBE；相关规则不可评估',
                'external_input_notice': NOTICE if grants else None,
                'external_input_authorizations': copy.deepcopy(grants), 'identity': identity,
                'scope_notice': '部分范围可评估' if any(r['eligibility'] != 'eligible' for r in items) else '已声明范围数值筛查',
                'measurement_notice': measurement_notice}
    return QCInputContext(metadata, frame, units, traces, cleaning, report, pairing, cbe)
