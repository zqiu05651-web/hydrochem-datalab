"""Real subprocess interruption and strict recovery checks on isolated projects."""
import subprocess
import sys
import copy
import pytest
from test_quality_service import ready, runtime, template, qc
from application.errors import ValidationError
from repository_quality import QualityRepository
from quality_service import QualityService


def test_QG03_unknown_quality_kind_fails_explicitly(ready):
    svc,bid,_=ready;state=copy.deepcopy(svc.get_project_view().state)
    state['batches'][bid]['quality']={'schema':1,'profiles':{},'profile_id':None,
        'artifacts':{'x':{'kind':'mystery'}},'current':{},'commands':{},'evidence_verifications':{}}
    with pytest.raises(ValidationError):QualityRepository.validate_quality(state,svc.get_project_view().project_id)


def test_QG05_current_read_inspect_and_restore_are_guarded(ready):
    svc,bid,_=ready;r=qc(svc,bid)
    assert svc.repository.inspect().writes_allowed
    assert svc.get_quality_view(bid,expected_revision=svc.get_project_view().revision_id)['quality']['artifacts'][r.object_id]
    from application.audit_facade import checked_store
    events={e.event_id:e for e in checked_store(svc.repository.database_path).query_events()}
    svc.repository.validate_quality(svc.get_project_view().state,svc.get_project_view().project_id,events=events)


def test_QG04_invalid_historical_namespace_blocks_validation(ready):
    svc,bid,_=ready;r=qc(svc,bid);view=svc.get_project_view();state=copy.deepcopy(view.state)
    state['batches'][bid]['quality']['artifacts'][r.object_id]['kind']='corrupt'
    with pytest.raises(ValidationError):svc.repository.validate_quality(state,view.project_id)


def test_QG07_VC10_real_process_exit_before_pointer_leaves_project_blocked(ready):
    svc,bid,_=ready;root=svc.repository.root
    script = r'''
import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1]);sys.path.insert(0,sys.argv[2])
from quality_service import QualityService
import application.storage as storage
service=QualityService.open_project(sys.argv[3],actor='子进程中断测试者')
batch=next(iter(service.get_project_view().state['batches']))
orig=storage.atomic_json
def crash(path,value,*a,**k):
    if Path(path).name=='current.json': os._exit(91)
    return orig(path,value,*a,**k)
storage.atomic_json=crash
service.run_quality_checks(batch,{'branch':'raw'},command_id='55555555-5555-4555-8555-555555555555',expected_revision=service.get_project_view().revision_id)
'''
    interface=str(__import__('pathlib').Path(__file__).resolve().parents[1])
    backend=str(__import__('pathlib').Path(interface).parent/'hydrochem_datalab')
    result=subprocess.run([sys.executable,'-B','-c',script,backend,interface,str(root)],capture_output=True,text=True,timeout=90)
    assert result.returncode==91
    reopened=QualityService.open_project(root,actor='主进程只读核对者')
    view=reopened.get_project_view()
    assert not view.writes_allowed and any(('未完成' in reason or '候选' in reason) for reason in view.blockers)


def test_E12_verification_audit_terminal_failure_keeps_old_pointer_and_blocks(ready,monkeypatch):
    from audit_trail.adapter import AuditAdapter
    from application.errors import PublicationError
    from test_quality_service import add_evidence,verify,command
    svc,bid,_=ready;evidence=add_evidence(svc,bid)
    pointer=(svc.repository.root/'current.json').read_bytes()
    real=AuditAdapter.record
    def fail_terminal(self,event_type,**kwargs):
        if event_type=='manual_confirmation_recorded':
            raise OSError('隔离测试：正式核实终结审计写入失败')
        return real(self,event_type,**kwargs)
    monkeypatch.setattr(AuditAdapter,'record',fail_terminal)
    with pytest.raises(PublicationError):
        verify(svc,bid,evidence,cmd=command())
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    view=svc.get_project_view()
    assert not view.writes_allowed
    assert view.state['batches'][bid].get('quality',{}).get('evidence_verifications',{})=={}


