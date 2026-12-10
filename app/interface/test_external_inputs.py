"""Independent synthetic projects: adoption never becomes scientific authority."""
import copy
from pathlib import Path
import sys

import pytest
from streamlit.testing.v1 import AppTest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'hydrochem_datalab'))
sys.path.insert(0, str(HERE))
from tests.test_stage4_foundations import runtime
from tests.test_stage4_bulk_preparation import unknown_project, payload, submit
from tests.test_stage4_calculation_inputs import GOLD, IONS, command
from tests.test_stage4_bulk_ui import field
from application.bulk_preparation import prepare_numeric_inputs, bulk_review
from application.calculation_reference_view import ReferenceCalculationService
from application.errors import ValidationError, StaleRevisionError
from ui_external_inputs import (ExternalInputService, adoption_payload, current_registrations,
    registered_columns, external_metadata)
from test_r3_integration import opened, step


def project(runtime):
    # Every ion column has both a formula cell and an ordinary constant cell.
    svc, bid, raw = unknown_project(runtime, rows=[
        ['A', *['=' + str(v) + '/1.1' for v in GOLD], 700, 7.2, 900, 18],
        ['B', *GOLD, 710, 7.3, 920, 19]])
    svc = ExternalInputService.open_project(svc.repository.root, actor='独立测试者')
    prep = svc.get_preparation_view(bid)['preparation']
    ions = [d['column_index'] for d in prep['input_declarations'] if d['metric_selection'] in IONS]
    refs = [d['column_index'] for d in prep['input_declarations'] if d['column_role']=='input' and d['metric_selection'] not in IONS]
    submit(svc, bid, payload(svc, bid, nature=None, columns=ions))
    submit(svc, bid, payload(svc, bid, columns=refs))
    return svc, bid, raw, ions


def body(svc, bid, columns, provider='师姐', note='采用提供者交付版本；修正依据未独立核实。'):
    view = svc.get_project_view()
    prep = svc.get_preparation_view(bid)['preparation']
    return adoption_payload(prep, view.state['batches'][bid], project_id=view.project_id,
        batch_id=bid, columns=columns, provider=provider, note=note, actor=svc.repository.actor)


def registered(svc, bid):
    view = svc.get_project_view()
    prep = svc.get_preparation_view(bid)['preparation']
    return current_registrations(prep, view.project_id, bid)


def test_nine_sources_one_atomic_save_preserves_units_raw_and_history(runtime):
    svc,bid,raw,cols = project(runtime)
    v = svc.get_project_view(); before = svc.get_preparation_view(bid)['preparation']
    snapshot = copy.deepcopy(v.state['batches'][bid]['import_parse']['snapshot'])
    original = raw.read_bytes(); audit = svc.query_audit(); history = copy.deepcopy(before['review_records'])
    result = submit(svc,bid,body(svc,bid,cols))
    after = svc.get_preparation_view(bid)['preparation']
    assert raw.read_bytes() == original
    assert svc.get_project_view().state['batches'][bid]['import_parse']['snapshot'] == snapshot
    assert after['review_records'][:len(history)] == history
    assert len(after['review_records']) == len(history)+9
    assert all(r['review_state']=='provisional' for r in after['review_records'][-9:])
    assert all(d['effective']['unit']=='mg/L' and d['effective']['source_nature'] is None
               for d in after['input_declarations'] if d['column_index'] in cols)
    evidence = after['evidence_records'][-1]
    metadata = external_metadata(evidence)
    assert metadata['provider']=='师姐' and metadata['adoption_state']=='user_adopted'
    assert metadata['correction_verification']=='not_independently_verified'
    assert metadata['formal_calculation_authorized'] is False
    assert metadata['scope']['columns']==sorted(cols) and metadata['scope']['rows']==[2,3]
    assert '=100/1.1' in evidence['original_excerpt'] and 'B3:' in evidence['original_excerpt']
    events=svc.query_audit()[len(audit):]
    assert len(events)==2 and all(e['event_type'].startswith('layout_mapping_') for e in events)
    assert all(e['details']['formal_confirmation'] is False for e in events)
    assert result.revision_id != v.revision_id
    assert len(registered(svc,bid))==1 and len(registered(svc,bid)[0]['columns'])==9


