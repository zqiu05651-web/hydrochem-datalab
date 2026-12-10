"""Formal source selection and independent unit conversion; never fill missing."""
import math
import pandas as pd
from core.constants import IONS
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
    units, columns = {}, {}
    for d in declarations:
        metric = effective_axis(d, 'metric', reviews)
        unit = effective_axis(d, 'unit', reviews)
        nature = effective_axis(d, 'source_nature', reviews)
        if metric is None or unit is None or nature is None:
            raise CalculationBlocked(f"第{d['column_index']}列指标/单位/来源未正式确认")
        if metric in IONS:
            if metric in units:
                raise CalculationBlocked('同一离子多列未明确选源')
            units[metric], columns[metric] = unit, d['column_index']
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
    provenance = []
    states = {s['trace_id']: s for s in artifacts['cleaning']['detection_states']}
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
            if value is not None:
                if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
                    raise CalculationBlocked(f'{sample}/{ion}包含非法数值')
                frame.loc[sample, ion] = value
            provenance.append({'sample_id': sample, 'ion': ion, 'trace_id': trace.trace_id,
                'file_sha256': table.file_sha256, 'sheet': trace.sheet, 'cell': trace.cell_address,
                'raw_text': trace.raw_text, 'formula': trace.formula,
                'source_unit': units[ion], 'analysis_value': value,
                'value_type': record.value_type, 'is_bdl_replacement': record.is_bdl_replacement,
                'detection_state': states.get(trace.trace_id, {}).get('detection_state')})
    meq = convert_dataframe(frame, units, 'meq/L')
    return CalculationInputs(project_id, batch['batch_id'], object_id, revision_id, branch,
                             dependencies, frame, units, meq, table, detection, tuple(provenance))
