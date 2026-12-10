"""Actual upstream entrypoints, historical trace, external inputs and real Excel copy."""
import copy
import io
import json
import os
from pathlib import Path
import shutil
import sys
from uuid import uuid4
import zipfile
import pytest
from test_batch5_export_contracts import HERE,b5_template,b5_ready,b5_exported_template,b5_exported,submit,request,saved,profile,runtime_root
from test_quality_service import prepared,command,add_evidence,verify
from batch5.export_service import ExportService
from batch5.export_models import digest
from batch5.verify_bundle import verify_bundle
from application import storage
from application.errors import ValidationError
from application.bulk_preparation import mapping_body,structure_review
from application.calculation_codecs import load_verified
from quality_service import QualityService


@pytest.mark.parametrize('entry',['register_source','parse_source','save_mapping_review','confirm_unit','build_trace_artifact',
    'run_cleaning','run_cbe_verified','approve_external_inputs','prepare_approved_inputs','confirm_external_formula_use',
    'save_quality_profile','verify_evidence_for_target','run_quality_checks','run_diagnostics'])
def test_E06_actual_upstream_entry_retains_old_record_and_rechecks_export(b5_exported,entry):
    svc,bid,root,r=b5_exported;q=svc.quality;obj=copy.deepcopy(saved(svc,r));before=copy.deepcopy(svc.get_project_view().state['batches'])
    kw={'command_id':command(),'expected_revision':q.get_project_view().revision_id}
    raw=q.repository.root/before[bid]['source']['path']
    if entry=='register_source':
        external=root/'new_source.xlsx';shutil.copyfile(raw,external);q.register_source(external,batch_id=command(),**kw)
    elif entry=='parse_source':assert q.parse_source(bid,'water',**kw).reused
    elif entry=='save_mapping_review':
        body=mapping_body(q.get_preparation_view(bid)['preparation']['mapping'])
        body['reviews']=[{'target':{'axis':'structure'},'review_state':'user_confirmed','basis_type':'user_formal_review',
            'reason':'Batch5逐入口结构复核','evidence_refs':[]}];q.save_mapping_review(bid,body,**kw)
    elif entry=='confirm_unit':q.confirm_unit(bid,{'column':2,'unit':'meq/L'},
        {'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'独立测试变更单位以验证导出失效','evidence_refs':[]},**kw)
    elif entry=='build_trace_artifact':q.build_trace_artifact(bid,**kw)
    elif entry=='run_cleaning':q.run_cleaning(bid,{'method':2},**kw)
    elif entry=='run_cbe_verified':q.run_cbe_verified(bid,{'branch':'raw'},**kw)
    elif entry=='approve_external_inputs':q.approve_external_inputs(bid,columns=list(range(2,15)),
        units={c:('无量纲' if c==12 else 'µS/cm'if c==13 else '°C'if c==14 else 'mg/L')for c in range(2,15)},
        provider='独立新输入提供者',note='Batch5独立测试重新批准；修正依据未独立核实',acknowledged=True,**kw)
    elif entry=='prepare_approved_inputs':q.prepare_approved_inputs(bid,expected_revision=kw['expected_revision'])
    elif entry=='confirm_external_formula_use':q.confirm_external_formula_use(bid,**kw)
    elif entry=='save_quality_profile':profile(q,bid)
    elif entry=='verify_evidence_for_target':e=add_evidence(q,bid);verify(q,bid,e)
    elif entry=='run_quality_checks':q.run_quality_checks(bid,{'branch':'raw'},**kw)
    else:
        qr=q.run_quality_checks(bid,{'branch':'raw'},**kw)
        q.run_diagnostics(bid,qr.object_id,command_id=command(),expected_revision=qr.revision_id)
    view=svc.get_project_view();assert view.writes_allowed,view.blockers
    assert view.state['exports']['objects'][r.object_id]==obj
    row=svc.get_export(r.object_id,expected_revision=view.revision_id)
    changed=before!=view.state['batches']
    assert row['content_status']==('invalidated'if changed else 'current')
    if changed:
        with pytest.raises(ValidationError):svc.read_download(r.object_id,expected_revision=view.revision_id)
    assert svc.read_download(r.object_id,expected_revision=view.revision_id,history=True)['sha256']==obj['package']['sha256']
    assert ExportService(svc.repository.root,actor='重开核对者').get_export(r.object_id,expected_revision=view.revision_id)['content_status']==row['content_status']


def test_E01_E04_qc_diagnostics_index_no_attachment_and_external_limits(b5_ready):
    svc,bid,_=b5_ready;q=svc.quality
    qr=q.run_quality_checks(bid,{'branch':'raw'},command_id=command(),expected_revision=q.get_project_view().revision_id)
    q.run_diagnostics(bid,qr.object_id,command_id=command(),expected_revision=qr.revision_id)
    r=submit(svc,request(bid));obj=saved(svc,r)
    with zipfile.ZipFile(svc.repository.root/obj['package']['path'])as z:
        index=json.loads(z.read('result_index.json'));bykind={i['kind']:i for i in index['objects']}
        assert set(bykind)=={'cbe','quality','diagnostics'}
        assert bykind['quality']['report_run_id'] and bykind['diagnostics']['report_run_id']
        for row in obj['files']:
            assert row['purpose']not in ('quality_report','diagnostic_report')
        trace=json.loads(z.read('batches/'+bid+'/identity_and_trace.json'))
        assert '未独立核实'in trace['external_input_notice']
        assert trace['producer_inputs'][bid]['preparation']['evidence_records']
    from quality_codecs import load_quality
    report=load_quality(q.get_project_view().state['batches'][bid]['quality']['artifacts'][qr.object_id]['value'])
    assert any(f.rule_id=='mad_outlier'and f.status=='not_assessable'for f in report.findings)


def test_E05_history_uses_producer_trace_and_reexport_new_id(b5_exported):
    svc,bid,_,r=b5_exported;old=copy.deepcopy(saved(svc,r));ref=old['object_refs'][0]
    original=svc.get_result_details(ref,expected_revision=svc.get_project_view().revision_id)
    q=svc.quality;q.run_cleaning(bid,{'method':2},command_id=command(),expected_revision=q.get_project_view().revision_id)
    q.confirm_external_formula_use(bid,command_id=command(),expected_revision=q.get_project_view().revision_id)
    new_cbe=q.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=q.get_project_view().revision_id)
    after=svc.get_result_details(ref,expected_revision=new_cbe.revision_id)
    assert after['artifact']==original['artifact'] and after['producer_revision_id']==original['producer_revision_id']
    index=svc.list_results(expected_revision=new_cbe.revision_id,include_history=True)
    assert next(i for i in index if i['object_id']==ref['object_id'])['current_status']=='historical'
    new=submit(svc,request(bid));assert new.object_id!=r.object_id and saved(svc,r)==old


@pytest.mark.parametrize('state',['provisional','blocked','no_cbe'])
def test_E02_no_formal_results_not_invented_and_audit_available(state):
    from tests.test_stage4_calculation_inputs import make_project
    root=runtime_root()/uuid4().hex[:8];root.mkdir()
    old,bid,_,_=make_project(root,state='provisional'if state=='provisional'else 'user_confirmed',name='p')
    if state!='no_cbe':old.run_cbe_verified(bid,{'branch':'corrected'if state=='blocked'else 'raw'},command_id=command(),expected_revision=old.get_project_view().revision_id)
    svc=ExportService(old.repository.root,actor='独立导出者');rev=svc.get_project_view().revision_id
    with pytest.raises(ValidationError):svc.preflight(request(bid),expected_revision=rev)
    r=submit(svc,request(mode='audit_full'));record=saved(svc,r)
    assert verify_bundle(svc.repository.root/record['package']['path'])['numeric_payloads']=='not_applicable'


@pytest.mark.parametrize('token',['ND','<0.05','<检出限','—',' ',0])
def test_E03_bdl_and_raw_text_preserved_in_export(token):
    from tests.test_stage4_calculation_inputs import make_project,GOLD
    root=runtime_root()/uuid4().hex[:8];root.mkdir();old,bid,_,_=make_project(root,rows=[['0001',token,*GOLD[1:]],['B',*GOLD]],name='p')
    old.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=old.get_project_view().revision_id)
    svc=ExportService(old.repository.root,actor='独立导出者');view=svc.get_project_view()
    prep=copy.deepcopy(view.state['batches'][bid]['preparation'])
    current=view.state['batches'][bid]['analysis'];a=current['artifacts'][current['current']['cbe']]
    r=submit(svc,request(bid)if a['outcome']=='completed'else request(mode='audit_full'))
    assert svc.get_project_view().state['batches'][bid]['preparation']==prep
    with zipfile.ZipFile(svc.repository.root/saved(svc,r)['package']['path'])as z:
        for n in z.namelist():
            if n.startswith('evidence/objects/'):
                item=json.loads(z.read(n));assert item['producer_inputs'][bid]['preparation']==prep