def test_repeat_and_reopen_do_not_add_audit_or_reviews(runtime):
    svc,bid,_,cols=project(runtime)
    submit(svc,bid,body(svc,bid,cols))
    rev=svc.get_project_view().revision_id; events=svc.query_audit()
    assert body(svc,bid,cols) is None
    reopened=ExternalInputService.open_project(svc.repository.root,actor='独立测试者')
    assert len(registered(reopened,bid)[0]['columns'])==9
    assert body(reopened,bid,cols) is None
    assert reopened.get_project_view().revision_id==rev and reopened.query_audit()==events
    legacy=ReferenceCalculationService.open_project(svc.repository.root,actor='回退只读者')
    assert all(d['effective']['source_nature'] is None for d in legacy.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index'] in cols)


def test_preparation_and_cbe_gates_remain_blocked_after_adoption(runtime):
    svc,bid,_,cols=project(runtime)
    submit(svc,bid,body(svc,bid,cols)); rev=svc.get_project_view().revision_id
    with pytest.raises(ValidationError,match='正式确认全部'):
        prepare_numeric_inputs(svc,bid,expected_revision=rev)
    r=svc.build_trace_artifact(bid,command_id=command(),expected_revision=rev)
    r=svc.run_cleaning(bid,{'method':1},command_id=command(),expected_revision=r.revision_id)
    preview=svc.preview_calculation_inputs(bid,expected_revision=r.revision_id)
    assert not preview['ready']
    r=svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=r.revision_id)
    assert r.outcome=='blocked'
    assert svc.get_analysis_view(bid)['result_rows']==[]


def test_missing_provider_invalid_scope_and_formal_source_are_rejected(runtime):
    svc,bid,_,cols=project(runtime)
    rev=svc.get_project_view().revision_id; audit=svc.query_audit()
    for selected in ([],[cols[0],cols[0]],[999],[True]):
        with pytest.raises(ValidationError): body(svc,bid,selected)
    with pytest.raises(ValidationError,match='提供者'): body(svc,bid,cols,provider=' ')
    prep=svc.get_preparation_view(bid)['preparation']
    formal=next(d['column_index'] for d in prep['input_declarations'] if d['metric_selection']=='TDS')
    with pytest.raises(ValidationError,match='已有正式'): body(svc,bid,[formal])
    assert svc.get_project_view().revision_id==rev and svc.query_audit()==audit


def test_constant_only_external_result_is_not_promoted_to_measured(runtime):
    svc,bid,_ = unknown_project(runtime)
    svc = ExternalInputService.open_project(svc.repository.root,actor='独立测试者')
    prep = svc.get_preparation_view(bid)['preparation']
    cols = [d['column_index'] for d in prep['input_declarations'] if d['metric_selection'] in IONS]
    submit(svc,bid,payload(svc,bid,nature=None,columns=cols))
    submit(svc,bid,body(svc,bid,cols))
    current = svc.get_preparation_view(bid)['preparation']
    assert len(registered_columns(current,svc.get_project_view().project_id,bid))==9
    assert all(d['effective']['source_nature'] is None for d in current['input_declarations'] if d['column_index'] in cols)
    assert not any(d['source_observations']['formula_rows'] for d in current['input_declarations'])
    revision=svc.get_project_view().revision_id; audit=svc.query_audit()
    with pytest.raises(ValidationError,match='不能改标原始实测'):
        submit(svc,bid,payload(svc,bid,nature='measured',columns=cols))
    assert svc.get_project_view().revision_id==revision and svc.query_audit()==audit


def test_scope_change_invalidates_current_projection_and_stale_save(runtime):
    svc,bid,_,cols=project(runtime)
    first=body(svc,bid,cols); oldrev=svc.get_project_view().revision_id
    submit(svc,bid,payload(svc,bid,unit='mmol/L',nature=None,columns=cols))
    with pytest.raises(StaleRevisionError): svc.save_mapping_review(bid,first,command_id=command(),expected_revision=oldrev)
    submit(svc,bid,body(svc,bid,cols))
    assert registered(svc,bid)
    submit(svc,bid,payload(svc,bid,unit='mg/L',nature=None,columns=cols))
    assert not registered(svc,bid)
    assert len(svc.get_preparation_view(bid)['preparation']['evidence_records'])==1


def test_other_project_or_batch_cannot_reuse_registration_projection(runtime):
    svc,bid,_,cols=project(runtime); submit(svc,bid,body(svc,bid,cols))
    prep=svc.get_preparation_view(bid)['preparation']; pid=svc.get_project_view().project_id
    assert not current_registrations(prep,'other-project',bid)
    assert not current_registrations(prep,pid,'other-batch')


