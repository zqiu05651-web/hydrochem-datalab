import copy
import pytest
from application.calculation_service import CalculationService
from application.preparation_service import PreparationService
from application.preparation_codecs import load_report
from application.errors import ValidationError, StaleRevisionError
from audit_trail.store import AuditStore, verify_full_export
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import make_project, calculate, current, command, review


def test_repeat_commands_reopen_audit_queries_and_export(runtime):
    svc,bid,_,_ = make_project(runtime)
    cid=command(); r=calculate(svc,bid,cid=cid); before=svc.query_audit()
    assert calculate(svc,bid,cid=cid).reused
    assert calculate(svc,bid).reused
    assert svc.query_audit()==before
    reopened=CalculationService.open_project(svc.repository.root,actor='核查人')
    assert reopened.get_project_view().writes_allowed
    assert current(reopened,bid)['value']==current(svc,bid)['value']
    store=AuditStore(svc.repository.database_path)
    assert store.verify_audit_chain().valid
    export=runtime/'完整 计算审计.jsonl'; store.export_full_audit(export)
    assert verify_full_export(export).valid
    e=[e for e in store.query_events(sample_id='A') if e.event_type=='cbe_computation_completed']
    assert len(e)==1 and e[0].object_id==r.object_id and set(e[0].sample_ids)=={'A','B'}


@pytest.mark.parametrize('change',['unit','mapping_review','cleaning','parse','traces','duplicate_entry'])
def test_each_upstream_path_uses_new_repository_and_invalidates_or_rejects(runtime,change):
    svc,bid,_,body=make_project(runtime); result=calculate(svc,bid)
    revision=svc.get_project_view().revision_id
    if change=='unit':
        svc.confirm_unit(bid,{'column':2,'unit':'mmol/L'},review(),command_id=command(),expected_revision=revision)
    elif change=='mapping_review':
        altered=copy.deepcopy(body); altered['reviews'][0]['reason']='重新核对上游范围'
        svc.save_mapping_review(bid,altered,command_id=command(),expected_revision=revision)
    elif change=='cleaning':
        svc.run_cleaning(bid,{'method':2},command_id=command(),expected_revision=revision)
    elif change=='parse':
        # Same semantic parse is a no-op; no invalidation or extra audit.
        before=svc.query_audit()
        assert svc.parse_source(bid,'地下水',command_id=command(),expected_revision=revision).reused
        assert svc.query_audit()==before and current(svc,bid)['status']=='completed'
        return
    elif change=='traces':
        # Same valid trace command is also an idempotent no-op.
        before=svc.query_audit()
        assert svc.build_trace_artifact(bid,command_id=command(),expected_revision=revision).reused
        assert svc.query_audit()==before
        return
    else:
        before=svc.query_audit()
        with pytest.raises(ValidationError):
            svc.confirm_duplicates(bid,[{'event_id':'missing','selected_trace_id':None,'review':review()}],command_id=command(),expected_revision=revision)
        assert svc.query_audit()==before
        return
    assert current(svc,bid)['status']=='invalidated'
    with pytest.raises(ValidationError,match='失效'):
        svc.get_cbe_explanation(bid,result.object_id,'A',revision_id=svc.get_project_view().revision_id)


def test_old_service_bypass_detected_on_new_read_without_auto_writing(runtime):
    svc,bid,_,_=make_project(runtime);calculate(svc,bid)
    old=PreparationService.open_project(svc.repository.root,actor='外部旧入口')
    old.confirm_unit(bid,{'column':2,'unit':'meq/L'},review(),command_id=command(),expected_revision=old.get_project_view().revision_id)
    pointer=(svc.repository.root/'current.json').read_bytes(); before=svc.query_audit()
    assert current(svc,bid)['status']=='invalidated'
    assert (svc.repository.root/'current.json').read_bytes()==pointer and svc.query_audit()==before


def test_wrong_revision_rejected_and_threshold_change_recomputes(runtime):
    svc,bid,_,_=make_project(runtime); old=svc.get_project_view().revision_id
    first=calculate(svc,bid)
    with pytest.raises(StaleRevisionError):
        svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=old)
    second=calculate(svc,bid,{'branch':'raw','thresholds':{'pass_limit_pct':1,'warn_limit_pct':2}})
    assert second.object_id!=first.object_id
    assert current(svc,bid)['request']['thresholds']['pass_limit_pct']==1


def test_unknown_issue_cannot_be_universally_confirmed(runtime):
    svc,bid,_,_=make_project(runtime,rows=[['A','ND',5,60,20,300,90,80,10,1]])
    prep=svc.get_preparation_view(bid)['preparation']
    report=load_report(prep['artifacts']['cleaning']['report'])
    target=next(i for i in report.items if i.error_type=='UNPARSEABLE_BDL')
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='对应上游'):
        svc.confirm_analysis_issue(bid,target.event_id,review(),command_id=command(),expected_revision=svc.get_project_view().revision_id)
    assert svc.query_audit()==before


def test_changed_sheet_parse_invalidates_mapping_and_calculation(runtime):
    from tests.test_stage4_calculation_pairing import paired_project
    svc, bids = paired_project(runtime); bid = bids[0]
    result = calculate(svc, bid)
    svc.parse_source(bid, '修正后地下水', command_id=command(), expected_revision=svc.get_project_view().revision_id)
    view = svc.get_project_view()
    assert view.writes_allowed and not view.state['batches'][bid]['preparation']['mapping_valid']
    assert current(svc, bid)['status'] == 'invalidated'
    assert not svc.preview_calculation_inputs(bid, expected_revision=view.revision_id)['ready']
    with pytest.raises(ValidationError):
        svc.get_cbe_explanation(bid, result.object_id, 'A', revision_id=view.revision_id)


def test_changed_external_evidence_blocks_reopen_without_modifying_saved_state(runtime):
    svc, bid, _, body = make_project(runtime)
    note = runtime/'独立 来源说明.txt'; note.write_text('独立合成项目的来源说明', encoding='utf-8')
    e = {'evidence_id': command(), 'evidence_kind': 'laboratory_statement',
         **svc.get_evidence_source_info(bid, str(note)),
         'applies_to': {'source_sha256': svc.get_import_view(bid)['snapshot']['file_sha256'],
                       'sheet': '地下水', 'columns': list(range(2, 11)), 'rows': [2, 3]},
         'original_excerpt': note.read_text(encoding='utf-8'), 'source_locator': {'description': '合成说明第一行'}}
    body['evidence_records'] = [e]
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    svc.build_trace_artifact(bid, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    svc.run_cleaning(bid, {'method': 1}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    calculate(svc, bid)
    pointer = (svc.repository.root/'current.json').read_bytes()
    note.write_text('来源已在外部变化', encoding='utf-8')
    view = CalculationService.open_project(svc.repository.root, actor='独立复查').get_project_view()
    assert not view.writes_allowed and view.state is None
    assert any('来源依据' in b for b in view.blockers)
    assert (svc.repository.root/'current.json').read_bytes() == pointer