def test_E06_pairing_and_confirmations_actual_paths():
    sys.path.insert(0,str(HERE.parent/'hydrochem_datalab/tests'))
    from tests.test_stage4_calculation_pairing import paired_project
    from tests.test_stage4_calculation_inputs import review
    root=runtime_root()/uuid4().hex[:8];root.mkdir();old,bids=paired_project(root,formula=True);bid=bids[1]
    svc=ExportService(old.repository.root,actor='导出测试者');r=submit(svc,request(mode='audit_full'));original=copy.deepcopy(saved(svc,r))
    old.run_pairing(bid,{'peer_batch_ids':[bids[0]],'tolerance':.01},command_id=command(),expected_revision=old.get_project_view().revision_id)
    analysis=old.get_analysis_view(bid)['analysis'];pair=analysis['artifacts'][analysis['current']['pairing']]
    link=pair['links'][0];refs=old.get_analysis_view(bid)['evidence_options']
    old.confirm_pairing_issue(bid,{'generation_id':pair['link_context']['generation_id'],'event_id':link['event_id']},
        {**review(),'evidence_refs':refs},command_id=command(),expected_revision=old.get_project_view().revision_id)
    issue=next(i for i in old.get_analysis_view(bid)['source_issues']if not i['resolved']and i['error_type']=='FORMULA_DERIVED')
    refs=[{k:e[k]for k in ('evidence_id','source_sha256','source_locator')}for e in old.get_preparation_view(bid)['preparation']['evidence_records']]
    old.confirm_analysis_issue(bid,issue['event_id'],{**review(),'evidence_refs':refs},command_id=command(),expected_revision=old.get_project_view().revision_id)
    view=svc.get_project_view();assert view.writes_allowed,view.blockers
    assert svc.get_export(r.object_id,expected_revision=view.revision_id)['content_status']=='invalidated'and saved(svc,r)==original


