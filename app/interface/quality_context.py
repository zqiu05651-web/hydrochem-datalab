"""Read-only assembly from published preparation, never a raw Excel fallback."""
import copy
import math
import hashlib
import pandas as pd
from core.constants import IONS
from core.reporting_basis import BasisError, Observation, basis_options_text, resolve_declaration_basis
from application import storage
from application.errors import ValidationError
from application.confirmation_policy import formal, fingerprint
from application.preparation_workflow import effective_axis, structure_target
from application.preparation_codecs import load_traces, load_cleaning, load_report
from application.calculation_codecs import load_verified
from application.calculation_workflow import artifact_current as analysis_current, check_links
from ui_approved_calculation import current_authorizations, grant_is_synthetic, NOTICE
from quality_models import QCInputContext, MAD_NOTICE


def _source_label(nature, verification, *, synthetic=False, authorized=False):
    # R11：只认结构化声明（nature / source_classification），备注不参与。
    if synthetic or nature in ('synthetic', 'simulated'):
        return '模拟'
    if authorized:
        return '外部处理·公式派生·未独立核实' if nature == 'formula_derived' else '外部处理·未独立核实'
    if nature == 'formula_derived':
        return '公式派生'
    if nature == 'measured':
        return '实测' if verification == 'formal_review' else '声明为实测·未核实'
    return '未核实'


def reference_binding(view, batch_id, raw):
    """批 07：参考格候选的完整绑定身份（项目/批次/采样事件/行/样品/指标/原格）。"""
    return {'project_id': view.project_id, 'batch_id': batch_id,
            'sampling_event_id': f"{batch_id}:row:{raw['physical_row']}",
            'physical_row': raw['physical_row'], 'sample_id': raw['sample_id'],
            'metric': raw['metric'], 'cell': raw['cell'], 'column': raw['column'],
            'source_sha256': raw['source_sha256'], 'sheet': raw['sheet'],
            'reference_id': raw['reference_id']}


