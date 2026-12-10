"""Actual batch form commands; AppTest does not certify a real browser."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from application.calculation_reference_view import ReferenceCalculationService
from tests.test_stage4_bulk_preparation import unknown_project, payload, submit
from tests.test_stage4_foundations import runtime

ROOT=Path(__file__).resolve().parents[1]


def field(app, group, suffix):
    found=[item for item in getattr(app,group) if item.key and item.key.endswith(':'+suffix)]
    assert len(found)==1, (group,suffix,[item.key for item in getattr(app,group)])
    return found[0]


def opened(svc,bid):
    app=AppTest.from_file(ROOT/'app_stage4_batch3_bulk.py',default_timeout=90).run()
    app.text_input(key='guided_actor_input').set_value('独立测试者')
    app.text_input(key='guided_path_input').set_value(str(svc.repository.root))
    app.button(key='guided_open_project').click().run()
    app.selectbox(key='guided_batch_selection').select(bid)
    app.button(key='guided_adopt_batch').click().run()
    assert not app.exception,[e.message for e in app.exception]
    return app


def fill_group(app,acknowledge=True):
    field(app,'selectbox','ion_unit').select('mg/L')
    for metric,unit in {'TDS':'mg/L','pH':'无量纲','EC':'µS/cm','TEMP':'°C'}.items():
        field(app,'selectbox',metric+'_unit').select(unit)
    field(app,'selectbox','nature').select('measured')
    if acknowledge: field(app,'checkbox','bulk_ack').check()
    return app


def click_group(app):
    [b for b in app.button if b.label=='统一确认并保存所选列'][0].click().run()
    assert not app.exception,[e.message for e in app.exception]


def test_unknown_units_have_no_defaults_and_no_confirmation_on_view(runtime):
    svc,bid,_=unknown_project(runtime); revision=svc.get_project_view().revision_id;events=svc.query_audit()
    app=opened(svc,bid)
    assert field(app,'selectbox','ion_unit').value is None
    assert field(app,'selectbox','nature').value is None
    assert not field(app,'checkbox','bulk_ack').value
    assert svc.query_audit()==events and svc.get_project_view().revision_id==revision
    assert not any('本次原因' in t.label for t in app.text_input)


def test_one_group_save_reopens_and_next_shows_real_meq(runtime):
    svc,bid,_=unknown_project(runtime);app=opened(svc,bid)
    fill_group(app);click_group(app)
    assert all(d['effective']['unit'] is not None for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_role']=='input')
    assert any('已保存' in t.value for t in app.success)
    field(app,'button','prepare').click().run()
    assert not app.exception,[e.message for e in app.exception]
    assert any('统一单位meq/L' in t.value for t in app.success)
    events=svc.query_audit();revision=svc.get_project_view().revision_id
    app.switch_page('pages/5_配对与CBE_分步衔接.py').run()
    app.switch_page('pages/6_批量输入准备.py').run()
    assert not app.exception and any('统一单位meq/L' in t.value for t in app.success)
    assert svc.query_audit()==events and svc.get_project_view().revision_id==revision
    reopened=opened(svc,bid)
    # Saved declarations, rather than empty editor inputs, prove recovery.
    assert not reopened.exception
    reference_rows=svc.get_non_ion_reference_view(bid,expected_revision=revision)['records']
    assert len(reference_rows)==8 and all(r['effective_unit'] is not None for r in reference_rows)
    assert len([d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['effective']['unit']])==13


def test_unacknowledged_or_empty_group_does_not_save(runtime):
    svc,bid,_=unknown_project(runtime);app=opened(svc,bid)
    revision=svc.get_project_view().revision_id;events=svc.query_audit()
    fill_group(app,acknowledge=False);click_group(app)
    assert any('请先核对' in t.value for t in app.warning)
    assert svc.query_audit()==events and svc.get_project_view().revision_id==revision
    # New instance has no selections: acknowledgement must not invent values.
    app=opened(svc,bid);field(app,'checkbox','bulk_ack').check();click_group(app)
    assert any('尚未明确' in t.value for t in app.error)
    assert svc.query_audit()==events


def test_two_sessions_do_not_submit_old_group_over_new_revision(runtime):
    svc,bid,_=unknown_project(runtime)
    app=opened(svc,bid);fill_group(app)
    submit(svc,bid,payload(svc,bid,'mmol/L'))
    revision=svc.get_project_view().revision_id;events=svc.query_audit()
    click_group(app)
    assert svc.get_project_view().revision_id==revision and svc.query_audit()==events
    ions=[d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['metric_selection']=='Ca']
    assert ions[0]['effective']['unit']=='mmol/L'


def test_actor_change_cannot_reuse_previous_group_acknowledgement(runtime):
    svc,bid,_=unknown_project(runtime);app=opened(svc,bid);fill_group(app);app.run()
    assert field(app,'checkbox','bulk_ack').value
    app.text_input(key='guided_actor_input').set_value('另一位真实操作者').run()
    app.button(key='guided_adopt_actor').click().run()
    assert not app.exception
    assert not field(app,'checkbox','bulk_ack').value
