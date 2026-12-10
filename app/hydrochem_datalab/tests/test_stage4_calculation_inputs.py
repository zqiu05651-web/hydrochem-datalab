"""Independent synthetic sources; never borrow user/DSH confirmation authority."""
import copy
from uuid import uuid4
import pytest
from openpyxl import Workbook
from application.calculation_service import CalculationService
from application.calculation_codecs import load_verified, pack_verified
from application.errors import ValidationError
from application.storage import file_sha256
from tests.test_stage4_foundations import runtime

IONS = ['Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F']
GOLD = [100, 5, 60, 20, 300, 90, 80, 10, 1]


def command():
    return str(uuid4())


def review(state='user_confirmed'):
    return {'review_state': state, 'basis_type': 'user_formal_review' if state == 'user_confirmed' else 'temporary_inference',
            'reason': '独立合成测试依据', 'evidence_refs': []}


def make_project(runtime, *, rows=None, unit='mg/L', state='user_confirmed', name='独立 计算 项目'):
    raw = runtime / ('中文 原始 '+name+'.xlsx')
    book = Workbook(); sheet = book.active; sheet.title = '地下水'
    sheet.append(['样品编号', *IONS])
    for row in rows or [['A', *GOLD], ['B', 300, *GOLD[1:]]]:
        sheet.append(row)
    book.save(raw)
    svc = CalculationService.create_project(runtime/name, actor='独立测试者', command_id=command())
    svc.register_source(raw, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    bid = next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid, '地下水', command_id=command(), expected_revision=svc.get_project_view().revision_id)
    body = body_for(svc, bid, unit=unit, state=state)
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    if state == 'user_confirmed':
        svc.build_trace_artifact(bid, command_id=command(), expected_revision=svc.get_project_view().revision_id)
        svc.run_cleaning(bid, {'method': 1}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    return svc, bid, raw, body


def body_for(svc, bid, unit='mg/L', state='user_confirmed'):
    snap = svc.get_import_view(bid)['snapshot']
    body = {'settings': {'header_row': 1, 'unit_row': None, 'data_start_row': 2,
        'data_end_row': snap['max_row'], 'sample_column': 1}, 'column_fields': {'1': None, **{str(i+2): ion for i, ion in enumerate(IONS)}},
        'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': True,
        'declarations': {}, 'reviews': [{'target': {'axis': 'structure'}, **review(state)}]}
    for column in range(2, len(IONS)+2):
        body['declarations'][str(column)] = {'unit_selection': unit, 'source_nature_selection': 'measured'}
        for axis in ('metric', 'unit', 'source_nature'):
            body['reviews'].append({'target': {'axis': axis, 'column': column}, **review(state)})
    return body


def calculate(svc, bid, request=None, cid=None):
    return svc.run_cbe_verified(bid, request or {'branch': 'raw'}, command_id=cid or command(),
                                expected_revision=svc.get_project_view().revision_id)


def current(svc, bid, kind='cbe'):
    a = svc.get_analysis_view(bid)['analysis']
    return a['artifacts'][a['current'][kind]]


def test_golden_inputs_result_roundtrip_explanation_and_original_unchanged(runtime):
    svc, bid, raw, _ = make_project(runtime); sha = file_sha256(raw)
    preview = svc.preview_calculation_inputs(bid, expected_revision=svc.get_project_view().revision_id)
    assert preview['ready'] and len(preview['provenance']) == 18
    result = calculate(svc, bid)
    assert result.outcome == 'published'
    verified = load_verified(current(svc, bid)['value'])
    assert verified.cbe.loc['A', 'cbe_pct'] == pytest.approx(-1.1786, abs=0.0001)
    assert verified.cbe.loc['B', 'cbe_pct'] == pytest.approx(31.2389, abs=0.0001)
    assert verified.cbe.loc['A', 'status'] == '合格'
    assert verified.cbe.loc['B', 'status'] == '不合格'
    restored = load_verified(pack_verified(verified))
    assert restored.cbe.equals(verified.cbe) and restored.cbe.attrs == verified.cbe.attrs
    e = svc.get_cbe_explanation(bid, result.object_id, 'A', revision_id=result.revision_id)
    assert e['trace_attached'] and all(x['file_sha256'] == sha for x in e['input_provenance'])
    assert file_sha256(raw) == sha


@pytest.mark.parametrize('unit,values', [('mg/L', GOLD), ('mmol/L', [1]*9), ('meq/L', [1]*9)])
def test_unit_conversion_uses_explicit_original_unit_without_double_conversion(runtime, unit, values):
    svc, bid, _, _ = make_project(runtime, rows=[['S', *values]], unit=unit)
    result = calculate(svc, bid)
    assert result.outcome == 'published'
    preview = svc.preview_calculation_inputs(bid, expected_revision=result.revision_id)
    ca = preview['meq']['data'][0][2]
    assert ca == pytest.approx(2 if unit == 'mmol/L' else 1 if unit == 'meq/L' else 60/40.078*2)
    assert preview['source']['data'][0] == values


def test_provisional_cannot_become_formal_and_blocked_reopens(runtime):
    svc, bid, _, _ = make_project(runtime, state='provisional')
    result = calculate(svc, bid)
    assert result.outcome == 'blocked' and current(svc, bid)['value'] is None
    reopened = CalculationService.open_project(svc.repository.root, actor='重开者')
    assert reopened.get_project_view().writes_allowed
    assert current(reopened, bid)['outcome'] == 'blocked'
    assert reopened.query_audit()[-1]['status'] == 'blocked'
    assert reopened.query_audit()[-1]['event_type'] == 'cbe_computation_blocked'


@pytest.mark.parametrize('token', [None, ' ', '—', 'ND', '<检出限'])
def test_missing_and_bdl_unknown_never_turn_into_zero_or_success(runtime, token):
    svc, bid, _, _ = make_project(runtime, rows=[['A', token, *GOLD[1:]]])
    result = calculate(svc, bid)
    assert result.outcome == 'blocked' or load_verified(current(svc, bid)['value']).cbe.loc['A','status'] == '不可计算'
    rows = svc.get_preparation_view(bid)['records']
    assert next(r for r in rows if r['ion'] == 'Na')['analysis_value'] is None


def test_numeric_less_than_keeps_detection_state_independent(runtime):
    svc, bid, _, _ = make_project(runtime, rows=[['A', '<0.05', *GOLD[1:]]])
    prep = svc.get_preparation_view(bid)['preparation']
    r = next(x for x in svc.get_preparation_view(bid)['records'] if x['ion'] == 'Na')
    assert r['analysis_value'] == .025 and r['is_bdl_replacement']
    state = next(x for x in prep['artifacts']['cleaning']['detection_states'] if x['trace_id'] == r['trace_id'])
    assert state['detection_state'] == 'marker_unresolved'


def test_legacy_mapping_write_rejected_without_audit(runtime):
    svc, bid, _, _ = make_project(runtime)
    before = svc.query_audit()
    with pytest.raises(ValidationError, match='拒绝旧'):
        svc.confirm_mapping(bid, {}, {}, {}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert before == svc.query_audit()