def test_unverified_adoption_cannot_be_used_as_formal_source_or_analysis_evidence(runtime):
    svc,bid,_,cols=project(runtime); submit(svc,bid,body(svc,bid,cols))
    prep=svc.get_preparation_view(bid)['preparation']; evidence=prep['evidence_records'][-1]
    ref={k:evidence[k] for k in ('evidence_id','source_sha256','source_locator')}
    rev=svc.get_project_view().revision_id; audit=svc.query_audit()
    forged=bulk_review(prep,cols,{},'formula_derived',[ref])
    with pytest.raises(ValidationError,match='不能用来解除'): submit(svc,bid,forged)
    review={'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'确认采用不能等于确认科学修正','evidence_refs':[ref]}
    with pytest.raises(ValidationError,match='不能用来解除'):
        svc.confirm_analysis_issue(bid,'not-a-real-event',review,command_id=command(),expected_revision=rev)
    assert svc.get_project_view().revision_id==rev and svc.query_audit()==audit


def test_adoption_audit_failure_leaves_no_published_registration(runtime,monkeypatch):
    from audit_trail.adapter import AuditAdapter
    svc,bid,_,cols=project(runtime); payload=body(svc,bid,cols)
    current=(svc.repository.root/'current.json').read_bytes()
    def broken(*args,**kwargs): raise RuntimeError('independent audit failure')
    monkeypatch.setattr(AuditAdapter,'record',broken)
    with pytest.raises(Exception): submit(svc,bid,payload)
    assert (svc.repository.root/'current.json').read_bytes()==current
    assert not registered(svc,bid)


def test_app_nine_columns_one_form_save_reopen_and_explicit_gate(runtime):
    svc,bid,_,cols=project(runtime)
    app=step(opened(svc,bid),3)
    field(app,'text_input','external_provider').set_value('师姐')
    field(app,'checkbox','external_ack').check()
    next(b for b in app.button if b.label=='一次登记所选列的外部来源').click().run()
    assert not app.exception,[e.message for e in app.exception]
    assert any('已登记 9 列外部处理结果' in s.value for s in app.success)
    assert any('不是保存失败' in s.value for s in app.info)
    assert any(b.label=='进入清洗与交接' and b.disabled for b in app.button)
    assert not field(app,'multiselect','evidence').options
    assert not any('一次登记所选列的外部来源' == b.label for b in app.button)
    rev=svc.get_project_view().revision_id; events=svc.query_audit()
    fresh=step(opened(svc,bid),3)
    assert not fresh.exception and any('已登记 9 列' in s.value for s in fresh.success)
    fresh.switch_page('pages/4_分步输入准备.py').run()
    fresh.switch_page('pages/6_R3_输入准备.py').run()
    assert not fresh.exception
    assert svc.get_project_view().revision_id==rev and svc.query_audit()==events


def test_app_requires_explicit_ack_and_keeps_other_form_drafts_unconfirmed(runtime):
    svc,bid,_,cols=project(runtime); app=step(opened(svc,bid),3)
    rev=svc.get_project_view().revision_id; events=svc.query_audit()
    field(app,'text_input','external_provider').set_value('师姐')
    next(b for b in app.button if b.label=='一次登记所选列的外部来源').click().run()
    assert not app.exception and any('勾选确认' in w.value for w in app.warning)
    assert svc.get_project_view().revision_id==rev and svc.query_audit()==events


def test_three_appearance_controls_and_dark_text_contrast():
    app=AppTest.from_file(HERE/'app_stage4_batch3_r3.py',default_timeout=90).run()
    assert all(app.button(key='theme_'+mode).label.strip()=='' for mode in ('light','dark','system'))
    assert any('当前：跟随系统' in c.value for c in app.caption)
    app.button(key='theme_light').click().run()
    assert app.session_state['hydro_guided_context']['theme_mode']=='light'
    light_css=next(m.value for m in app.markdown if 'color-scheme:light' in m.value)
    assert '#293d53!important' in light_css and 'background:#fff!important' in light_css
    assert '#0b2a4a!important' in light_css
    app.button(key='theme_dark').click().run()
    assert app.session_state['hydro_guided_context']['theme_mode']=='dark'
    assert any('color-scheme:dark' in m.value and '#e6edf3' in m.value.lower() for m in app.markdown)
    app.button(key='theme_system').click().run()
    assert app.session_state['hydro_guided_context']['theme_mode']=='system'
    assert any('prefers-color-scheme: dark' in m.value for m in app.markdown)
    def luminance(rgb):
        values=[int(rgb[i:i+2],16)/255 for i in (1,3,5)]
        linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
        return sum(a*b for a,b in zip(linear,(.2126,.7152,.0722)))
    light,dark=luminance('#e6edf3'),luminance('#10161f')
    assert (light+.05)/(dark+.05)>=7
