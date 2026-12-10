"""Batch4 integrations against published preparation and isolated workbooks."""
import copy
import json
import os
import shutil
import sys
from pathlib import Path
import pytest
from test_quality_service import IONS, command, prepared, ready, runtime, template, add_evidence, verify, qc, artifact
from quality_service import QualityService
from quality_service import canonical_target
from application.errors import ValidationError
from application.storage import file_sha256


def test_I07_cross_project_same_source_hash_does_not_cross_load(ready,runtime):
    a,bid,source=ready
    twin_path=runtime/'twin';twin_path.mkdir()
    b,bid2,twin_source=prepared(twin_path,source_file=source)
    assert a.get_project_view().project_id!=b.get_project_view().project_id
    assert a.get_project_view().state['batches'][bid]['source']['sha256']==b.get_project_view().state['batches'][bid2]['source']['sha256']
    assert file_sha256(source)==file_sha256(twin_source)
    evidence=add_evidence(a,bid);verify(a,bid,evidence)
    view=b.get_project_view()
    bad={'evidence_id':evidence['evidence_id'],'source_sha256':evidence['source_sha256'],'source_locator':evidence['source_locator']}
    with pytest.raises(ValidationError):
        b._require_verified_evidence(view,bid2,'source_nature_proof',{'kind':'source_nature','column':2,'decision':'formula_derived'},[bad])
    assert b.get_project_view().revision_id==view.revision_id


def test_I06_QG06_final_candidate_validation_invalidates_qc_and_diagnostic(ready):
    svc,bid,_=ready;q=qc(svc,bid)
    d=svc.run_diagnostics(bid,q.object_id,command_id=command(),expected_revision=q.revision_id)
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation'];body=mapping_body(prep['mapping'])
    body['declarations']={'2':{'unit_selection':'meq/L'}}
    body['reviews']=[{'target':{'axis':'unit','column':2},'review_state':'user_confirmed','basis_type':'user_formal_review',
        'reason':'独立测试验证上游单位变化使既有质量结果失效','evidence_refs':[]}]
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    qview=svc.get_quality_view(bid,expected_revision=svc.get_project_view().revision_id)['quality']
    assert qview['artifacts'][q.object_id]['status']=='invalidated'
    assert qview['artifacts'][d.object_id]['status']=='invalidated'


def test_E10_existing_external_approval_is_never_promoted(ready):
    svc,bid,_=ready;prep=svc.get_preparation_view(bid)['preparation']
    assert all(not option['eligible'] for option in prep['evidence_reference_options'])
    q=svc.get_project_view().state['batches'][bid].get('quality',{})
    assert not q.get('evidence_verifications')
    assert all(e['source_locator'].get('external_calculation_authorization',{}).get('correction_verification')=='not_independently_verified'
               for e in prep['evidence_records'] if 'external_calculation_authorization' in e['source_locator'])


def test_E07_pages_consume_the_registered_evidence_projection(ready):
    svc,bid,_=ready
    options=svc.get_preparation_view(bid)['preparation']['evidence_reference_options']
    assert options and all({'classification','eligible','state','label'} <= set(row) for row in options)
    assert not any(row['eligible'] for row in options)
    for name in ('4_分步输入准备.py','5_配对与CBE_分步衔接.py'):
        page=(Path(__file__).resolve().parents[1]/'pages'/name).read_text(encoding='utf-8')
        assert 'external_metadata' not in page and 'authorization_metadata' not in page
    assert any('待核实' in row['label'] or '已批准' in row['label'] for row in options)


