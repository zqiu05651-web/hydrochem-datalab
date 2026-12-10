"""AppTest exercises actual page commands; it is not a browser/F5 test."""
import copy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from application.calculation_reference_view import ReferenceCalculationService
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import GOLD, command, review
from tests.test_stage4_non_ion_references import make_reference_project

ROOT = Path(__file__).resolve().parents[1]
PREPARE = 'pages/4_分步输入准备.py'
CALCULATE = 'pages/5_配对与CBE_分步衔接.py'


def opened(svc, bid):
    app = AppTest.from_file(ROOT / 'app_stage4_batch3_guided.py', default_timeout=90).run()
    app.text_input(key='guided_actor_input').set_value('独立测试者')
    app.text_input(key='guided_path_input').set_value(str(svc.repository.root))
    app.button(key='guided_open_project').click().run()
    app.selectbox(key='guided_batch_selection').select(bid)
    app.button(key='guided_adopt_batch').click().run()
    assert not app.exception, [e.message for e in app.exception]
    return app


def field(app, group, suffix):
    found = [item for item in getattr(app, group) if item.key and item.key.endswith(':' + suffix)]
    assert len(found) == 1, (group, suffix, [item.key for item in getattr(app, group)])
    return found[0]


def step(app, name):
    app.radio(key='guided_step').set_value(name).run()
    assert not app.exception, [e.message for e in app.exception]
    return app


def nd_project(runtime):
    svc, bid, _ = make_reference_project(runtime, rows=[['A', 'ND', 'ND', *GOLD[2:], 700, 7.2, 900, 18]], clean=False)
    prep = svc.get_preparation_view(bid)['preparation']
    body = {k: copy.deepcopy(prep['mapping'][k]) for k in ('settings', 'column_fields', 'conflict_selections', 'extra_excluded_rows', 'exclusions_acknowledged')}
    evidence = {'evidence_id': command(), 'evidence_kind': 'laboratory_statement', **svc.get_evidence_source_info(bid, 'batch_source'),
        'applies_to': {'source_sha256': svc.get_import_view(bid)['snapshot']['file_sha256'], 'sheet': '地下水', 'columns': [2, 3], 'rows': [2]},
        'original_excerpt': '独立合成测试的ND报告界限，非用户正式项目', 'source_locator': {'description': '地下水!B2:C2'}}
    body.update(evidence_records=[evidence], reviews=[{'target': {'axis': 'source_nature', 'column': 2}, **review()}])
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    traces = {t['cell_address']: t['trace_id'] for t in svc.get_preparation_view(bid)['trace_records']}
    return svc, bid, traces, evidence['evidence_id']


def candidate(app, tid, value, evidence_id):
    field(app, 'selectbox', 'limit_trace').select(tid).run()
    field(app, 'number_input', 'limit_value' + tid).set_value(value)
    field(app, 'selectbox', 'limit_unit' + tid).select('mg/L')
    field(app, 'selectbox', 'limit_type' + tid).select('LOD')
    field(app, 'multiselect', 'limit_refs' + tid).set_value([evidence_id])
    field(app, 'selectbox', 'limit_basis' + tid).select('laboratory_statement')
    field(app, 'text_input', 'limit_reason' + tid).set_value('独立合成报告界限核对')
    app.run()
    field(app, 'button', 'candidate_add').click().run()
    assert not app.exception


def save_policy(app, tids):
    for tid in tids:
        field(app, 'checkbox', 'ack:limit:' + tid).check()
    field(app, 'checkbox', 'ack:policy').check()
    app.run()
    assert not field(app, 'button', 'clean').disabled
    field(app, 'button', 'clean').click().run()
    assert not app.exception, [e.message for e in app.exception]


def test_empty_entry_does_not_create_project():
    app = AppTest.from_file(ROOT / 'app_stage4_batch3_guided.py').run()
    assert not app.exception
    assert app.session_state['hydro_guided_context']['project_path'] is None
    assert any('先在左侧' in item.value for item in app.info)


def test_saved_controls_recover_and_navigation_adds_no_confirmation(runtime):
    svc, bid, _ = make_reference_project(runtime)
    events = svc.query_audit(); rev = svc.get_project_view().revision_id
    app = opened(svc, bid)
    assert field(app, 'selectbox', 'sample').value == 1
    assert field(app, 'selectbox', 'unitrow').value is None
    assert any('完成条件' in x.value and '下一步' in x.value for x in app.info)
    app.switch_page(CALCULATE).run()
    assert not app.exception and app.session_state['hydro_guided_context']['batch_id'] == bid
    app.switch_page(PREPARE).run()
    assert not app.exception and field(app, 'selectbox', 'sample').value == 1
    assert svc.query_audit() == events and svc.get_project_view().revision_id == rev