def test_E06_duplicate_selection_preserves_unselected_originals():
    from tests.test_stage4_calculation_inputs import make_project,review,GOLD
    from core.duplicate_utils import duplicate_event_id
    root=runtime_root()/uuid4().hex[:8];root.mkdir();old,bid,_,_=make_project(root,rows=[['A',*GOLD],['A',101,*GOLD[1:]]],name='p')
    svc=ExportService(old.repository.root,actor='导出测试者');r=submit(svc,request(mode='audit_full'))
    table=old._traces(old.get_project_view().state['batches'][bid]['preparation']);d=table.duplicates[0]
    old.confirm_duplicates(bid,[{'event_id':duplicate_event_id(d.sheet,d.sample_id,d.ion,d.conflicting_trace_ids),
        'selected_trace_id':d.conflicting_trace_ids[0],'review':review()}],command_id=command(),expected_revision=old.get_project_view().revision_id)
    assert svc.get_export(r.object_id,expected_revision=svc.get_project_view().revision_id)['content_status']=='invalidated'
    assert len(old._traces(old.get_project_view().state['batches'][bid]['preparation']).records)==len(table.records)


def test_X01_real_excel_copy_to_new_project_and_original_sha_unchanged():
    configured=os.environ.get('HYDROCHEM_BATCH5_REAL_XLSX')
    if not configured:pytest.skip('HYDROCHEM_BATCH5_REAL_XLSX not supplied; real-user acceptance remains deferred')
    original=Path(configured).expanduser().resolve();assert original.is_file()
    sha=storage.file_sha256(original);root=runtime_root()/uuid4().hex[:8];root.mkdir();raw=root/'real.xlsx';shutil.copyfile(original,raw)
    q=QualityService.create_project(root/'p',actor='Batch5实表隔离测试者',command_id=command())
    q.register_source(raw,command_id=command(),expected_revision=q.get_project_view().revision_id);bid=next(iter(q.get_project_view().state['batches']))
    sheet=q.list_source_sheets(bid)[0];q.parse_source(bid,sheet,command_id=command(),expected_revision=q.get_project_view().revision_id)
    snap=q.get_import_view(bid)['snapshot'];fields={'1':None,'2':'TDS','3':'EC','4':'pH','5':'F','6':'Cl','7':'NO3','8':'HCO3','9':'SO4','10':'Na','11':'K','12':'Mg','13':'Ca'}
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':snap['max_row'],'sample_column':1,'unit_row':None},
        'column_fields':fields,'conflict_selections':{},'extra_excluded_rows':[],'exclusions_acknowledged':True}
    q.save_mapping_review(bid,structure_review(q.preview_preparation(bid,body)),command_id=command(),expected_revision=q.get_project_view().revision_id)
    q.approve_external_inputs(bid,columns=list(range(2,14)),units={c:('µS/cm'if c==3 else '无量纲'if c==4 else 'mg/L')for c in range(2,14)},
        provider='独立实表技术测试输入',note='仅本次独立测试批准；修正依据未独立核实；不继承用户项目记录',acknowledged=True,
        command_id=command(),expected_revision=q.get_project_view().revision_id)
    q.prepare_approved_inputs(bid,expected_revision=q.get_project_view().revision_id)
    pre=q.get_quality_preflight(bid,expected_revision=q.get_project_view().revision_id)
    assert len(pre['context']['sample_ids'])==25 and len(pre['context']['ions'])==225 and len(pre['context']['references'])==75
    q.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=q.get_project_view().revision_id)
    svc=ExportService(q.repository.root,actor='Batch5实表独立导出者');r=submit(svc,request(bid));obj=saved(svc,r)
    assert verify_bundle(svc.repository.root/obj['package']['path'])['numeric_payloads']=='verified'
    assert storage.file_sha256(original)==storage.file_sha256(raw)==sha