def test_E08_real_pairing_requires_evidence_from_every_exact_participant(runtime):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'hydrochem_datalab'/'tests'))
    from tests.test_stage4_calculation_pairing import paired_project
    legacy,bids=paired_project(runtime,formula=True);bid=bids[1]
    legacy.run_pairing(bid,{'peer_batch_ids':[bids[0]],'tolerance':.01},
        command_id=command(),expected_revision=legacy.get_project_view().revision_id)
    analysis=legacy.get_analysis_view(bid)['analysis']
    pair=analysis['artifacts'][analysis['current']['pairing']]
    assert pair['links']
    link=pair['links'][0]
    svc=QualityService.open_project(legacy.repository.root,actor='Batch4跨表核实测试者')
    target={'kind':'pairing','generation_id':pair['link_context']['generation_id'],'event_id':link['event_id']}
    state=svc.get_project_view().state
    canonical=canonical_target(state,bid,'correction_proof',target)
    cells=link['qualified_cells']
    assert len(canonical['scopes'])==len(cells)
    assert all(scope['rows'][0]==2 for scope in canonical['scopes'])
    with pytest.raises(ValidationError,match='缺失或不唯一'):
        canonical_target(state,bid,'correction_proof',{**target,'event_id':'missing-event'})
    doubled=copy.deepcopy(state)
    doubled['batches'][bid]['analysis']['artifacts']['duplicate-generation']=copy.deepcopy(pair)
    # Historical object copies do not compete with the actual current pointer.
    assert canonical_target(doubled,bid,'correction_proof',target)==canonical
    owner=next(scope['batch_id'] for scope in canonical['scopes'])
    other=next(candidate for candidate in bids if candidate!=owner)
    evidence=state['batches'][other]['preparation']['evidence_records'][0]
    request={'purpose':'correction_proof','target':target,
        'evidence_refs':[{'owner_batch_id':other,'evidence_id':evidence['evidence_id']}],
        'verification_decision':'verified_for_target',
        'review':{'review_state':'user_confirmed','basis_type':'user_formal_review',
                  'reason':'独立测试验证配对依据不得跨错误工作表引用'},'acknowledged':True}
    with pytest.raises(ValidationError):
        svc.verify_evidence_for_target(bid,request,command_id=command(),
            expected_revision=svc.get_project_view().revision_id)


def test_E09_changed_registered_evidence_cannot_reuse_prior_verification(ready):
    svc,bid,_=ready;evidence=add_evidence(svc,bid);verify(svc,bid,evidence)
    view=svc.get_project_view();before_pointer=(svc.repository.root/'current.json').read_bytes()
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation'];body=mapping_body(prep['mapping'])
    changed=copy.deepcopy(prep['evidence_records'])
    changed[0]['applies_to']['rows']=[2]
    body['evidence_records']=changed
    with pytest.raises(ValidationError):
        svc.save_mapping_review(bid,body,command_id=command(),expected_revision=view.revision_id)
    after=svc.get_project_view()
    assert after.revision_id==view.revision_id and (svc.repository.root/'current.json').read_bytes()==before_pointer
    assert evidence['evidence_id'] in {r['evidence_id'] for r in
        after.state['batches'][bid]['preparation']['evidence_records']}


def _tree_hashes(root):
    return {str(p.relative_to(root)):file_sha256(p) for p in root.rglob('*') if p.is_file()}


def _persisted_quality(svc,bid):
    from application import storage
    pointer=storage.read_json(svc.repository.root/'current.json')
    return storage.read_json(svc.repository.root/'revisions'/pointer['revision_id']/'manifest.json')['state']['batches'][bid]['quality']


@pytest.mark.parametrize('mode',['legacy','batch4'])
@pytest.mark.parametrize('entry',['register_source','parse_source','save_mapping_review','confirm_unit',
    'build_trace_artifact','run_cleaning','run_cbe_verified','approve_external_inputs','prepare_approved_inputs',
    'confirm_external_formula_use'])
