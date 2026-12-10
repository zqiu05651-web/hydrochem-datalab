"""Bulk UI payloads and orchestration of the existing, audited commands.

No repository writes, new scientific rules, replacement values or conversions.
"""
import copy
import math
from uuid import uuid4

from core.constants import IONS
from .calculation_reference_view import ReferenceCalculationService
from .errors import StaleRevisionError, ValidationError

MAPPING_KEYS = ('settings', 'column_fields', 'conflict_selections',
                'extra_excluded_rows', 'exclusions_acknowledged')
REFERENCE_METRICS = ('TDS', 'EC', 'pH', 'TEMP')


def mapping_body(mapping):
    return {key: copy.deepcopy(mapping[key]) for key in MAPPING_KEYS}


def structure_review(preview):
    mapping = preview['mapping']
    if mapping['blockers'] or not mapping['exclusions_acknowledged']:
        raise ValidationError('请解决字段冲突并明确核对样品范围与排除行')
    result = mapping_body(mapping)
    control = {'review_state': 'user_confirmed', 'basis_type': 'user_formal_review',
               'reason': '用户在批量预览中核对样品范围、排除行和所列指标；不确认单位或来源',
               'evidence_refs': []}
    result['reviews'] = [{'target': {'axis': 'structure'}, **copy.deepcopy(control)}]
    result['reviews'].extend({'target': {'column': d['column_index'], 'axis': 'metric'},
                             **copy.deepcopy(control)}
                            for d in preview['declarations'] if d['column_role'] == 'input')
    return result


def declaration_rows(prep):
    return [{'column': d['column_index'], '列': d['column_letter'],
             '原表头': d['original_header'], '指标': d['metric_selection'],
             '已确认单位': d['effective']['unit'],
             '已确认来源': d['effective']['source_nature'],
             '公式格数': len(d['source_observations']['formula_rows']),
             '来源能力': '可读取公式' if d['source_capabilities']['formulas_available'] else '公式不可判定'}
            for d in prep['input_declarations'] if d['column_role'] == 'input']


def bulk_review(prep, columns, units, source_nature=None, evidence_refs=()):
    """Build one existing save_mapping_review payload after UI acknowledgement.

    None means leave the existing declaration untouched, never infer a unit.
    Each changed/unconfirmed axis receives its own normal review record.
    """
    if not isinstance(columns, list) or not columns or any(type(c) is not int for c in columns):
        raise ValidationError('请明确选择本次适用列')
    if len(set(columns)) != len(columns):
        raise ValidationError('适用列不能重复')
    declarations = {d['column_index']: d for d in prep['input_declarations']
                    if d['column_role'] == 'input'}
    if not set(columns) <= set(declarations):
        raise ValidationError('适用列不属于当前映射的输入列')
    if not isinstance(units, dict) or set(units) - set(columns):
        raise ValidationError('单位声明必须定位本次适用列')
    if source_nature is None and not any(value is not None for value in units.values()):
        raise ValidationError('本次尚未明确选择单位或来源；未知项仍待核实，未保存为正式确认')
    if source_nature not in (None, 'measured', 'formula_derived'):
        raise ValidationError('待核实不能登记为正式来源；可只确认单位')
    if not isinstance(evidence_refs, (list, tuple)) or any(not isinstance(r, dict) for r in evidence_refs):
        raise ValidationError('来源依据必须引用已有结构化记录')
    result = mapping_body(prep['mapping'])
    result.update(declarations={}, reviews=[])
    for column in columns:
        d = declarations[column]
        unit = units.get(column)
        if unit is not None and unit not in ReferenceCalculationService.get_reference_unit_options(d['metric_selection']):
            raise ValidationError(f"{d['column_letter']}列单位不适用当前指标")
        if source_nature == 'measured' and d['source_observations']['formula_rows']:
            raise ValidationError(f"{d['column_letter']}列含公式，不能批量确认为原始实测；请单独核对来源")
        if source_nature == 'formula_derived' and not evidence_refs:
            raise ValidationError('派生来源需要实际依据；单位可以先单独批量确认')
        changes = {}
        for axis, value, selection in (('unit', unit, 'unit_selection'),
                                       ('source_nature', source_nature, 'source_nature_selection')):
            if value is None or (d['effective'][axis] == value and d[selection] == value):
                continue
            changes[selection] = value
            result['reviews'].append({'target': {'axis': axis, 'column': column},
                'review_state': 'user_confirmed', 'basis_type': 'user_formal_review',
                'reason': '用户在批量预览中核对适用列及本次' + axis + '声明：' + str(value),
                'evidence_refs': copy.deepcopy(list(evidence_refs)) if axis == 'source_nature' else []})
        if changes:
            result['declarations'][str(column)] = changes
    return result