def test_partial_coverage_is_explicit_and_cross_project_refs_rejected(b5_ready):
    svc,bid,root=b5_ready;q=svc.quality;v=q.get_project_view();raw=root/'other.xlsx'
    shutil.copyfile(q.repository.root/v.state['batches'][bid]['source']['path'],raw)
    q.register_source(raw,batch_id=command(),command_id=command(),expected_revision=v.revision_id)
    revision=svc.get_project_view().revision_id
    with pytest.raises(ValidationError):svc.preflight(request(),expected_revision=revision)
    plan=svc.preflight(request(allow_partial=True),expected_revision=revision)
    assert plan['scope']['coverage']=='partial'and len(plan['scope']['missing'])==1
    r=submit(svc,request(allow_partial=True));assert saved(svc,r)['scope']==plan['scope']
    other=QualityService.create_project(root/'other_p',actor='其他项目',command_id=command())
    s2=ExportService(other.repository.root,actor='其他项目')
    with pytest.raises(ValidationError):s2.get_result_details(saved(svc,r)['object_refs'][0],expected_revision=s2.get_project_view().revision_id)


def test_E06_switch_sheet_and_return_never_reuses_old_export():
    from openpyxl import load_workbook
    root=runtime_root()/uuid4().hex[:8];root.mkdir();source=root/'two.xlsx'
    base=root/'base';base.mkdir();_,_,raw=prepared(base)
    book=load_workbook(raw);book.copy_worksheet(book['water']).title='other';book.save(source)
    target=root/'active';target.mkdir();q,bid,_=prepared(target,source_file=source,cbe=True)
    svc=ExportService(q.repository.root,actor='切表测试者');r=submit(svc,request(bid));old=saved(svc,r)
    q.parse_source(bid,'other',command_id=command(),expected_revision=q.get_project_view().revision_id)
    assert svc.get_export(r.object_id,expected_revision=svc.get_project_view().revision_id)['content_status']=='invalidated'
    q.parse_source(bid,'water',command_id=command(),expected_revision=q.get_project_view().revision_id)
    assert svc.get_export(r.object_id,expected_revision=svc.get_project_view().revision_id)['content_status']=='invalidated'and saved(svc,r)==old