def assemble_context(view, batch_id, request, profile, identity,
                     profile_id=None, profile_sha256=None):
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
    bases = {}
    basis_states = {}
    # 批 06 五轴：声明性质/核实/授权/独立性随 QC 输入一起走，
    # 公式派生/模拟/外部参考值不得冒充独立实测互验。
    natures = {}
    nature_states = {}
    review_by_id = {r.get('review_id'): r for r in reviews}
    grant_columns = {c for g in grants for c in g['columns']}
    synthetic_columns = set()
    for g in grants:
        if grant_is_synthetic(g):
            synthetic_columns |= set(g['columns'])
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
        natures[metric] = nature
        _rr = review_by_id.get((d.get('axis_reviews') or {}).get('source_nature')) or {}
        nature_states[metric] = ('not_independently_verified' if d['column_index'] in grant_columns
                                 else 'formal_review' if _rr.get('review_state') == 'user_confirmed'
                                 else 'declared_unverified')
        if metric in IONS:
            # B2: QC 与 CBE 共用同一规范化输入身份；未解析基准阻断 QC。
            resolved = resolve_declaration_basis(
                d, reviews, effective_axis(d, 'reporting_basis', reviews))
            if resolved['blocking']:
                raise ValidationError(
                    f"{d['column_letter']}列 {metric} 报告基准未解析，已阻断 QC："
                    f"{resolved['evidence']}；请声明基准，可选 {basis_options_text(metric)}")
            bases[metric] = resolved['basis']
            basis_states[metric] = resolved['verification_state']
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
    # R01：QC 路径与正式计算统一走 Observation，且按 trace 保留
    # 观测对象——同一 trace 二次规范化被守卫拒绝，不重复乘因子。
    observations_by_trace = {}
    for sample in mapping['sample_ids']:
        for metric, d in selected.items():
            if metric not in IONS:
                continue
            choice = selections.get((sample, metric))
            _col = selected[metric]['column_index']
            record = {'sample_id': sample, 'metric': metric, 'source_unit': units[metric],
                      'reporting_basis': bases.get(metric),
                      'basis_verification_state': basis_states.get(metric),
                      'declared_source_nature': natures.get(metric),
                      'source_verification_state': nature_states.get(metric),
                      'authorization': 'approved_for_calculation' if _col in grant_columns else 'formal_declaration',
                      'synthetic': _col in synthetic_columns,
                      'source_label': _source_label(natures.get(metric), nature_states.get(metric),
                                                    synthetic=_col in synthetic_columns,
                                                    authorized=_col in grant_columns),
                      'independence': ('independent' if natures.get(metric) == 'measured'
                                       and nature_states.get(metric) == 'formal_review'
                                       and _col not in grant_columns
                                       else 'nonindependent_derived' if natures.get(metric) == 'formula_derived'
                                       or _col in grant_columns else 'unknown'),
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
                        observation = observations_by_trace.get(t.trace_id)
                        if observation is None:
                            observation = Observation(
                                metric, value, units[metric], bases[metric])
                            observations_by_trace[t.trace_id] = observation
                        try:
                            audit = observation.normalize(
                                column_label=d['column_letter'],
                                verification_state=basis_states[metric])
                        except BasisError as exc:
                            raise ValidationError(
                                f'{sample}·{metric}重复换算已阻断：{exc}') from exc
                        frame.loc[sample, metric] = audit['normalized_mg_per_l']
                        record.update(
                            normalized_mg_per_l=audit['normalized_mg_per_l'],
                            normalized_meq_per_l=audit['normalized_meq_per_l'],
                            basis_factor_to_ion_mg=audit['factor_to_ion_mg'],
                            basis_conversion_rationale=audit['conversion_rationale'],
                            derived=audit['derived'], identity=audit['identity'])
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
            _col = d['column_index']
            _label = _source_label(natures.get(metric), nature_states.get(metric),
                                   synthetic=_col in synthetic_columns,
                                   authorized=_col in grant_columns)
            raw = {**locator, 'reference_id': rid, 'sample_id': sample, 'metric': metric,
                   'physical_row': row, 'raw_text': cell['raw_text'], 'formula': cell.get('formula'),
                   'original_value': cell.get('value'), 'cached_value': cell.get('cached_value'),
                   'value': value, 'unit': units[metric], 'column': d['column_index'],
                   'declared_source_nature': natures.get(metric),
                   'source_verification_state': nature_states.get(metric),
                   'authorization': 'approved_for_calculation' if _col in grant_columns else 'formal_declaration',
                   'synthetic': _col in synthetic_columns,
                   'source_label': _label,
                   'independence': ('independent' if _label == '实测'
                                    else 'nonindependent_derived' if _label in
                                    ('公式派生', '模拟', '外部处理·公式派生·未独立核实') else 'unknown'),
                   # B01：EC 规范化 µS/cm 与原值/原单位并列，换算链一致。
                   'normalized_us_cm': (value * 1000.0 if metric == 'EC' and units[metric] == 'mS/cm'
                                        and type(value) in (float, int) else
                                        value if metric == 'EC' and units[metric] in ('µS/cm', 'μS/cm', 'uS/cm')
                                        and type(value) in (float, int) else None),
                   'role': 'reference_only' if metric == 'TEMP' else 'unknown'}
            raw['binding'] = reference_binding(view, batch_id, raw)
            references.append(raw)
            grouped.setdefault(sample, []).append(raw)
        for sample, candidates in grouped.items():
            if metric == 'TEMP':
                continue
            setting = profile.get('references', {}).get(sample + '|' + metric, {})
            if setting.get('reference_id'):
                chosen = [r for r in candidates if r['reference_id'] == setting['reference_id']]
                if len(chosen) != 1:
                    # 批 07：配置引用的原格不属于本样品/本指标行时定位拒绝，
                    # 不再静默降为「不唯一」排除（A 样引用 B 格即此类）。
                    elsewhere = [r for r in references
                                 if r['reference_id'] == setting['reference_id']]
                    where = ('；该原格实际属于 ' + '、'.join(
                        f"{r['sample_id']}·{r['metric']}·{r['cell']}（第{r['physical_row']}行）"
                        for r in elsewhere)) if elsewhere else '；该原格不在本批候选参考格中'
                    raise ValidationError(
                        f"QC配置参考格绑定不符：{sample}·{metric} 引用的原格"
                        f"不属于本样品该指标的采样行{where}，请在本样品行内重新选源")
                raw = chosen[0]
                binding = setting.get('binding')
                if binding is not None and binding != raw['binding']:
                    raise ValidationError(
                        f"QC配置参考格绑定摘要不符：{sample}·{metric}·{raw['cell']}"
                        f"（第{raw['physical_row']}行）与保存时绑定不一致，请重新确认选源")
            else:
                chosen = candidates
                if len(chosen) != 1:
                    exclusions.append({'sample_id': sample, 'metric': metric, 'reason': '参考格不唯一，需明确选源'})
                    continue
                raw = chosen[0]
            role = setting.get('role', 'unknown')
            # 批 06：公式派生/模拟/外部批准值不是独立测量，角色设置
            # 不能把它恢复为独立互验；但授权范围内的数值筛查仍可进行，
            # 只明确标注非独立，不静默禁用 QC、也不冒充独立比较。
            raw['independent_comparison_eligible'] = raw.get('independence') == 'independent'
            if raw.get('independence') == 'nonindependent_derived' and role == 'unknown':
                role = 'nonindependent_derived'
            raw['role'] = role
            excluded = setting.get('participates', True) is False or \
                setting.get('role') == 'nonindependent_derived'
            if excluded:
                exclusions.append({'sample_id': sample, 'metric': metric, 'reference_id': raw['reference_id'],
                                   'source_label': raw.get('source_label'),
                                   'reason': setting.get('reason', '') or
                                   f"来源为{raw.get('source_label')}，非独立测量，不能作独立比较"})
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
    _nonindep = sorted({r.get('source_label') for r in references
                        if r.get('independence') == 'nonindependent_derived'} - {None})
    measurement_notice = ('测定独立性未知的参考值仅作数值筛查，不代表独立实验室复测通过'
                          if 'unknown' in roles or not roles else
                          '测量角色由用户对本次QC范围作出确认；软件未独立复测测定方法')
    if _nonindep:
        measurement_notice += ('；本批含非独立来源参考值（' + '、'.join(_nonindep) +
                               '），其 QC 结果仅作数值筛查，不构成独立互验')
    metadata = {'schema': 1, 'project_id': view.project_id, 'batch_id': batch_id,
                'read_revision_id': view.revision_id, 'source_sha256': batch['source']['sha256'],
                'sheet': snapshot['sheet'], 'parse_fingerprint': batch['import_parse']['fingerprint'],
                'branch': branch, 'profile_id': profile_id, 'profile_sha256': profile_sha256,
                'profile_review_state': profile.get('review_state'),
                'sample_ids': list(frame.index), 'sample_row_count': mapping['sample_row_count'],
                'physical_rows': mapping['included_rows'], 'ions': items, 'references': references,
                'rule_input_exclusions': exclusions, 'water_types': water,
                'mad_notice': MAD_NOTICE if set(water) != set(frame.index) else None,
                'cbe_object_id': ca['object_id'] if cbe is not None else None,
                'cbe_notice': None if cbe is not None else '缺少当前有效CBE；相关规则不可评估',
                'external_input_notice': NOTICE if grants else None,
                'external_input_authorizations': copy.deepcopy(grants), 'identity': identity,
                'scope_notice': '部分范围可评估' if any(r['eligibility'] != 'eligible' for r in items) else '已声明范围数值筛查',
                'measurement_notice': measurement_notice}
    qc_units = {metric: ('mg/L' if metric in IONS else unit)
                for metric, unit in units.items()}
    metadata['reporting_bases'] = dict(bases)
    metadata['source_labels'] = {m: _source_label(natures.get(m), nature_states.get(m),
                                                  synthetic=selected[m]['column_index'] in synthetic_columns,
                                                  authorized=selected[m]['column_index'] in grant_columns)
                                 for m in selected}
    metadata['normalized_identity'] = 'ion-basis mg/L (reporting basis applied once)'
    return QCInputContext(metadata, frame, qc_units, traces, cleaning, report, pairing, cbe)
