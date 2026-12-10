"""Use genuinely saved approvals and cache values in isolated synthetic projects."""
import copy
from pathlib import Path
import sys
from uuid import uuid4

import pytest
from openpyxl import Workbook

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'hydrochem_datalab'))
sys.path.insert(0,str(HERE.parent/'hydrochem_datalab/tests'))
sys.path.insert(0,str(HERE))
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import GOLD,IONS,command
from tests.test_formula_pairing import _set_formula_cache
from tests.test_stage4_bulk_preparation import payload,submit
from tests.test_stage4_bulk_ui import field
from application.bulk_preparation import structure_review,mapping_body
from application.calculation_codecs import load_verified
from application.errors import ValidationError,StaleRevisionError
from application.storage import file_sha256
from ui_external_inputs import adoption_payload
from ui_approved_calculation import ApprovedCalculationService,NOTICE,current_authorizations
from test_r3_integration import opened,step


def fixture_project(runtime,*,cache=True,token=None):
    raw=runtime/'外部处理.xlsx'
    book=Workbook();s=book.active;s.title='地下水'
    s.append(['样品编号',*IONS])
    s.append(['A',*['='+str(v*1.1)+'/1.1' for v in GOLD]])
    s.append(['B',*GOLD])
    if token is not None: s.cell(3,3,token)
    book.save(raw)
    if cache:
        for c,v in enumerate(GOLD,2):
            _set_formula_cache(raw,'地下水',s.cell(2,c).coordinate,v)
    svc=ApprovedCalculationService.create_project(runtime/'独立项目',actor='独立批准者',command_id=command())
    svc.register_source(raw,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid,'地下水',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':3,'sample_column':1,'unit_row':None},
        'column_fields':{'1':None,**{str(c):m for c,m in enumerate(IONS,2)}},
        'conflict_selections':{},'extra_excluded_rows':[],'exclusions_acknowledged':True}
    submit(svc,bid,structure_review(svc.preview_preparation(bid,body)))
    return svc,bid,raw,list(range(2,11))


def approve(svc,bid,cols,*,ack=True,unit='mg/L',revision=None):
    return svc.approve_external_inputs(bid,columns=cols,units={c:unit for c in cols},provider='师姐',
        note='明确采用师姐提供的最终浓度；修正依据未独立核实。',acknowledged=ack,
        command_id=command(),expected_revision=revision or svc.get_project_view().revision_id)


def result(svc,bid):
    a=svc.get_analysis_view(bid)['analysis']
    return a['artifacts'][a['current']['cbe']]


def test_explicit_approval_reaches_real_conversion_cbe_and_reopen(runtime):
    svc,bid,raw,cols=fixture_project(runtime)
    before=file_sha256(raw)
    prep=svc.get_preparation_view(bid)['preparation'];v=svc.get_project_view()
    # Existing unknown provenance remains immutable history.
    submit(svc,bid,adoption_payload(prep,v.state['batches'][bid],project_id=v.project_id,batch_id=bid,
        columns=cols,provider='师姐',note='先前登记依据未核实',actor=svc.repository.actor))
    history=copy.deepcopy(svc.get_preparation_view(bid)['preparation']['review_records'])
    approve(svc,bid,cols)
    current=svc.get_preparation_view(bid)['preparation']
    assert current['review_records'][:len(history)]==history
    grants=current_authorizations(current,svc.get_project_view().project_id,bid)
    assert len(grants)==1 and len(grants[0]['columns'])==9
    assert grants[0]['metadata']['correction_verification']=='not_independently_verified'
    revision,preview=svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    assert preview['ready'],preview['reasons']
    assert preview['source']['data'][0]==GOLD
    assert preview['meq']['data'][0][2]==pytest.approx(60/40.078*2)
    r=svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=revision)
    assert r.outcome=='published'
    art=result(svc,bid);verified=load_verified(art['value'])
    assert verified.cbe.loc['A','cbe_pct']==pytest.approx(-1.1786,abs=.0001)
    assert verified.cbe.attrs['external_input_notice']==NOTICE
    assert all(p['source_classification']=='externally_processed' for p in art['provenance'])
    explanation=svc.get_cbe_explanation(bid,r.object_id,'A',revision_id=r.revision_id)
    assert explanation['external_input_notice']==NOTICE
    assert explanation['trace_attached']
    events=svc.query_audit()
    reopened=ApprovedCalculationService.open_project(svc.repository.root,actor='独立重开者')
    assert reopened.get_project_view().writes_allowed
    assert result(reopened,bid)['value']==art['value']
    assert reopened.query_audit()==events and file_sha256(raw)==before


def test_missing_ack_units_and_stale_revision_do_not_write(runtime):
    svc,bid,_,cols=fixture_project(runtime)
    rev=svc.get_project_view().revision_id;events=svc.query_audit()
    with pytest.raises(ValidationError,match='勾选'): approve(svc,bid,cols,ack=False)
    with pytest.raises(ValidationError,match='单位'): approve(svc,bid,cols,unit=None)
    assert svc.get_project_view().revision_id==rev and svc.query_audit()==events
    approve(svc,bid,cols)
    with pytest.raises(StaleRevisionError): approve(svc,bid,cols,revision=rev)