@pytest.mark.parametrize('axis',['metric','unit','source_nature','excluded_rows'])
def test_E06_mapping_axes_are_real_writes_and_keep_historical_package(b5_exported,axis):
    svc,bid,_,r=b5_exported;q=svc.quality;original=copy.deepcopy(saved(svc,r));prep=q.get_preparation_view(bid)['preparation']
    body=mapping_body(prep['mapping'])
    if axis=='excluded_rows':
        body['extra_excluded_rows']=[3];body['exclusions_acknowledged']=True;target={'axis':'structure'}
    else:target={'axis':axis,'column':2}
    body['reviews']=[{'target':target,'review_state':'provisional'if axis=='source_nature'else'user_confirmed',
        'basis_type':'temporary_inference'if axis=='source_nature'else'user_formal_review','reason':'本轮逐轴保存以验证导出失效','evidence_refs':[]}]
    q.save_mapping_review(bid,body,command_id=command(),expected_revision=q.get_project_view().revision_id)
    view=svc.get_project_view();assert view.writes_allowed,view.blockers
    assert svc.get_export(r.object_id,expected_revision=view.revision_id)['content_status']=='invalidated'and saved(svc,r)==original


@pytest.mark.parametrize('metric',['TDS','pH','EC'])
def test_E04_nonion_exclusion_and_restoration_keep_raw_and_invalidate(b5_exported,metric):
    svc,bid,_,r=b5_exported;q=svc.quality;old=copy.deepcopy(saved(svc,r));before=copy.deepcopy(q.get_project_view().state['batches'][bid])
    pre=q.get_quality_preflight(bid,expected_revision=q.get_project_view().revision_id)
    raw=next(ref for ref in pre['context']['references']if ref['sample_id']=='A'and ref['metric']==metric)
    for role,participates in [('unknown',False),('nonindependent_derived',False),('independent_measurement',True)]:
        q.save_quality_profile(bid,{'water_types':{},'references':{'A|'+metric:{'reference_id':raw['reference_id'],'role':role,
            'participates':participates,'reason':'独立测试明确记录排除或恢复理由'}},'review_state':'user_confirmed','reason':'独立参考角色三态验证'},
            command_id=command(),expected_revision=q.get_project_view().revision_id)
        result=q.run_quality_checks(bid,{'branch':'raw'},command_id=command(),expected_revision=q.get_project_view().revision_id)
        view=q.get_project_view();assert view.writes_allowed,view.blockers
        assert view.state['batches'][bid]['import_parse']==before['import_parse']and view.state['batches'][bid]['preparation']==before['preparation']
        assert svc.get_export(r.object_id,expected_revision=view.revision_id)['content_status']=='invalidated'and saved(svc,r)==old
    current=svc.list_results(expected_revision=q.get_project_view().revision_id)
    ref=next(row['ref']for row in current if row['kind']=='quality')
    assert any('reference_id'in source for source in ref['source_refs'])
