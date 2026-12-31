"""Formal source selection and independent unit conversion; never fill missing.

B2: 每列观测带报告基准身份（ion/element_N/CaCO3/titration_alkalinity）。
原始报告值保留在 source_df + provenance 审计记录；规范化离子 mg/L 帧
（normalized_df）是 CBE/QC/图件/SI/论文清单共用的同一输入身份。
表头带非离子基准标记但未正式声明基准 → 阻断（可修复提示指名列与可选值）；
表头无标记的敏感离子按离子基准低置信度身份记录并警告，不静默。
"""
import math
import pandas as pd
from core.constants import IONS
from core.reporting_basis import (
    BasisError, Observation, basis_options_text,
    resolve_declaration_basis,
)
from core.units import convert_dataframe
from .calculation_models import CalculationInputs, CalculationBlocked
from .preparation_codecs import load_traces, load_cleaning, load_report
from .preparation_workflow import effective_axis, structure_target
from .confirmation_policy import formal


def build_inputs(project_id, batch, revision_id, branch, object_id, dependencies, report=None):
    prep = batch.get('preparation', {})
    if not prep.get('mapping_valid') or not prep.get('mapping'):
        raise CalculationBlocked('当前映射无效，请正式核对结构')
    reviews = prep['review_records']
    rr = next((r for r in reviews if r['review_id'] == prep.get('structure_review_id')), None)
    if not formal(rr) or rr['target_ref'] != structure_target(
            batch['import_parse']['snapshot'], prep['mapping'], batch['import_parse']['fingerprint']):
        raise CalculationBlocked('结构或排除行未正式确认；临时推断不能用于计算')
    artifacts = prep['artifacts']
    if any(artifacts.get(k, {}).get('status') != 'completed' for k in ('traces', 'cleaning')):
        raise CalculationBlocked('需要当前有效追溯和清洗对象')
    table = load_traces(artifacts['traces']['value'])
    cleaning = load_cleaning(artifacts['cleaning']['value'])
    detection = report if report is not None else load_report(artifacts['cleaning']['report'])
    if table.file_sha256 != batch['source']['sha256']:
        raise CalculationBlocked('追溯来源文件不符')
    declarations = [d for d in prep['input_declarations'] if d['column_role'] == 'input']
    units, columns, bases, basis_states, warnings = {}, {}, {}, {}, []
    basis_conflicts = {}
    # 批 06 五轴分离：声明性质与核实状态分别记录，核实不定义是否实测。
    natures, nature_states = {}, {}
    review_by_id = {r.get('review_id'): r for r in reviews}
    for d in declarations:
        metric = effective_axis(d, 'metric', reviews)
        unit = effective_axis(d, 'unit', reviews)
        nature = effective_axis(d, 'source_nature', reviews)
        if metric is None or unit is None or nature is None:
            raise CalculationBlocked(f"第{d['column_index']}列指标/单位/来源未正式确认")
        if metric in IONS:
            if metric in units:
                raise CalculationBlocked('同一离子多列未明确选源')
            resolved = resolve_declaration_basis(
                d, reviews, effective_axis(d, 'reporting_basis', reviews))
            if resolved['blocking']:
                raise CalculationBlocked(
                    f"{d['column_letter']}列 {metric} 报告基准未解析，已阻断正式计算："
                    f"{resolved['evidence']}；请在核对步骤为该列声明基准，"
                    f"可选 {basis_options_text(metric)}；未声明前不按离子基准静默换算")
            units[metric], columns[metric] = unit, d['column_index']
            natures[metric] = nature
            _rr = review_by_id.get((d.get('axis_reviews') or {}).get('source_nature')) or {}
            nature_states[metric] = ('formal_review' if _rr.get('review_state') == 'user_confirmed'
                                     else 'declared_unverified')
            bases[metric] = resolved['basis']
            basis_states[metric] = resolved['verification_state']
            # R02：冲突覆盖留痕随 provenance 落盘（无冲突为 None）
            basis_conflicts[metric] = resolved.get('basis_conflict')
            if resolved['verification_state'] == 'default_ion_unreviewed':
                warnings.append(
                    f"{d['column_letter']}列 {metric} 表头无基准标记，"
                    "按以离子计的低置信度身份计算；请在核对步骤逐列确认报告基准")
    if not units:
        raise CalculationBlocked('没有正式离子输入')
    by_trace = {r.trace_id: r for r in cleaning.records}
    if len(by_trace) != len(cleaning.records):
        raise CalculationBlocked('清洗trace不唯一')
    selections = {(s['sample_id'], s['ion']): s for s in prep['selected_source_index']}
    if len(selections) != len(prep['selected_source_index']):
        raise CalculationBlocked('选源索引不唯一')
    samples = prep['mapping']['sample_ids']
    frame = pd.DataFrame(float('nan'), index=samples, columns=list(units), dtype='float64')
    normalized = pd.DataFrame(float('nan'), index=samples, columns=list(units), dtype='float64')
    provenance = []
    states = {s['trace_id']: s for s in artifacts['cleaning']['detection_states']}
    column_letters = {d['metric_selection']: d['column_letter'] for d in declarations}
    active_corrections = {c['trace_id']: c for c in prep.get('corrections', []) if c.get('active')}
    # R01：观测对象按 trace 保留至本次构造结束（不再新建即弃）；
    # 同一 trace 被二次规范化时 Observation 守卫真正触发并阻断，
    # 而不是对同一原始值重复乘基准因子。
    observations_by_trace = {}
    for sample in samples:
        for ion in units:
            choice = selections.get((sample, ion))
            if choice is None or choice['state'] == 'awaiting_confirmation':
                raise CalculationBlocked(f'{sample}/{ion}未明确选择来源')
            try:
                trace = table.query(sample, ion)
            except Exception as exc:
                raise CalculationBlocked(f'{sample}/{ion}来源不唯一') from exc
            if trace is None:
                if choice['state'] != 'explicitly_excluded' or choice['selected_trace_id'] is not None:
                    raise CalculationBlocked('选源排除状态不符')
                raise CalculationBlocked(f'{sample}/{ion}已排除，不能构造完整正式输入')
            if choice['selected_trace_id'] != trace.trace_id or trace.excel_column != columns[ion]:
                raise CalculationBlocked('选源与trace/映射不一致')
            record = by_trace.get(trace.trace_id)
            if record is None or record.effective_unit != units[ion]:
                raise CalculationBlocked('清洗记录/有效单位与声明不一致')
            value = record.analysis_value
            audit = None
            if value is not None:
                if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
                    raise CalculationBlocked(f'{sample}/{ion}包含非法数值')
                frame.loc[sample, ion] = value
                try:
                    # R01：同一 trace 复用同一 Observation 对象；
                    # 首次规范化后对象被消费，二次进入即被守卫拒绝。
                    observation = observations_by_trace.get(trace.trace_id)
                    if observation is None:
                        observation = Observation(
                            ion, value, units[ion], bases[ion])
                        observations_by_trace[trace.trace_id] = observation
                    audit = observation.normalize(
                        column_label=column_letters.get(ion),
                        verification_state=basis_states[ion])
                except BasisError as exc:
                    raise CalculationBlocked(
                        f'{sample}/{ion}重复换算已阻断：{exc}') from exc
                normalized.loc[sample, ion] = audit['normalized_mg_per_l']
            provenance.append({'sample_id': sample, 'ion': ion, 'trace_id': trace.trace_id,
                'file_sha256': table.file_sha256, 'sheet': trace.sheet, 'cell': trace.cell_address,
                'raw_text': trace.raw_text, 'formula': trace.formula,
                'source_unit': units[ion], 'analysis_value': value,
                'value_type': record.value_type, 'is_bdl_replacement': record.is_bdl_replacement,
                'detection_state': states.get(trace.trace_id, {}).get('detection_state'),
                # B2 审计记录：原始值/单位/基准/规范化值/换算依据/核实状态
                'reporting_basis': bases[ion],
                'basis_verification_state': basis_states[ion],
                'basis_conflict': basis_conflicts.get(ion),
                'normalized_mg_per_l': audit['normalized_mg_per_l'] if audit else None,
                'normalized_meq_per_l': audit['normalized_meq_per_l'] if audit else None,
                'basis_factor_to_ion_mg': audit['factor_to_ion_mg'] if audit else None,
                'basis_conversion_rationale': audit['conversion_rationale'] if audit else None,
                'derived': audit['derived'] if audit else False,
                'identity': audit['identity'] if audit else None,
                # 批 06：声明/核实/授权/独立性/采用值五轴（授权轴由批准
                # 计算路径在 ui_approved_calculation 另行标注，不在此冒充）。
                'declared_source_nature': natures.get(ion),
                'source_verification_state': nature_states.get(ion),
                'authorization': 'formal_declaration',
                'independence': ('independent' if natures.get(ion) == 'measured'
                                 and nature_states.get(ion) == 'formal_review'
                                 else 'nonindependent_derived' if natures.get(ion) == 'formula_derived'
                                 else 'unknown'),
                'source_label': ('实测' if natures.get(ion) == 'measured'
                                 and nature_states.get(ion) == 'formal_review'
                                 else '声明为实测·未核实' if natures.get(ion) == 'measured'
                                 else '公式派生' if natures.get(ion) == 'formula_derived'
                                 else '未核实'),
                'original_raw_text': trace.raw_text,
                'original_value': (active_corrections[trace.trace_id].get('original_parsed_value')
                                   if trace.trace_id in active_corrections else value),
                'adopted_value': value,
                'correction': ({'correction_id': active_corrections[trace.trace_id].get('correction_id'),
                                'original_raw_text': active_corrections[trace.trace_id].get('original_raw_text'),
                                'original_value': active_corrections[trace.trace_id].get('original_parsed_value'),
                                'corrected_value': active_corrections[trace.trace_id].get('corrected_value'),
                                'reason': active_corrections[trace.trace_id].get('reason'),
                                'actor': active_corrections[trace.trace_id].get('actor')}
                               if trace.trace_id in active_corrections else None)})
    # C-01 batch 1: unconfirmed total-alkalinity / CO3 overlap is not a
    # formal result. Do not drop CO3, do not treat alkalinity as measured
    # HCO3, and do not add the two columns. Missing CO3 is not overlap;
    # an explicit zero is a present value.
    if bases.get('HCO3') in ('CaCO3', 'titration_alkalinity') and 'CO3' in columns:
        by_pair = {(p['sample_id'], p['ion']): p for p in provenance}
        affected = []
        hco3_decl = next((d for d in declarations if d.get('metric_selection') == 'HCO3'), {})
        co3_decl = next((d for d in declarations if d.get('metric_selection') == 'CO3'), {})
        for sample in samples:
            alk = by_pair.get((sample, 'HCO3'))
            co3 = by_pair.get((sample, 'CO3'))
            if alk is None or co3 is None or co3.get('analysis_value') is None:
                continue
            affected.append(
                f"{sample} 总碱度列{hco3_decl.get('column_letter') or ''} "
                f"表头依据={bases.get('HCO3')} 单位={units.get('HCO3')} "
                f"单元格={alk.get('cell')} 采用值={alk.get('analysis_value')}；"
                f"CO3列{co3_decl.get('column_letter') or ''} 单位={units.get('CO3')} "
                f"单元格={co3.get('cell')} 采用值={co3.get('analysis_value')}")
        if affected:
            raise CalculationBlocked(
                '总碱度与另报 CO3 的覆盖关系未确认，已阻断正式结果，不生成可冒充完整批次的计算：'
                + '；'.join(affected)
                + '。请人工确认计算口径；未确认前不得把总碱度与 CO3 相加或丢弃其中一列')
    meq = convert_dataframe(normalized, {ion: 'mg/L' for ion in units}, 'meq/L')
    return CalculationInputs(project_id, batch['batch_id'], object_id, revision_id, branch,
                             dependencies, frame, units, meq, table, detection,
                             tuple(provenance), normalized_df=normalized,
                             basis_map=dict(bases), basis_warnings=tuple(warnings))