def test_VC04_VC05_I05_each_actual_upstream_entry_preserves_namespace(ready,mode,entry):
    from ui_approved_calculation import ApprovedCalculationService
    from application.bulk_preparation import mapping_body
    svc,bid,raw=ready;q=qc(svc,bid)
    original=_persisted_quality(svc,bid)
    active=(ApprovedCalculationService if mode=='legacy' else QualityService).open_project(
        svc.repository.root,actor='Batch4独立测试者')
    revision=active.get_project_view().revision_id
    kwargs={'command_id':command(),'expected_revision':revision}
    changed=False
    if entry=='register_source':
        active.register_source(raw,batch_id=command(),**kwargs);changed=True
    elif entry=='parse_source':
        assert active.parse_source(bid,'water',**kwargs).reused
    elif entry=='save_mapping_review':
        body=mapping_body(active.get_preparation_view(bid)['preparation']['mapping'])
        body['reviews']=[{'target':{'axis':'structure'},'review_state':'user_confirmed',
            'basis_type':'user_formal_review','reason':'逐入口隔离测试重新核对结构范围','evidence_refs':[]}]
        active.save_mapping_review(bid,body,**kwargs);changed=True
    elif entry=='confirm_unit':
        active.confirm_unit(bid,{'column':2,'unit':'meq/L'},
            {'review_state':'user_confirmed','basis_type':'user_formal_review',
             'reason':'仅独立测试验证单位变化失效','evidence_refs':[]},**kwargs);changed=True
    elif entry=='build_trace_artifact':
        active.build_trace_artifact(bid,**kwargs)
    elif entry=='run_cleaning':
        active.run_cleaning(bid,{'method':2},**kwargs);changed=True
    elif entry=='run_cbe_verified':
        active.run_cbe_verified(bid,{'branch':'raw'},**kwargs);changed=True
    elif entry=='approve_external_inputs':
        active.approve_external_inputs(bid,columns=list(range(2,15)),
            units={c:('无量纲' if c==12 else 'µS/cm' if c==13 else '°C' if c==14 else 'mg/L') for c in range(2,15)},
            provider='独立测试提供者',note='独立测试批准新版本的外部数据；修正依据未独立核实',acknowledged=True,**kwargs);changed=True
    elif entry=='prepare_approved_inputs':
        active.prepare_approved_inputs(bid,expected_revision=revision)
    else:
        active.confirm_external_formula_use(bid,**kwargs)
    current=svc.get_project_view()
    assert current.writes_allowed,current.blockers
    stored=_persisted_quality(svc,bid)
    assert stored['artifacts'][q.object_id]['value']==original['artifacts'][q.object_id]['value']
    assert stored['commands']==original['commands'] and stored['current']==original['current']
    if mode=='legacy':
        assert stored==original
    else:
        assert type(active.repository).__name__=='QualityRepository'
    if changed:
        assert current.state['batches'][bid]['quality']['artifacts'][q.object_id]['status']=='invalidated'


@pytest.mark.parametrize('mode',['legacy','batch4'])
def test_VC04_VC05_I05_duplicate_selection_is_a_real_write(mode,runtime):
    from tests.test_stage4_calculation_inputs import make_project,review,GOLD
    legacy,bid,_,_=make_project(runtime,rows=[['A',*GOLD],['A',101,*GOLD[1:]]])
    svc=QualityService.open_project(legacy.repository.root,actor='独立测试者');q=qc(svc,bid)
    original=_persisted_quality(svc,bid)
    active=legacy if mode=='legacy' else svc
    table=active._traces(active.get_project_view().state['batches'][bid]['preparation'])
    from core.duplicate_utils import duplicate_event_id
    duplicate=table.duplicates[0]
    active.confirm_duplicates(bid,[{'event_id':duplicate_event_id(duplicate.sheet,duplicate.sample_id,
        duplicate.ion,duplicate.conflicting_trace_ids),'selected_trace_id':duplicate.conflicting_trace_ids[0],
        'review':review()}],command_id=command(),expected_revision=active.get_project_view().revision_id)
    after=svc.get_project_view()
    assert after.writes_allowed and after.state['batches'][bid]['quality']['artifacts'][q.object_id]['status']=='invalidated'
    assert _persisted_quality(svc,bid)['artifacts'][q.object_id]['value']==original['artifacts'][q.object_id]['value']
    if mode=='legacy':assert _persisted_quality(svc,bid)==original


