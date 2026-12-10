"""Independent reference fixtures and read-only contract tests."""
import copy
from uuid import uuid4

import pytest
from openpyxl import Workbook

from application.calculation_reference_view import ReferenceCalculationService
from application.calculation_service import CalculationService
from application.errors import StaleRevisionError, ValidationError
from core.constants import IONS
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import GOLD, IONS as INPUT_IONS, review, command


REFERENCE_UNITS = {'TDS': 'mg/L', 'pH': '无量纲', 'EC': 'µS/cm', 'TEMP': '°C'}


def body_for(svc, bid, *, state='user_confirmed', unknown_units=False):
    snap = svc.get_import_view(bid)['snapshot']
    fields = [*INPUT_IONS, *REFERENCE_UNITS]
    body = {'settings': {'header_row': 1, 'unit_row': None, 'data_start_row': 2,
        'data_end_row': snap['max_row'], 'sample_column': 1},
        'column_fields': {'1': None, **{str(c): metric for c, metric in enumerate(fields, 2)}},
        'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': True,
        'declarations': {}, 'reviews': [{'target': {'axis': 'structure'}, **review(state)}]}
    for c, metric in enumerate(fields, 2):
        body['declarations'][str(c)] = {'unit_selection': None if unknown_units else REFERENCE_UNITS.get(metric, 'mg/L'),
                                      'source_nature_selection': 'measured'}
        for axis in ('metric', 'unit', 'source_nature'):
            mode = 'provisional' if unknown_units and axis == 'unit' else state
            # One command may only contain one review state.
            if not unknown_units or axis != 'unit':
                body['reviews'].append({'target': {'axis': axis, 'column': c}, **review(state)})
    return body


