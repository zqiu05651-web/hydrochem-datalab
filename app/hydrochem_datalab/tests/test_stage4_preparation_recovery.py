"""Failure injection and actual child-process interruption; runtime-only projects."""
import os
from pathlib import Path
import subprocess
import sys
import pytest
from application import storage
from application.errors import PublicationError
from application.preparation_service import PreparationService
from audit_trail.adapter import AuditAdapter
from tests.test_stage4_foundations import runtime,command
from tests.test_stage4_preparation_integration import make_service,body_for,save,build,clean

def ready(runtime):
    svc,batch,raw=make_service(runtime)
    save(svc,batch,body_for(svc,batch,units=True));build(svc,batch)
    return svc,batch,raw

def test_start_audit_failure_never_executes_cleaning_or_publishes(runtime,monkeypatch):
    svc,batch,_=ready(runtime)
    before=(svc.repository.root/'current.json').read_bytes()
    import application.preparation_service as module
    monkeypatch.setattr(module,'apply_cleaning_policy',lambda *a,**k:pytest.fail('business ran without start audit'))
    original=AuditAdapter.record
    def fail(self,event_type,**kw):
        if event_type=='data_cleaning_started': raise OSError('injected start failure')
        return original(self,event_type,**kw)
    monkeypatch.setattr(AuditAdapter,'record',fail)
    with pytest.raises(PublicationError) as error:clean(svc,batch)
    assert error.value.phase=='audit_start'
    assert (svc.repository.root/'current.json').read_bytes()==before
    assert not PreparationService.open_project(svc.repository.root,actor='核查者').get_project_view().writes_allowed

@pytest.mark.parametrize('phase',['candidate','bdl','terminal'])
def test_candidate_or_necessary_audit_failure_does_not_publish(runtime,monkeypatch,phase):
    svc,batch,_=ready(runtime)
    before=(svc.repository.root/'current.json').read_bytes()
    if phase=='candidate':
        import application.preparation_service as module
        monkeypatch.setattr(module,'apply_cleaning_policy',lambda *a,**k:(_ for _ in ()).throw(ValueError('business failed')))
    elif phase=='bdl':
        monkeypatch.setattr(AuditAdapter,'record_bdl',lambda *a,**k:(_ for _ in ()).throw(OSError('BDL failed')))
    else:
        original=AuditAdapter.record
        def fail(self,event_type,**kw):
            if event_type=='data_cleaning_completed':raise OSError('completion failed')
            return original(self,event_type,**kw)
        monkeypatch.setattr(AuditAdapter,'record',fail)
    with pytest.raises(PublicationError):clean(svc,batch)
    assert (svc.repository.root/'current.json').read_bytes()==before
    assert not svc.get_project_view().writes_allowed

def test_business_and_failure_audit_both_errors_remain_available(runtime,monkeypatch):
    svc,batch,_=ready(runtime)
    import application.preparation_service as module
    business=ValueError('actual business failure');audit=OSError('failure audit unavailable')
    monkeypatch.setattr(module,'apply_cleaning_policy',lambda *a,**k:(_ for _ in ()).throw(business))
    original=AuditAdapter.record
    def fail(self,event_type,**kw):
        if event_type=='operation_failed':raise audit
        return original(self,event_type,**kw)
    monkeypatch.setattr(AuditAdapter,'record',fail)
    with pytest.raises(PublicationError) as error:clean(svc,batch)
    assert error.value.business_error is business and error.value.original_error is audit

@pytest.mark.parametrize('permanent',[False,True])
def test_windows_pointer_occupation_finite_retries(runtime,monkeypatch,permanent):
    svc,batch,_=ready(runtime)
    before=(svc.repository.root/'current.json').read_bytes()
    original=storage.os.replace;calls=[]
    def occupied(source,target):
        if Path(target).name=='current.json':
            calls.append(target)
            if permanent or len(calls)<3:raise PermissionError('simulated Windows sharing violation')
        return original(source,target)
    monkeypatch.setattr(storage.os,'replace',occupied)
    if permanent:
        with pytest.raises(PublicationError):clean(svc,batch)
        assert len(calls)==4 and (svc.repository.root/'current.json').read_bytes()==before
        assert not svc.get_project_view().writes_allowed
    else:
        clean(svc,batch)
        assert len(calls)==3 and svc.get_project_view().writes_allowed

@pytest.mark.parametrize('boundary',['intent','candidate','audit','pointer'])
def test_real_process_termination_and_reopen_no_automatic_repair(runtime,boundary):
    svc,batch,_=ready(runtime)
    before=(svc.repository.root/'current.json').read_bytes()
    script=r'''
import os,sys
from pathlib import Path
from application import storage
from application.preparation_service import PreparationService
from audit_trail.adapter import AuditAdapter
root,batch,boundary=sys.argv[1:]
atomic=storage.atomic_json
new=storage.write_new_json
record=AuditAdapter.record
def write(path,value):
    atomic(path,value)
    if (boundary=='intent' and Path(path).parent.name=='intents') or (boundary=='pointer' and Path(path).name=='current.json'):
        os._exit(87)
def candidate(path,value):
    new(path,value)
    if boundary=='candidate' and Path(path).name=='manifest.json':os._exit(87)
def audit(self,event_type,**kw):
    result=record(self,event_type,**kw)
    if boundary=='audit' and event_type=='data_cleaning_completed':os._exit(87)
    return result
storage.atomic_json=write
storage.write_new_json=candidate
AuditAdapter.record=audit
svc=PreparationService.open_project(root,actor='中断测试者')
from uuid import uuid4
svc.run_cleaning(batch,{'method':1},command_id=str(uuid4()),expected_revision=svc.get_project_view().revision_id)
'''
    run=subprocess.run([sys.executable,'-c',script,str(svc.repository.root),batch,boundary],
        cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=60)
    assert run.returncode==87,run.stderr
    after_files={p.relative_to(svc.repository.root).as_posix():p.read_bytes() for p in svc.repository.root.rglob('*')
                 if p.is_file() and p.suffix not in ('.sqlite','-shm','-wal')}
    reopened=PreparationService.open_project(svc.repository.root,actor='重开核查者').get_project_view()
    assert reopened.writes_allowed is (boundary=='pointer')
    assert ((svc.repository.root/'current.json').read_bytes()==before) is (boundary!='pointer')
    assert {p.relative_to(svc.repository.root).as_posix():p.read_bytes() for p in svc.repository.root.rglob('*')
            if p.is_file() and p.suffix not in ('.sqlite','-shm','-wal')}==after_files