def test_repeat_is_idempotent_and_unit_change_invalidates_approval(runtime):
    svc,bid,_,cols=fixture_project(runtime);approve(svc,bid,cols)
    revision,preview=svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    r=svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=revision)
    events=svc.query_audit();assert approve(svc,bid,cols).reused
    rev,again=svc.prepare_approved_inputs(bid,expected_revision=r.revision_id)
    assert rev==r.revision_id and again['ready'] and svc.query_audit()==events
    submit(svc,bid,payload(svc,bid,unit='mmol/L',nature=None,columns=[cols[0]]))
    assert result(svc,bid)['status']=='invalidated'
    view=svc.get_project_view()
    preview=svc.preview_calculation_inputs(bid,expected_revision=view.revision_id)
    assert not preview['ready'] and '重新批准' in preview['reasons'][0]


@pytest.mark.parametrize('token',['ND','—','<检出限'])
def test_approval_never_clears_bdl_or_dash_blockers(runtime,token):
    svc,bid,_,cols=fixture_project(runtime,token=token);approve(svc,bid,cols)
    rev,preview=svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    assert not preview['ready']
    assert any('UNPARSEABLE_BDL' in x or 'MARKER_UNRESOLVED' in x for x in preview['reasons'])
    row=next(r for r in svc.get_preparation_view(bid)['records'] if r['cell_address']=='C3')
    assert row['analysis_value'] is None


def test_formula_without_cache_names_actual_cell_and_does_not_evaluate(runtime):
    svc,bid,_,cols=fixture_project(runtime,cache=False);approve(svc,bid,cols)
    with pytest.raises(ValidationError,match='B2.*缓存'):
        svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    assert not svc.get_analysis_view(bid)['result_rows']


def test_audit_failure_keeps_old_pointer_and_no_approval(runtime,monkeypatch):
    from audit_trail.adapter import AuditAdapter
    svc,bid,_,cols=fixture_project(runtime)
    pointer=(svc.repository.root/'current.json').read_bytes()
    def broken(*a,**k): raise RuntimeError('independent audit failure')
    monkeypatch.setattr(AuditAdapter,'record',broken)
    with pytest.raises(Exception): approve(svc,bid,cols)
    assert (svc.repository.root/'current.json').read_bytes()==pointer


def test_approval_cannot_be_reused_as_scientific_evidence_or_in_other_project(runtime):
    svc,bid,_,cols=fixture_project(runtime);approve(svc,bid,cols)
    prep=svc.get_preparation_view(bid)['preparation'];view=svc.get_project_view()
    assert not current_authorizations(prep,'other-project',bid)
    assert not current_authorizations(prep,view.project_id,'other-batch')
    grant=current_authorizations(prep,view.project_id,bid)[0]
    evidence=grant['evidence'];ref={k:evidence[k] for k in ('evidence_id','source_sha256','source_locator')}
    rr={'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'不能借采用批准核实检出限',
        'evidence_refs':[ref]}
    events=svc.query_audit();revision=view.revision_id
    with pytest.raises(ValidationError,match='不能充当'):
        svc.confirm_analysis_issue(bid,'fake',rr,command_id=command(),expected_revision=revision)
    direct=mapping_body(prep['mapping'])
    direct.update(declarations={str(cols[0]):{'source_nature_selection':'measured'}},
        reviews=[{'target':{'axis':'source_nature','column':cols[0]},**rr,'evidence_refs':[]}])
    with pytest.raises(ValidationError,match='不能改标'):
        submit(svc,bid,direct)
    assert svc.query_audit()==events and svc.get_project_view().revision_id==revision


def test_unit_only_button_saves_formula_column_units_without_source_confirmation(runtime):
    svc,bid,_,cols=fixture_project(runtime)
    app=step(opened(svc,bid),3)
    assert field(app,'selectbox','ion_unit').value is None
    field(app,'selectbox','ion_unit').select('mg/L')
    field(app,'checkbox','bulk_ack').check()
    field(app,'button','save_units').click().run()
    assert not app.exception,[x.message for x in app.exception]
    prep=svc.get_preparation_view(bid)['preparation']
    assert all(d['effective']['unit']=='mg/L' and d['effective']['source_nature'] is None
        for d in prep['input_declarations'] if d['column_index'] in cols)
    fresh=step(opened(svc,bid),3)
    assert field(fresh,'selectbox','ion_unit').value=='mg/L'
    assert not current_authorizations(prep,svc.get_project_view().project_id,bid)


def test_app_explicit_group_approval_continues_to_real_meq(runtime):
    svc,bid,_,cols=fixture_project(runtime)
    app=step(opened(svc,bid),3)
    assert 'measured' not in field(app,'selectbox','nature').options
    field(app,'text_input','approval_provider').set_value('师姐')
    field(app,'selectbox','approval_unit').select('mg/L')
    field(app,'checkbox','approval_ack').check()
    field(app,'button','approve_and_continue').click().run()
    assert not app.exception,[x.message for x in app.exception]
    assert app.session_state['hydro_guided_context']['r3_step']=='清洗与交接'
    assert not field(app,'button','prepare').disabled
    field(app,'button','prepare').click().run()
    assert not app.exception,[x.message for x in app.exception]
    assert any('统一单位meq/L' in s.value for s in app.success)
    assert svc.preview_calculation_inputs(bid,expected_revision=svc.get_project_view().revision_id)['ready']