@pytest.mark.parametrize('mode',['legacy','batch4'])
@pytest.mark.parametrize('entry',['run_pairing','confirm_pairing_issue','confirm_analysis_issue'])
def test_VC04_VC05_I05_pair_and_scientific_confirmations_are_real_writes(runtime,mode,entry):
    from tests.test_stage4_calculation_pairing import paired_project
    from tests.test_stage4_calculation_inputs import review
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'hydrochem_datalab'/'tests'))
    legacy,bids=paired_project(runtime,formula=True);bid=bids[1]
    svc=QualityService.open_project(legacy.repository.root,actor='独立测试者')
    active=legacy if mode=='legacy' else svc
    request={'peer_batch_ids':[bids[0]],'tolerance':.01}
    if entry=='confirm_pairing_issue':
        active.run_pairing(bid,request,command_id=command(),expected_revision=active.get_project_view().revision_id)
        analysis=active.get_analysis_view(bid)['analysis'];pair=analysis['artifacts'][analysis['current']['pairing']]
        link=pair['links'][0]
        target={'kind':'pairing','generation_id':pair['link_context']['generation_id'],'event_id':link['event_id']}
    elif entry=='confirm_analysis_issue':
        issues=active.get_analysis_view(bid)['source_issues']
        item=next(i for i in issues if not i['resolved'] and i['error_type']=='FORMULA_DERIVED')
        target={'kind':'formula','event_id':item['event_id']}
    else:target=None
    refs=active.get_analysis_view(bid)['evidence_options']
    if entry=='confirm_analysis_issue':
        refs=[r for r in active.get_preparation_view(bid)['preparation']['evidence_records']
            if r['evidence_id'] in {ref['evidence_id'] for ref in active.get_analysis_view(bid)['evidence_options']}]
        refs=[{k:r[k] for k in ('evidence_id','source_sha256','source_locator')} for r in refs]
    if mode=='batch4' and target:
        canonical=canonical_target(svc.get_project_view().state,bid,'correction_proof',target)
        owners={s['batch_id'] for s in canonical['scopes']}
        selected=[{'owner_batch_id':owner,'evidence_id':e['evidence_id']} for owner in owners
            for e in svc.get_project_view().state['batches'][owner]['preparation']['evidence_records']]
        svc.verify_evidence_for_target(bid,{'purpose':'correction_proof','target':target,'evidence_refs':selected,
            'verification_decision':'verified_for_target','review':review(),'acknowledged':True},
            command_id=command(),expected_revision=svc.get_project_view().revision_id)
        refs=[r['canonical_ref'] for r in svc.get_evidence_reference_view(bid,purpose='correction_proof',
            target=target,expected_revision=svc.get_project_view().revision_id)['eligible_refs']]
    q=qc(svc,bid);original=_persisted_quality(svc,bid)
    kwargs={'command_id':command(),'expected_revision':active.get_project_view().revision_id}
    if entry=='run_pairing':active.run_pairing(bid,request,**kwargs)
    elif entry=='confirm_pairing_issue':
        active.confirm_pairing_issue(bid,{k:target[k] for k in ('generation_id','event_id')},
            {**review(),'evidence_refs':refs},**kwargs)
    else:active.confirm_analysis_issue(bid,target['event_id'],{**review(),'evidence_refs':refs},**kwargs)
    view=svc.get_project_view()
    assert view.writes_allowed,view.blockers
    assert view.state['batches'][bid]['quality']['artifacts'][q.object_id]['status']=='invalidated'
    assert _persisted_quality(svc,bid)['artifacts'][q.object_id]['value']==original['artifacts'][q.object_id]['value']
    if mode=='legacy':assert _persisted_quality(svc,bid)==original


def test_VC01_old_and_new_services_read_the_same_project_without_writes(ready):
    from application.calculation_service import CalculationService
    svc,bid,source=ready;root=svc.repository.root
    before=svc.get_project_view();paths=[root/'project.json',root/'current.json',
        root/'revisions'/before.revision_id/'manifest.json']
    original={str(p.relative_to(root)):file_sha256(p) for p in paths}
    old=CalculationService.open_project(root,actor='Batch4旧版只读核对者')
    oldview=old.get_project_view()
    assert oldview.writes_allowed and oldview.project_id==before.project_id and oldview.revision_id==before.revision_id
    assert oldview.state==before.state
    assert {str(p.relative_to(root)):file_sha256(p) for p in paths}==original
    assert file_sha256(source)==before.state['batches'][bid]['source']['sha256']