def test_units_unknown_then_explicit_confirmation_reopens(runtime):
    svc, bid, _ = make_reference_project(runtime, unknown_units=True)
    app = step(opened(svc, bid), '单位与来源')
    field(app, 'selectbox', 'declaration').select(13).run()
    assert field(app, 'selectbox', 'unit13').value is None
    field(app, 'selectbox', 'unit13').select('mS/cm')
    field(app, 'multiselect', 'axes13_targets').set_value(['unit'])
    field(app, 'selectbox', 'axes13_mode').select('user_confirmed')
    field(app, 'selectbox', 'axes13_basis').select('user_formal_review')
    field(app, 'text_input', 'axes13_reason').set_value('本次测试明确原始EC单位')
    app.run()
    field(app, 'checkbox', 'ack:axes13_checked').check().run()
    field(app, 'button', 'save_axis').click().run()
    assert not app.exception
    fresh = step(opened(svc, bid), '单位与来源')
    field(fresh, 'selectbox', 'declaration').select(13).run()
    assert field(fresh, 'selectbox', 'unit13').value == 'mS/cm'
    d = next(d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index'] == 13)
    assert d['effective']['unit'] == 'mS/cm'
    assert next(d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index'] == 12)['effective']['unit'] is None


def test_nd_a_then_b_candidates_complete_policy_only_b_checked_refused_reopens_and_recleans(runtime):
    svc, bid, traces, eid = nd_project(runtime)
    a, b = traces['B2'], traces['C2']
    app = step(opened(svc, bid), '清洗')
    field(app, 'selectbox', 'method').select(1).run()
    candidate(app, a, .2, eid)
    # B remains unknown: the new flow must not publish a no-value measured BDL.
    assert field(app, 'button', 'clean').disabled
    candidate(app, b, .6, eid)
    field(app, 'checkbox', 'ack:limit:' + b).check()
    field(app, 'checkbox', 'ack:policy').check().run()
    assert field(app, 'button', 'clean').disabled
    save_policy(app, [a, b])
    policy = svc.get_preparation_view(bid)['preparation']['artifacts']['cleaning']['policy']
    assert policy['limits'][a]['value'] == .2 and policy['limits'][b]['value'] == .6
    rows = {r['cell_address']: r for r in svc.get_preparation_view(bid)['records']}
    assert rows['B2']['analysis_value'] == .1 and rows['C2']['analysis_value'] == .3
    assert rows['B2']['value_type'] == rows['C2']['value_type'] == 'BDL_replacement'
    reopened = step(opened(svc, bid), '清洗')
    assert not field(reopened, 'checkbox', 'ack:limit:' + a).value
    before = svc.query_audit()
    save_policy(reopened, [a, b])
    assert svc.get_preparation_view(bid)['preparation']['artifacts']['cleaning']['policy'] == policy
    assert svc.query_audit() == before


def test_saved_a_unsubmitted_b_navigation_new_session_and_explicit_removal(runtime):
    svc, bid, traces, eid = nd_project(runtime)
    a, b = traces['B2'], traces['C2']
    # Seed A using the unchanged command contract. It is historical saved policy,
    # not a claim that the guided UI accepts the legacy no-value B output.
    ref = {k: svc.get_preparation_view(bid)['preparation']['evidence_records'][0][k] for k in ('evidence_id', 'source_sha256', 'source_locator')}
    limit = {'value': .2, 'unit': 'mg/L', 'limit_type': 'LOD', 'review_state': 'user_confirmed',
             'basis_type': 'laboratory_statement', 'reason': '独立测试历史A策略', 'evidence_refs': [ref]}
    svc.run_cleaning(bid, {'method': 1, 'limits': {a: limit}}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    app = step(opened(svc, bid), '清洗')
    candidate(app, b, .6, eid)
    before = svc.query_audit(); rev = svc.get_project_view().revision_id
    assert any('刷新、关闭' in w.value and '尚未保存' in w.value for w in app.warning)
    app.switch_page(CALCULATE).run(); app.switch_page(PREPARE).run()
    assert not app.exception
    scope = next(d for d in app.session_state['hydro_guided_context']['drafts'].values() if 'policy' in d)
    assert set(scope['policy']['limits']) == {a, b}
    fresh = step(opened(svc, bid), '清洗')
    scope = next(d for d in fresh.session_state['hydro_guided_context']['drafts'].values() if 'policy' in d)
    assert set(scope['policy']['limits']) == {a}
    assert svc.query_audit() == before and svc.get_project_view().revision_id == rev
    field(fresh, 'multiselect', 'remove_limits').set_value([a]).run()
    field(fresh, 'button', 'remove').click().run()
    assert not fresh.exception and field(fresh, 'button', 'clean').disabled
    assert set(svc.get_preparation_view(bid)['preparation']['artifacts']['cleaning']['policy']['limits']) == {a}
    assert svc.query_audit() == before


def test_actor_change_clears_confirmation_without_publishing(runtime):
    svc, bid, _ = make_reference_project(runtime)
    app = step(opened(svc, bid), '单位与来源')
    field(app, 'selectbox', 'declaration').select(13).run()
    field(app, 'multiselect', 'axes13_targets').set_value(['unit'])
    field(app, 'selectbox', 'axes13_mode').select('user_confirmed')
    field(app, 'selectbox', 'axes13_basis').select('user_formal_review')
    field(app, 'text_input', 'axes13_reason').set_value('测试当前操作者逐轴核对')
    app.run(); field(app, 'checkbox', 'ack:axes13_checked').check().run()
    assert not field(app, 'button', 'save_axis').disabled
    events = svc.query_audit()
    app.text_input(key='guided_actor_input').set_value('新的测试操作者').run()
    app.button(key='guided_adopt_actor').click().run()
    assert not app.exception
    assert app.session_state['hydro_guided_context']['actor'] == '新的测试操作者'
    assert not field(app, 'checkbox', 'ack:axes13_checked').value
    assert field(app, 'button', 'save_axis').disabled and svc.query_audit() == events


def test_page_audit_failure_never_claims_saved_and_locks_project(runtime, monkeypatch):
    from audit_trail.adapter import AuditAdapter
    svc, bid, _ = make_reference_project(runtime, clean=False)
    app = step(opened(svc, bid), '清洗')
    field(app, 'selectbox', 'method').select(1).run()
    field(app, 'checkbox', 'ack:policy').check().run()
    pointer = (svc.repository.root / 'current.json').read_bytes()
    real = AuditAdapter.record
    def fail_completion(self, event_type, *args, **kwargs):
        if event_type == 'data_cleaning_completed':
            raise OSError('独立页面故障注入：终结审计失败')
        return real(self, event_type, *args, **kwargs)
    monkeypatch.setattr(AuditAdapter, 'record', fail_completion)
    field(app, 'button', 'clean').click().run()
    assert not app.exception and any('未保存' in e.value for e in app.error)
    assert not app.success
    assert (svc.repository.root / 'current.json').read_bytes() == pointer
    assert not svc.get_project_view().writes_allowed


def test_two_page_sessions_stale_editor_cannot_overwrite_current(runtime):
    svc, bid, _ = make_reference_project(runtime)
    a = step(opened(svc, bid), '单位与来源')
    field(a, 'selectbox', 'declaration').select(13).run()
    field(a, 'selectbox', 'unit13').select('µS/cm')
    field(a, 'multiselect', 'axes13_targets').set_value(['unit'])
    field(a, 'selectbox', 'axes13_mode').select('user_confirmed')
    field(a, 'selectbox', 'axes13_basis').select('user_formal_review')
    field(a, 'text_input', 'axes13_reason').set_value('标签A未提交的旧单位')
    a.run(); field(a, 'checkbox', 'ack:axes13_checked').check().run()
    old_key = field(a, 'button', 'save_axis').key
    other = ReferenceCalculationService.open_project(svc.repository.root, actor='标签B')
    other.confirm_unit(bid, {'column': 13, 'unit': 'mS/cm'}, review(), command_id=command(), expected_revision=other.get_project_view().revision_id)
    before = svc.query_audit(); rev = svc.get_project_view().revision_id
    a.button(key=old_key).click().run()
    assert not a.exception
    assert any('旧草稿' in w.value for w in a.warning)
    assert svc.get_project_view().revision_id == rev and svc.query_audit() == before
    assert field(a, 'selectbox', 'declaration').value is None
    assert next(d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index'] == 13)['effective']['unit'] == 'mS/cm'


@pytest.mark.parametrize('token', ['ND', '<检出限', '—', None, '<0.05'])
def test_no_value_bdl_is_never_published_as_measured_by_new_flow(runtime, token):
    svc, bid, _ = make_reference_project(runtime, rows=[['A', token, *GOLD[1:], 700, 7.2, 900, 18]], clean=False)
    app = step(opened(svc, bid), '清洗')
    field(app, 'selectbox', 'method').select(1).run()
    field(app, 'checkbox', 'ack:policy').check().run()
    if token in ('ND', '<检出限'):
        assert field(app, 'button', 'clean').disabled
        assert 'cleaning' not in svc.get_preparation_view(bid)['preparation']['artifacts']
    else:
        field(app, 'button', 'clean').click().run()
        assert not app.exception
        r = next(r for r in svc.get_preparation_view(bid)['records'] if r['ion'] == 'Na')
        assert r['analysis_value'] is None if token in ('—', None) else r['analysis_value'] == .025
        assert r['value_type'] != 'measured' or r['analysis_value'] is not None