def make_reference_project(runtime, *, rows=None, name=None, formal=True, unknown_units=False, clean=True):
    name = name or '独立 引导 项目 ' + uuid4().hex[:6]
    raw = runtime / (name + ' 中文原始.xlsx')
    book = Workbook(); sheet = book.active; sheet.title = '地下水'
    sheet.append(['样品编号', *INPUT_IONS, *REFERENCE_UNITS])
    for row in rows or [['A', *GOLD, 700, 7.2, 920, 18], ['B', *GOLD, 710, 7.3, 930, 19]]:
        sheet.append(row)
    book.save(raw)
    svc = ReferenceCalculationService.create_project(runtime / name, actor='独立测试者', command_id=command())
    svc.register_source(raw, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    bid = next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid, '地下水', command_id=command(), expected_revision=svc.get_project_view().revision_id)
    body = body_for(svc, bid, state='user_confirmed' if formal else 'provisional', unknown_units=unknown_units)
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    if formal:
        svc.build_trace_artifact(bid, command_id=command(), expected_revision=svc.get_project_view().revision_id)
        if clean:
            svc.run_cleaning(bid, {'method': 1}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    return svc, bid, raw


def view_for(svc, bid):
    return svc.get_non_ion_reference_view(bid, expected_revision=svc.get_project_view().revision_id)


def test_projection_preserves_physical_values_units_axes_and_no_mutation(runtime):
    svc, bid, raw = make_reference_project(runtime)
    before = svc.query_audit(); revision = svc.get_project_view().revision_id
    projected = view_for(svc, bid)
    assert len(projected['records']) == 8
    record = next(r for r in projected['records'] if r['cell'] == 'L2')
    assert (record['metric'], record['original_value'], record['sample_id'], record['sample_cell']) == ('pH', 7.2, 'A', 'A2')
    assert record['effective_unit'] == '无量纲' and record['raw_unit_evidence'] == []
    assert all(record[axis + '_review_state'] == 'user_confirmed' for axis in ('metric', 'unit', 'source_nature'))
    assert record['trace_id'] is None and not record['participates_in_equivalent_conversion'] and not record['participates_in_cbe']
    assert not any('meq_value' in r or 'analysis_value' in r for r in projected['records'])
    record['original_value'] = 'local mutation'
    assert next(r for r in view_for(svc, bid)['records'] if r['cell'] == 'L2')['original_value'] == 7.2
    assert svc.query_audit() == before and svc.get_project_view().revision_id == revision


def test_duplicate_samples_blank_nd_and_excluded_rows_stay_separate(runtime):
    rows = [['A', *GOLD, None, 'ND', '—', 18], ['A', *GOLD, 700, 7.2, 920, 19],
            [None, *GOLD, 250, 8.5, 1000, 20]]
    svc, bid, _ = make_reference_project(runtime, rows=rows, clean=False)
    records = view_for(svc, bid)['records']
    assert len(records) == 12 and len({r['reference_id'] for r in records}) == 12
    assert next(r for r in records if r['cell'] == 'K2')['original_value'] is None
    assert next(r for r in records if r['cell'] == 'L2')['raw_text'] == 'ND'
    excluded = next(r for r in records if r['cell'] == 'K4')
    assert excluded['sample_id'] is None and not excluded['row_included'] and excluded['exclusion_reason']
    details = svc.get_non_ion_reference_details(bid, excluded['reference_id'], expected_revision=svc.get_project_view().revision_id)
    assert all(e['scope'] == 'file_batch_context_not_cell_confirmation' for e in details['audit_events'])


def test_unknown_unit_survives_reopen_without_formal_upgrade(runtime):
    svc, bid, _ = make_reference_project(runtime, unknown_units=True)
    path = svc.repository.root
    reopened = ReferenceCalculationService.open_project(path, actor='重开者')
    assert all(r['unit_selection'] is None and r['effective_unit'] is None and r['unit_review_state'] == 'unreviewed'
               for r in view_for(reopened, bid)['records'])
    assert not reopened.preview_calculation_inputs(bid, expected_revision=reopened.get_project_view().revision_id)['ready']


@pytest.mark.parametrize('metric', [*IONS, *REFERENCE_UNITS])
def test_unit_options_are_accepted_by_real_write_contract(runtime, metric):
    svc, bid, _ = make_reference_project(runtime, clean=False)
    column = 11 if metric not in REFERENCE_UNITS else 11 + list(REFERENCE_UNITS).index(metric)
    for unit in svc.get_reference_unit_options(metric):
        prep = svc.get_preparation_view(bid)['preparation']
        body = {k: copy.deepcopy(prep['mapping'][k]) for k in ('settings', 'column_fields', 'conflict_selections', 'extra_excluded_rows', 'exclusions_acknowledged')}
        for c in body['column_fields']:
            if body['column_fields'][c] == metric and c != str(column):
                body['column_fields'][c] = None
        body['column_fields'][str(column)] = metric
        body['declarations'] = {str(column): {'unit_selection': unit}}
        body['reviews'] = [{'target': {'axis': 'unit', 'column': column}, **review()}]
        svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
        d = next(d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index'] == column)
        assert d['unit_selection'] == d['effective']['unit'] == unit
    before = svc.query_audit(); rev = svc.get_project_view().revision_id
    body['declarations'][str(column)]['unit_selection'] = '非法单位'
    with pytest.raises(ValidationError, match='列单位不适用'):
        svc.save_mapping_review(bid, body, command_id=command(), expected_revision=rev)
    assert svc.query_audit() == before and svc.get_project_view().revision_id == rev


@pytest.mark.parametrize('metric', [None, '', 'ION', 'unknown', '水温'])
def test_unmapped_metric_refuses_default_unit(metric):
    with pytest.raises(ValidationError, match='先'):
        ReferenceCalculationService.get_reference_unit_options(metric)


def test_ion_options_delegate_to_existing_provider(monkeypatch):
    monkeypatch.setattr(CalculationService, 'get_preparation_options', staticmethod(lambda: {'units': ('sentinel',)}))
    assert ReferenceCalculationService.get_reference_unit_options('Na') == ('sentinel',)


def test_stale_wrong_batch_and_cross_source_details_refuse(runtime):
    svc, bid, _ = make_reference_project(runtime)
    rev = svc.get_project_view().revision_id
    reference = view_for(svc, bid)['records'][0]['reference_id']
    other, obid, _ = make_reference_project(runtime, rows=[['X', *GOLD, 999, 7, 12, 3]])
    with pytest.raises(ValidationError):
        other.get_non_ion_reference_details(obid, reference, expected_revision=other.get_project_view().revision_id)
    with pytest.raises(ValidationError):
        svc.get_non_ion_reference_view(command(), expected_revision=rev)
    svc.confirm_unit(bid, {'column': 11, 'unit': 'mg/L'}, review(), command_id=command(), expected_revision=rev)
    with pytest.raises(StaleRevisionError):
        svc.get_non_ion_reference_details(bid, reference, expected_revision=rev)


def test_read_rechecks_revision_after_audit_query(runtime, monkeypatch):
    svc, bid, _ = make_reference_project(runtime)
    real = svc.query_audit
    def interleaved(**kwargs):
        events = real(**kwargs)
        svc.confirm_unit(bid, {'column': 11, 'unit': 'mg/L'}, review(), command_id=command(), expected_revision=svc.get_project_view().revision_id)
        return events
    monkeypatch.setattr(svc, 'query_audit', interleaved)
    with pytest.raises(StaleRevisionError):
        view_for(svc, bid)


def test_read_refuses_evidence_loss_even_when_pointer_revision_unchanged(runtime, monkeypatch):
    from dataclasses import replace
    svc, bid, _ = make_reference_project(runtime)
    current = svc.get_project_view()
    real = svc.query_audit
    def audit_then_loss(**kwargs):
        events = real(**kwargs)
        monkeypatch.setattr(svc, 'get_project_view', lambda: replace(current, state=None, writes_allowed=False))
        return events
    monkeypatch.setattr(svc, 'query_audit', audit_then_loss)
    with pytest.raises(ValidationError, match='不可核验'):
        svc.get_non_ion_reference_view(bid, expected_revision=current.revision_id)


@pytest.mark.parametrize('suffix', ['xlsx', 'xls'])
def test_formula_capability_and_original_text_are_reported(runtime, suffix):
    raw = runtime / ('中文公式.' + suffix)
    if suffix == 'xlsx':
        book = Workbook(); sheet = book.active; sheet.title = '地下水'
        sheet.append(['样品编号', 'Na', 'TDS']); sheet.append(['A', 1, '=B2*2']); book.save(raw)
    else:
        import xlwt
        book = xlwt.Workbook(); sheet = book.add_sheet('地下水')
        for c, v in enumerate(['样品编号', 'Na', 'TDS']): sheet.write(0, c, v)
        for c, v in enumerate(['A', 1, xlwt.Formula('B2*2')]): sheet.write(1, c, v)
        book.save(str(raw))
    svc = ReferenceCalculationService.create_project(runtime / ('公式项目 ' + suffix), actor='测试者', command_id=command())
    svc.register_source(raw, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    bid = next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid, '地下水', command_id=command(), expected_revision=svc.get_project_view().revision_id)
    body = {'settings': {'header_row': 1, 'unit_row': None, 'data_start_row': 2, 'data_end_row': 2, 'sample_column': 1},
            'column_fields': {'1': None, '2': 'Na', '3': 'TDS'}, 'conflict_selections': {}, 'extra_excluded_rows': [],
            'exclusions_acknowledged': False, 'reviews': [{'target': {'axis': 'structure'}, **review('provisional')}]}
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    record = view_for(svc, bid)['records'][0]
    assert record['formulas_available'] is (suffix == 'xlsx')
    assert record['formula'] == '=B2*2' if suffix == 'xlsx' else record['formula'] is None
    assert record['unit_review_state'] == 'unreviewed' and record['effective_unit'] is None
