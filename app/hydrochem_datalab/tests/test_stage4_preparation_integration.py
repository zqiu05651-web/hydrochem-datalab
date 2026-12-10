import copy
from pathlib import Path
import pytest
from openpyxl import Workbook
from application.preparation_service import PreparationService
from application.preparation_codecs import load_traces,load_cleaning,load_report
from application.errors import ValidationError,StaleRevisionError
from application.storage import file_sha256,read_json
from audit_trail.store import AuditStore,verify_full_export
from core.duplicate_utils import duplicate_event_id
from tests.test_stage4_foundations import runtime,command

def make_service(runtime,rows=None):
    raw=runtime/'皇甫川 原始 合成.xlsx'
    book=Workbook();s=book.active;s.title='地下水'
    s.append(['名称','Na+','Cl-','TDS'])
    for row in rows or [['S1',23,35.5,200],['S2','ND','—',210],[None,250,250,None]]:
        s.append(row)
    book.save(raw)
    svc=PreparationService.create_project(runtime/'批次2 中文 项目',actor='测试操作者',command_id=command())
    svc.register_source(raw,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    batch=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(batch,s.title,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    return svc,batch,raw

def body_for(svc,batch,*,state='user_confirmed',units=False,natures=False):
    snap=svc.get_import_view(batch)['snapshot']
    settings={'header_row':1,'data_start_row':2,'data_end_row':snap['max_row'],'sample_column':1,'unit_row':None}
    body={'settings':settings,'conflict_selections':{},'extra_excluded_rows':[],
        'exclusions_acknowledged':True,'declarations':{},'reviews':[]}
    ref={'review_state':state,'basis_type':'user_formal_review' if state=='user_confirmed' else 'temporary_inference',
         'reason':'合成测试逐项核对','evidence_refs':[]}
    body['reviews'].append({'target':{'axis':'structure'},**ref})
    for col,metric in [(2,'Na'),(3,'Cl'),(4,'TDS')]:
        body['reviews'].append({'target':{'axis':'metric','column':col},**ref})
        body['declarations'][str(col)]={'unit_selection':'mg/L' if units else None,
                                       'source_nature_selection':'measured' if natures else 'unverified'}
        if units: body['reviews'].append({'target':{'axis':'unit','column':col},**ref})
        if natures: body['reviews'].append({'target':{'axis':'source_nature','column':col},**ref})
    return body

def save(svc,batch,body,**extra):
    return svc.save_mapping_review(batch,body,command_id=extra.get('command_id',command()),
                                  expected_revision=extra.get('revision',svc.get_project_view().revision_id))

def build(svc,batch):
    return svc.build_trace_artifact(batch,command_id=command(),expected_revision=svc.get_project_view().revision_id)

def clean(svc,batch,policy=None):
    return svc.run_cleaning(batch,policy or {'method':1},command_id=command(),expected_revision=svc.get_project_view().revision_id)

def test_draft_without_units_reopens_and_cannot_become_formal(runtime,monkeypatch):
    svc,batch,raw=make_service(runtime)
    from application import importing
    monkeypatch.setattr(importing,'confirm',lambda *a,**k:pytest.fail('draft must not call old confirmation'))
    body=body_for(svc,batch,state='provisional')
    before=len(svc.query_audit());save(svc,batch,body)
    reopened=PreparationService.open_project(svc.repository.root,actor='重开者')
    view=reopened.get_preparation_view(batch)
    assert all(d['unit_selection'] is None for d in view['preparation']['input_declarations'])
    assert all(d['effective']['unit'] is None for d in view['preparation']['input_declarations'])
    assert [e['event_type'] for e in svc.query_audit()[before:]]==['layout_mapping_started','layout_mapping_completed']
    with pytest.raises(ValidationError,match='尚未正式'):
        build(svc,batch)

def test_e2e_and_repeated_operations_no_duplicate_audit_or_changed_original(runtime):
    svc,batch,raw=make_service(runtime);sha=file_sha256(raw)
    body=body_for(svc,batch,units=True,natures=True)
    save(svc,batch,body);count=len(svc.query_audit())
    assert save(svc,batch,body).reused and len(svc.query_audit())==count
    build(svc,batch);count=len(svc.query_audit())
    assert build(svc,batch).reused and len(svc.query_audit())==count
    clean(svc,batch);count=len(svc.query_audit())
    assert clean(svc,batch).reused and len(svc.query_audit())==count
    view=svc.get_preparation_view(batch);records=view['records']
    assert len(records)==4  # two samples times two ions; TDS preserved separately
    assert all(r['analysis_value'] is None for r in records if r['sample_id']=='S2')
    assert file_sha256(raw)==sha and not view['formal_calculation_available']
    assert set(view['preparation']['steps'][s] for s in ('pairing','cbe','qc','diagnostics'))=={'not_implemented'}
    store=AuditStore(svc.repository.database_path)
    assert store.verify_audit_chain().valid
    export=runtime/'完整 审计.jsonl'
    store.export_full_audit(export)
    assert verify_full_export(export).valid
    bdl=[e for e in store.query_events(event_type='bdl_handling_recorded')]
    assert bdl and all(e.sample_ids==('S2',) for e in bdl)
    assert not any(r.get('trace_id','').endswith('C3') for e in bdl for r in e.details.get('records',[]))

def test_nd_zero_rejected_before_intent_scan_or_audit(runtime,monkeypatch):
    svc,batch,_=make_service(runtime);save(svc,batch,body_for(svc,batch));build(svc,batch)
    before=svc.query_audit();intents=sorted((svc.repository.root/'intents').glob('*.json'))
    import application.cleaning_policy as policy
    monkeypatch.setattr(policy,'clean_records',lambda *a,**k:pytest.fail('scan executed for rejected policy'))
    with pytest.raises(ValidationError,match='ND禁止'):clean(svc,batch,{'method':0})
    assert svc.query_audit()==before and sorted((svc.repository.root/'intents').glob('*.json'))==intents

def test_unit_confirmation_independent_axes_and_batch_invalidation(runtime):
    svc,batch,_=make_service(runtime);body=body_for(svc,batch)
    save(svc,batch,body);build(svc,batch);clean(svc,batch)
    view=svc.get_preparation_view(batch)
    svc.confirm_unit(batch,{'column':2,'unit':'mg/L'},
        {'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'仅核对钠列单位','evidence_refs':[]},
        command_id=command(),expected_revision=view['revision_id'])
    prep=svc.get_preparation_view(batch)['preparation']
    na=next(d for d in prep['input_declarations'] if d['column_index']==2)
    cl=next(d for d in prep['input_declarations'] if d['column_index']==3)
    assert na['effective']=={'metric':'Na','unit':'mg/L','source_nature':None}
    assert cl['effective']['metric']=='Cl' and cl['effective']['unit'] is None
    assert prep['artifacts']['cleaning']['status']=='invalidated'
    assert prep['artifacts']['traces']['status']=='completed'
    clean(svc,batch)
    rows=svc.get_preparation_view(batch)['records']
    assert {r['effective_unit'] for r in rows if r['ion']=='Na'}=={'mg/L'}

def test_temporary_inference_cannot_be_formal_even_direct_service(runtime):
    svc,batch,_=make_service(runtime);body=body_for(svc,batch)
    body['reviews'][0]['basis_type']='temporary_inference'
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='临时推断'):save(svc,batch,body)
    assert svc.query_audit()==before

def test_explicit_duplicate_event_and_selected_none_are_preserved(runtime):
    svc,batch,_=make_service(runtime,[['S1',23,35.5,200],['S1',24,36,201]])
    save(svc,batch,body_for(svc,batch,units=True));build(svc,batch);clean(svc,batch)
    prep=svc.get_preparation_view(batch)['preparation'];table=load_traces(prep['artifacts']['traces']['value'])
    d=next(d for d in table.duplicates if d.ion=='Na')
    eid=duplicate_event_id(d.sheet,d.sample_id,d.ion,d.conflicting_trace_ids)
    svc.confirm_duplicates(batch,[{'event_id':eid,'selected_trace_id':None,'review':{
        'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'此重复来源不参与','evidence_refs':[]}}],
        command_id=command(),expected_revision=svc.get_project_view().revision_id)
    clean(svc,batch)
    prep=svc.get_preparation_view(batch)['preparation'];table=load_traces(prep['artifacts']['traces']['value'])
    assert table.query('S1','Na') is None and len(table.records)==4
    assert len(table.unresolved_duplicates)==1
    report=load_report(prep['artifacts']['cleaning']['report'])
    assert any(i.error_type=='DUPLICATE_SAMPLE_ION' and i.ion=='Na' and i.resolved for i in report.items)
    assert any(i.ion=='Cl' and not i.resolved for i in report.items)

def evidence_for(svc,batch,runtime,columns=None,rows=None):
    path=runtime/'实验室 合成说明.txt'
    text='合成验证依据：破折号表示未检出，钠检出限为0.2 mg/L；来源为实验室检测记录。'
    path.write_text(text,encoding='utf-8')
    snap=svc.get_import_view(batch)['snapshot']
    return {'evidence_id':command(),'evidence_kind':'laboratory_statement',
        **svc.get_evidence_source_info(batch,str(path)),
        'applies_to':{'source_sha256':snap['file_sha256'],'sheet':snap['sheet'],
                      'columns':columns or [2,3,4],'rows':rows or [2,3]},
        'original_excerpt':text,'source_locator':{'description':'合成说明第一行'}}

def test_formal_note_dash_nd_and_external_limit_audited_before_publication(runtime):
    svc,batch,_=make_service(runtime)
    body=body_for(svc,batch,units=True);save(svc,batch,body);build(svc,batch)
    e=evidence_for(svc,batch,runtime)
    refs=[{k:e[k] for k in ('evidence_id','source_sha256','source_locator')}]
    body['reviews']=[{'target':{'axis':'marker','trace_id':svc.get_import_view(batch)['snapshot']['file_sha256'][:12]+':地下水!C3'},
        'decision':'nd','review_state':'user_confirmed','basis_type':'laboratory_statement',
        'reason':'依据原表注核对含义','evidence_refs':refs}]
    body['evidence_records']=[e]
    count=len(svc.query_audit())
    save(svc,batch,body)
    assert all(event['sample_ids']==['S2'] for event in svc.query_audit()[count:])
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='ND禁止'):clean(svc,batch,{'method':0})
    assert svc.query_audit()==before
    tid=svc.get_import_view(batch)['snapshot']['file_sha256'][:12]+':地下水!B3'
    clean(svc,batch,{'method':1,'limits':{tid:{'value':0.2,'unit':'mg/L','limit_type':'LOD',
        'review_state':'user_confirmed','basis_type':'laboratory_statement','reason':'按实验室原件确认界限','evidence_refs':refs}}})
    prep=svc.get_preparation_view(batch)['preparation']
    result=load_cleaning(prep['artifacts']['cleaning']['value'])
    assert next(r for r in result.records if r.trace_id==tid).analysis_value==0.1
    confirmations=[x for x in svc.query_audit() if x['object_type']=='detection_limit']
    assert len(confirmations)==2 and all(x['sample_ids']==['S2'] for x in confirmations)
    assert svc.get_project_view().writes_allowed

def test_evidence_wrong_scope_or_sha_rejected_without_writes(runtime):
    svc,batch,_=make_service(runtime);body=body_for(svc,batch,units=True)
    e=evidence_for(svc,batch,runtime,columns=[3])
    body['evidence_records']=[e]
    body['declarations']['2']['source_nature_selection']='formula_derived'
    body['reviews']=[{'target':{'axis':'source_nature','column':2},'review_state':'user_confirmed',
        'basis_type':'laboratory_statement','reason':'按实验室派生关系核对',
        'evidence_refs':[{k:e[k] for k in ('evidence_id','source_sha256','source_locator')}]}]
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='适用范围'):save(svc,batch,body)
    assert svc.query_audit()==before
    e['source_sha256']='f'*64
    with pytest.raises(ValidationError,match='SHA'):save(svc,batch,body)
    assert svc.query_audit()==before

def test_formula_source_not_measured_and_unit_not_a_formula_gate(runtime):
    svc,batch,_=make_service(runtime,[['S1','=23*2',35.5,200],['S2',23,35.5,210]])
    body=body_for(svc,batch,units=True,natures=True)
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='已知公式'):save(svc,batch,body)
    assert svc.query_audit()==before
    body=body_for(svc,batch,units=True)
    save(svc,batch,body);build(svc,batch);clean(svc,batch)
    prep=svc.get_preparation_view(batch)['preparation']
    report=load_report(prep['artifacts']['cleaning']['report'])
    assert any(i.error_type=='FORMULA_DERIVED' and not i.resolved for i in report.items)
    assert report.blocking_reasons

def test_cross_batch_sample_ids_only_current_participants(runtime):
    svc,batch,_=make_service(runtime,[['S1',23,35.5,200]])
    save(svc,batch,body_for(svc,batch,units=True));build(svc,batch);clean(svc,batch)
    path=runtime/'第二批.xlsx';book=Workbook();sheet=book.active;sheet.title='地下水'
    sheet.append(['名称','Na+','Cl-','TDS']);sheet.append(['S2',23,35.5,200]);book.save(path)
    svc.register_source(path,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    second=next(k for k in svc.get_project_view().state['batches'] if k!=batch)
    svc.parse_source(second,'地下水',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    save(svc,second,body_for(svc,second,units=True));build(svc,second);clean(svc,second)
    events=svc.query_audit(batch_id=second)
    assert all('S1' not in e['sample_ids'] for e in events)
    assert all(e['batch_id']==second for e in svc.query_audit(sample_id='S2'))

def test_real_current_report_rejects_formal_gate_with_missing_unit(runtime):
    import pandas as pd
    from core.consistency import compute_cbe_verified,UnconfirmedIssueError
    svc,batch,_=make_service(runtime,[['S1',23,35.5,200]])
    save(svc,batch,body_for(svc,batch));build(svc,batch);clean(svc,batch)
    prep=svc.get_preparation_view(batch)['preparation']
    with pytest.raises(UnconfirmedIssueError):
        compute_cbe_verified(pd.DataFrame({'Na':[23],'Cl':[35.5]},index=['S1']),{'Na':'mg/L','Cl':'mg/L'},
            pd.DataFrame({'Na':[1],'Cl':[1]},index=['S1']),
            trace_table=load_traces(prep['artifacts']['traces']['value']),
            detection_report=load_report(prep['artifacts']['cleaning']['report']))