def test_VC02_qc_writes_only_quality_and_audit_objects(ready):
    svc,bid,source=ready;before=svc.get_project_view().state['batches'][bid]
    source_sha=file_sha256(source);prep_before=copy.deepcopy(before['preparation'])
    analysis_before=copy.deepcopy(before.get('analysis',{}))
    result=qc(svc,bid);diag=svc.run_diagnostics(bid,result.object_id,command_id=command(),expected_revision=result.revision_id)
    after=svc.get_project_view().state['batches'][bid]
    assert after['preparation']==prep_before and after.get('analysis',{})==analysis_before
    assert after['source']==before['source'] and file_sha256(source)==source_sha
    assert after['quality']['current']=={'quality':result.object_id,'diagnostics':diag.object_id}


def test_VC03_legacy_service_preserves_unmodified_quality_namespace(ready):
    from application.calculation_service import CalculationService
    svc,bid,_=ready;result=qc(svc,bid)
    stored=copy.deepcopy(svc.get_project_view().state['batches'][bid]['quality'])
    old=CalculationService.open_project(svc.repository.root,actor='舊版讀取者')
    oldview=old.get_project_view()
    assert oldview.writes_allowed and oldview.state['batches'][bid]['quality']==stored
    assert svc.get_project_view().state['batches'][bid]['quality']==stored