def numeric_exceptions(data):
    """Limit the fast path to ordinary numbers; route exceptions to the old UI."""
    problems = []
    for event in data['duplicate_events']:
        problems.append('重复样品来源：' + event['sample_id'] + '/' + event['ion'])
    for t in data['trace_records']:
        cell = t['cell_address']
        if t['formula'] is not None:
            problems.append(cell + '：公式来源需逐项核对')
            continue
        if t['marker_type'] is not None:
            problems.append(cell + '：检测标记需按原规则核对，原文=' + t['raw_text'])
            continue
        try:
            value = float(t['raw_text'].strip())
        except (TypeError, ValueError):
            problems.append(cell + '：空白或非普通数值，保留原文并转逐项核对')
            continue
        if not math.isfinite(value) or value < 0:
            problems.append(cell + '：非法或负数结果需核对')
    return problems


def prepare_numeric_inputs(service, batch_id, *, expected_revision):
    """Use the original trace/cleaning commands; each retains its own commit.

    A failure may leave a successfully saved trace artifact. It never claims
    that the whole chain committed, and never invokes a subsequent command
    after a failure or a concurrent revision change.
    """
    data = service.get_preparation_view(batch_id)
    if data['revision_id'] != expected_revision:
        raise StaleRevisionError('页面版本已变化，请重新读取后核对')
    prep = data['preparation']
    declarations = [d for d in prep['input_declarations'] if d['column_role'] == 'input']
    if not declarations or any(any(d['effective'][axis] is None for axis in ('metric', 'unit', 'source_nature'))
                               for d in declarations):
        raise ValidationError('请先正式确认全部输入列的指标、单位和来源；未知项保持待核实')
    traces = prep['artifacts'].get('traces')
    if not traces or traces['status'] != 'completed':
        result = service.build_trace_artifact(batch_id, command_id=str(uuid4()), expected_revision=expected_revision)
        expected_revision = result.revision_id
        data = service.get_preparation_view(batch_id)
        if data['revision_id'] != expected_revision:
            raise StaleRevisionError('建立追溯后版本已变化，未继续清洗')
    problems = numeric_exceptions(data)
    if problems:
        raise ValidationError('快捷路径仅处理普通数值；请使用逐项核对：' + '；'.join(problems[:12]))
    cleaning = data['preparation']['artifacts'].get('cleaning')
    if not cleaning or cleaning['status'] != 'completed':
        # The fast path contains no BDL markers. Method 1 cannot replace any
        # value here; all nonordinary markers were explicitly routed above.
        result = service.run_cleaning(batch_id, {'method': 1}, command_id=str(uuid4()),
                                      expected_revision=expected_revision)
        expected_revision = result.revision_id
    preview = service.preview_calculation_inputs(batch_id, 'raw', expected_revision=expected_revision)
    if service.get_project_view().revision_id != expected_revision:
        raise StaleRevisionError('读取换算结果期间版本已变化，不能展示为当前结果')
    return expected_revision, preview


def meq_rows(preview):
    if not preview['ready']:
        raise ValidationError('正式输入尚未可用，不能将部分换算展示为成功')
    frame = preview['meq']
    if any(metric not in IONS for metric in frame['columns']):
        raise ValidationError('离子当量矩阵出现非离子指标')
    return [{'样品编号': sample, **dict(zip(frame['columns'], row, strict=True))}
            for sample, row in zip(frame['index'], frame['data'], strict=True)]
