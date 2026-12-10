"""Non-ion UI visibility and selection with real stored projects."""
from streamlit.testing.v1 import AppTest

from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import calculate, current, command, review
from tests.test_stage4_non_ion_references import make_reference_project
from tests.test_stage4_guided_ui import ROOT, PREPARE, CALCULATE, opened, field, step


def test_non_ion_details_both_pages_correct_after_sort_and_no_audit(runtime):
    svc, bid, _ = make_reference_project(runtime)
    before = svc.query_audit()
    app = step(opened(svc, bid), '单位与来源')
    options = field(app, 'selectbox', 'reference').options
    assert len(options) == 8
    projection = svc.get_non_ion_reference_view(bid, expected_revision=svc.get_project_view().revision_id)
    rid = next(r['reference_id'] for r in projection['records'] if r['cell'] == 'N3')
    field(app, 'selectbox', 'reference').select(rid).run()
    assert not app.exception and any('N3' in j.value and 'TEMP' in j.value for j in app.json)
    app.switch_page(CALCULATE).run()
    field(app, 'selectbox', 'reference').select(rid).run()
    assert not app.exception and any('N3' in j.value and 'TEMP' in j.value for j in app.json)
    assert any('TEMP确认仅用于' in c.value for c in app.caption)
    assert svc.query_audit() == before


def test_non_ion_units_return_from_calculation_without_reset(runtime):
    svc, bid, _ = make_reference_project(runtime)
    app = step(opened(svc, bid), '单位与来源')
    field(app, 'selectbox', 'declaration').select(12).run()
    assert field(app, 'selectbox', 'unit12').value == '无量纲'
    app.switch_page(CALCULATE).run(); app.switch_page(PREPARE).run()
    assert not app.exception
    assert field(app, 'selectbox', 'declaration').value == 12
    assert field(app, 'selectbox', 'unit12').value == '无量纲'
    assert not field(app, 'checkbox', 'ack:axes12_checked').value


def test_blocked_input_still_displays_reference_records(runtime):
    svc, bid, _ = make_reference_project(runtime, formal=False)
    calculate(svc, bid)
    app = opened(svc, bid).switch_page(CALCULATE).run()
    assert not app.exception
    assert any('非离子' in c.value for c in app.caption)
    assert len(field(app, 'selectbox', 'reference').options) == 8
    assert field(app, 'button', 'compute').disabled
    assert any('阻断' in w.value for w in app.warning)


def test_current_cbe_compute_explanation_and_repeat_do_not_duplicate(runtime):
    svc, bid, _ = make_reference_project(runtime)
    app = opened(svc, bid).switch_page(CALCULATE).run()
    field(app, 'button', 'compute').click().run()
    assert not app.exception and current(svc, bid)['status'] == 'completed'
    assert any('trace_attached' in j.value for j in app.json)
    before = svc.query_audit()
    field(app, 'button', 'compute').click().run()
    assert not app.exception and svc.query_audit() == before
    app.switch_page(PREPARE).run(); app.switch_page(CALCULATE).run()
    assert not app.exception and svc.query_audit() == before


def test_explicit_source_issue_target_keeps_generation_scoped_confirmation(runtime):
    from tests.test_stage4_calculation_pairing import paired_project
    from application.calculation_reference_view import ReferenceCalculationService
    svc0, bids = paired_project(runtime, formula=True)
    svc = ReferenceCalculationService.open_project(svc0.repository.root, actor='独立测试者')
    bid = bids[1]
    app = opened(svc, bid).switch_page(CALCULATE).run()
    app.radio(key='guided_calculation_task').set_value('公式与配对').run()
    field(app, 'multiselect', 'peers').set_value([bids[0]])
    field(app, 'button', 'pair').click().run()
    assert not app.exception
    targets = field(app, 'selectbox', 'issue')
    assert len(targets.options) == 3
    pair = current(svc, bid, 'pairing')
    option = ('pair', pair['links'][0]['event_id'], pair['links'][0]['issue_id'])
    targets.select(option)
    field(app, 'multiselect', 'refs').set_value(svc.get_analysis_view(bid)['evidence_options'])
    field(app, 'text_input', 'confirm_reason').set_value('独立合成测试逐项核对配对')
    field(app, 'checkbox', 'explicit').check().run()
    field(app, 'button', 'confirm_issue').click().run()
    assert not app.exception
    assert current(svc, bid, 'pairing')['status'] == 'completed'
    assert len(field(app, 'selectbox', 'issue').options) == 2
    assert all(not i['resolved'] for i in svc.get_analysis_view(bid)['source_issues'])