@pytest.mark.parametrize('phase',['audit_start','candidate','terminal','pointer'])
def test_R01_QG07_qc_failure_at_each_publish_phase_is_preserved(ready,monkeypatch,phase):
    from application import storage
    from application.errors import PublicationError
    from audit_trail.adapter import AuditAdapter
    svc,bid,_=ready;pointer=(svc.repository.root/'current.json').read_bytes()
    audit=AuditAdapter.record;write=storage.write_new_json;atomic=storage.atomic_json
    def record(self,event_type,**kwargs):
        if (phase=='audit_start' and event_type=='quality_control_started') or (phase=='terminal' and event_type=='quality_control_completed'):
            raise OSError('isolated audit fault '+phase)
        return audit(self,event_type,**kwargs)
    def candidate(path,value,*args,**kwargs):
        if phase=='candidate' and __import__('pathlib').Path(path).name=='manifest.json':
            raise OSError('isolated candidate fault')
        return write(path,value,*args,**kwargs)
    def publish_pointer(path,value,*args,**kwargs):
        if phase=='pointer' and __import__('pathlib').Path(path).name=='current.json':
            raise OSError('isolated pointer fault')
        return atomic(path,value,*args,**kwargs)
    monkeypatch.setattr(AuditAdapter,'record',record)
    monkeypatch.setattr(storage,'write_new_json',candidate)
    monkeypatch.setattr(storage,'atomic_json',publish_pointer)
    with pytest.raises(PublicationError):qc(svc,bid)
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    assert (svc.repository.root/'.write_blocked.json').is_file()
    assert not QualityService.open_project(svc.repository.root,actor='独立故障重开者').get_project_view().writes_allowed
    assert list((svc.repository.root/'intents').glob('*.json'))


@pytest.mark.parametrize('damage',['schema','kind','digest','current','project','batch','missing_context'])
def test_QG03_illegal_quality_candidate_is_never_published(ready,damage):
    from test_quality_service import command
    from application import storage
    from application.errors import PublicationError
    svc,bid,_=ready;q=qc(svc,bid);before=svc.get_project_view();pointer=(svc.repository.root/'current.json').read_bytes()
    def builder(state,directory,actual_bid):
        quality=state['batches'][bid]['quality'];artifact=quality['artifacts'][q.object_id]
        if damage=='schema':quality['schema']=99
        elif damage=='kind':artifact['kind']='unknown'
        elif damage=='digest':artifact['value']['sha256']='0'*64
        elif damage=='current':quality['current']['quality']='missing-object'
        elif damage=='project':artifact['project_id']='foreign-project'
        elif damage=='batch':artifact['batch_id']='foreign-batch'
        else:artifact.pop('context')
        return state
    with svc.repository.lock(),pytest.raises(PublicationError):
        svc.repository.publish(project=storage.read_json(svc.repository.root/'project.json'),
            command_id=command(),fingerprint='a'*64,batch_id=bid,object_id=command(),
            started_type='manual_confirmation_started',terminal_type='manual_confirmation_recorded',
            expected_revision=before.revision_id,build_state=builder)
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    assert not svc.get_project_view().writes_allowed


def test_QG05_QG06_validation_visits_builder_final_and_all_historical_states(ready,monkeypatch):
    from test_quality_service import command
    from application import storage
    svc,bid,_=ready
    visited=[];original=QualityRepository.validate_quality
    def tracked(state,project_id,**kwargs):
        visited.append((bool(kwargs.get('events')),bool(kwargs.get('previous')),copy.deepcopy(state)))
        return original(state,project_id,**kwargs)
    monkeypatch.setattr(QualityRepository,'validate_quality',staticmethod(tracked))
    q=qc(svc,bid)
    assert sum(previous for events,previous,state in visited)>=2
    assert any(q.object_id in state['batches'].get(bid,{}).get('quality',{}).get('artifacts',{}) for _,_,state in visited)
    visited.clear()
    svc.run_diagnostics(bid,q.object_id,command_id=command(),expected_revision=q.revision_id)
    visited.clear();view=svc.repository.inspect()
    manifests=list((svc.repository.root/'revisions').glob('*/manifest.json'))
    assert view.writes_allowed
    assert len([1 for events,_,_ in visited if events])==len(manifests)
    assert any('quality' not in state['batches'][bid] for events,_,state in visited if events)


def test_R02_two_real_services_stale_submission_cannot_replace_new_qc(ready):
    from test_quality_service import command
    from application.errors import StaleRevisionError
    svc,bid,_=ready;other=QualityService.open_project(svc.repository.root,actor='第二个并发会话')
    old=other.get_project_view().revision_id;q=qc(svc,bid)
    pointer=(svc.repository.root/'current.json').read_bytes();events=svc.query_audit()
    with pytest.raises(StaleRevisionError):
        other.save_quality_profile(bid,{'water_types':{},'references':{},'review_state':'user_confirmed',
            'reason':'隔离测试另一个窗口的过期提交'},command_id=command(),expected_revision=old)
    assert (svc.repository.root/'current.json').read_bytes()==pointer and svc.query_audit()==events