def test_VC05_quality_writes_are_owned_by_the_exact_extension_repository(ready):
    svc,bid,_=ready
    assert type(svc.repository).__name__=='QualityRepository'
    profile={'water_types':{},'references':{},'review_state':'user_confirmed',
             'reason':'独立Batch4测试中明确保留空水体分组'}
    saved=svc.save_quality_profile(bid,profile,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    result=svc.run_quality_checks(bid,{'branch':'raw'},command_id=command(),expected_revision=saved.revision_id)
    diag=svc.run_diagnostics(bid,result.object_id,command_id=command(),expected_revision=result.revision_id)
    q=svc.get_project_view().state['batches'][bid]['quality']
    assert q['current']=={'quality':result.object_id,'diagnostics':diag.object_id}
    assert svc.repository.inspect().writes_allowed


def test_VC06_presentation_change_does_not_invalidate_a_saved_report(ready,runtime,monkeypatch):
    import quality_dependencies
    svc,bid,_=ready;result=qc(svc,bid)
    root=quality_dependencies.RELEASE_ROOT;clone=runtime/'presentation_release';clone.mkdir()
    registry=json.loads((root/'QC_EXTENSION_REGISTRY.json').read_text(encoding='utf-8'))
    for row in registry['files']:
        src=root/row['path'];dst=clone/row['path'];dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    (clone/'QC_EXTENSION_REGISTRY.json').write_text(json.dumps(registry,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    page=clone/'interface/pages/7_QC与诊断.py';page.parent.mkdir(parents=True,exist_ok=True)
    page.write_text('# isolated layout-only change\n',encoding='utf-8')
    monkeypatch.setattr(quality_dependencies,'RELEASE_ROOT',clone)
    projected=svc.get_project_view().state['batches'][bid]['quality']['artifacts'][result.object_id]
    assert projected['status']=='completed'


def test_VC04_legacy_register_parse_and_mapping_writes_preserve_other_quality(ready,runtime):
    from application.calculation_service import CalculationService
    from application.bulk_preparation import structure_review
    svc,bid,source=ready;qc(svc,bid)
    original_quality=copy.deepcopy(svc.get_project_view().state['batches'][bid]['quality'])
    old=CalculationService.open_project(svc.repository.root,actor='旧入口隔离核对者')
    new_source=runtime/'legacy_input.xlsx';shutil.copy2(source,new_source)
    old.register_source(new_source,command_id=command(),expected_revision=old.get_project_view().revision_id)
    new_bid=next(b for b in old.get_project_view().state['batches'] if b!=bid)
    old.parse_source(new_bid,'water',command_id=command(),expected_revision=old.get_project_view().revision_id)
    state=old.get_project_view().state
    batch=state['batches'][new_bid]
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':3,'sample_column':1,'unit_row':None},
          'column_fields':{'1':None,**{str(c):m for c,m in enumerate([*IONS,'TDS','pH','EC','TEMP'],2)}},
          'conflict_selections':{},'extra_excluded_rows':[],'exclusions_acknowledged':True}
    preview=old.preview_preparation(new_bid,body);body=structure_review(preview)
    old.save_mapping_review(new_bid,body,command_id=command(),expected_revision=old.get_project_view().revision_id)
    from application import storage
    pointer=storage.read_json(svc.repository.root/'current.json')
    manifest=storage.read_json(svc.repository.root/'revisions'/pointer['revision_id']/'manifest.json')
    assert manifest['state']['batches'][bid]['quality']==original_quality
    assert old.get_project_view().writes_allowed
    assert svc.get_project_view().state['batches'][bid]['quality']['artifacts'][next(iter(original_quality['current'].values()))]['status']=='invalidated'


def test_VC07_registered_semantic_change_invalidates_but_preserves_history(ready,runtime,monkeypatch):
    import hashlib,json,quality_dependencies
    svc,bid,_=ready;result=qc(svc,bid)
    stored=copy.deepcopy(svc.get_project_view().state['batches'][bid]['quality']['artifacts'][result.object_id])
    source_root=quality_dependencies.RELEASE_ROOT;clone=runtime/'semantic_release'
    clone.mkdir()
    registry=json.loads((source_root/'QC_EXTENSION_REGISTRY.json').read_text(encoding='utf-8'))
    for row in registry['files']:
        src=source_root/row['path'];dst=clone/row['path'];dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    (clone/'QC_EXTENSION_REGISTRY.json').write_text(json.dumps(registry,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    monkeypatch.setattr(quality_dependencies,'RELEASE_ROOT',clone)
    policy=clone/'interface/quality_service.py'
    policy.write_text(policy.read_text(encoding='utf-8')+'\n# isolated semantic mutation\n',encoding='utf-8')
    for row in registry['files']:
        data=(clone/row['path']).read_bytes();row.update(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
    (clone/'QC_EXTENSION_REGISTRY.json').write_text(json.dumps(registry,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    projected=svc.get_project_view().state['batches'][bid]['quality']['artifacts'][result.object_id]
    from application import storage
    pointer=storage.read_json(svc.repository.root/'current.json')
    manifest=storage.read_json(svc.repository.root/'revisions'/pointer['revision_id']/'manifest.json')
    persisted=manifest['state']['batches'][bid]['quality']['artifacts'][result.object_id]
    assert projected['status']=='invalidated' and projected['invalidation_reason']
    assert persisted==stored


def test_VC08_malformed_or_cross_batch_namespace_is_rejected(ready):
    svc,bid,_=ready;view=svc.get_project_view();state=copy.deepcopy(view.state)
    quality=state['batches'][bid].setdefault('quality',{'schema':1,'profiles':{},'profile_id':None,
        'artifacts':{},'current':{},'commands':{},'evidence_verifications':{}})
    quality['foreign_owner']='other-project'
    with pytest.raises(ValidationError):
        svc.repository.validate_quality(state,view.project_id)


def test_VC09_old_ui_round_trip_keeps_new_report_and_revision(ready):
    from application.calculation_service import CalculationService
    svc,bid,_=ready;result=qc(svc,bid)
    revision=svc.get_project_view().revision_id
    saved=copy.deepcopy(svc.get_project_view().state['batches'][bid]['quality'])
    old=CalculationService.open_project(svc.repository.root,actor='回退界面只读核验者')
    old_view=old.get_project_view()
    reopened=QualityService.open_project(svc.repository.root,actor='重新进入Batch4核验者')
    new_view=reopened.get_project_view()
    assert old_view.writes_allowed and new_view.writes_allowed
    assert new_view.revision_id==revision and new_view.state['batches'][bid]['quality']==saved
    assert new_view.state['batches'][bid]['quality']['artifacts'][result.object_id]['status']=='completed'


def test_I03_external_limitations_persist_through_report_and_details(ready):
    svc,bid,_=ready;r=qc(svc,bid);a=artifact(svc,bid,r.object_id)
    context=svc.get_quality_preflight(bid,expected_revision=r.revision_id)['context']
    assert '修正依据未独立核实' in context['external_input_notice']
    report_context=__import__('application.preparation_codecs',fromlist=['unpack']).unpack(a['context'],'qc_input_context')
    assert report_context['external_input_authorizations']
    from quality_codecs import load_quality
    report=load_quality(a['value'])
    details=svc.get_quality_finding_details(bid,r.object_id,report.findings[0].finding_id,expected_revision=r.revision_id)
    assert details['context_limitations']['external_input_authorizations']


def test_X01_real_excel_read_copy_isolated_and_original_unchanged(runtime):
    configured=os.environ.get('HYDROCHEM_BATCH4_REAL_XLSX')
    if not configured:
        pytest.skip('设置 HYDROCHEM_BATCH4_REAL_XLSX 后执行真实Excel隔离测试')
    original=Path(configured).expanduser().resolve()
    if not original.is_file():
        pytest.skip('HYDROCHEM_BATCH4_REAL_XLSX 指向的文件当前不可用')
    before=file_sha256(original);copy_path=runtime/'real_source_copy.xlsx';shutil.copy2(original,copy_path)
    assert file_sha256(copy_path)==before
    svc=QualityService.create_project(runtime/'real_independent_project',actor='Batch4真实Excel隔离测试者',command_id=command())
    svc.register_source(copy_path,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    sheets=svc.list_source_sheets(bid)
    assert sheets and svc.get_project_view().state['batches'][bid]['source']['sha256']==before
    svc.parse_source(bid,sheets[0],command_id=command(),expected_revision=svc.get_project_view().revision_id)
    snapshot=svc.get_import_view(bid)['snapshot']
    fields={'1':None,'2':'TDS','3':'EC','4':'pH','5':'F','6':'Cl','7':'NO3',
            '8':'HCO3','9':'SO4','10':'Na','11':'K','12':'Mg','13':'Ca'}
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':snapshot['max_row'],
             'sample_column':1,'unit_row':None},'column_fields':fields,'conflict_selections':{},
          'extra_excluded_rows':[],'exclusions_acknowledged':True}
    from application.bulk_preparation import structure_review
    body=structure_review(svc.preview_preparation(bid,body))
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    columns=list(range(2,14))
    units={c:('mg/L' if c in (2,5,6,7,8,9,10,11,12,13) else 'µS/cm' if c==3 else '无量纲')
           for c in columns}
    svc.approve_external_inputs(bid,columns=columns,units=units,provider='Batch4隔离实表测试输入',
        note='仅用于独立实表读取和QC接口验证；不继承用户项目确认记录',acknowledged=True,
        command_id=command(),expected_revision=svc.get_project_view().revision_id)
    revision,_=svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    preflight=svc.get_quality_preflight(bid,expected_revision=revision)
    assert preflight['input_ready'],preflight['reasons']
    assert len(preflight['context']['sample_ids'])==25
    assert len(preflight['context']['ions'])==225
    assert len(preflight['context']['references'])==75
    result=svc.run_quality_checks(bid,{'branch':'raw'},command_id=command(),
        expected_revision=svc.get_project_view().revision_id)
    assert svc.get_project_view().writes_allowed
    assert svc.get_project_view().state['batches'][bid]['quality']['artifacts'][result.object_id]['status']=='completed'
    assert preflight['context']['external_input_authorizations']
    assert '修正依据未独立核实' in preflight['context']['external_input_notice']
    assert file_sha256(original)==before and file_sha256(copy_path)==before
