import errno
import os
import subprocess
import sys
from pathlib import Path
import pytest
from application import storage
from application.errors import PublicationError
from application.calculation_service import CalculationService
from audit_trail.adapter import AuditAdapter
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import make_project,calculate


def test_audit_failure_preserves_pointer_and_blocks_all_writes(runtime,monkeypatch):
    svc,bid,_,_=make_project(runtime)
    pointer=(svc.repository.root/'current.json').read_bytes()
    real=AuditAdapter.record
    def fail(self,event_type,**kwargs):
        if event_type=='cbe_computation_completed':
            raise OSError('模拟审计写失败')
        return real(self,event_type,**kwargs)
    monkeypatch.setattr(AuditAdapter,'record',fail)
    with pytest.raises(PublicationError): calculate(svc,bid)
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    assert not CalculationService.open_project(svc.repository.root,actor='重开者').get_project_view().writes_allowed
    assert list((svc.repository.root/'intents').glob('*.json'))


@pytest.mark.parametrize('exhausted',[False,True])
def test_windows_sharing_retry_and_exhaustion_no_half_pointer(runtime,monkeypatch,exhausted):
    svc,bid,_,_=make_project(runtime); pointer=(svc.repository.root/'current.json').read_bytes()
    real=storage.os.replace; calls=[]
    def sharing(source,target):
        if Path(target)==svc.repository.root/'current.json':
            calls.append(str(target))
            if exhausted or len(calls)<3:
                raise PermissionError(errno.EACCES,'模拟Windows占用')
        return real(source,target)
    monkeypatch.setattr(storage.os,'replace',sharing)
    if exhausted:
        with pytest.raises(PublicationError): calculate(svc,bid)
        assert len(calls)==4 and (svc.repository.root/'current.json').read_bytes()==pointer
        assert not svc.get_project_view().writes_allowed
    else:
        assert calculate(svc,bid).outcome=='published' and len(calls)==3
        assert svc.get_project_view().writes_allowed


def test_orphan_intent_reopen_blocks_without_repair(runtime):
    svc,bid,_,_=make_project(runtime)
    orphan=svc.repository.root/'intents'/'00000000-0000-0000-0000-000000000000.json'
    orphan.write_text('{}',encoding='utf-8'); pointer=(svc.repository.root/'current.json').read_bytes()
    view=CalculationService.open_project(svc.repository.root,actor='重开者').get_project_view()
    assert not view.writes_allowed and orphan.read_text()=='{}'
    assert (svc.repository.root/'current.json').read_bytes()==pointer


def test_real_child_process_abrupt_exit_preserves_pointer_and_blocks_reopen(runtime):
    svc,bid,_,_=make_project(runtime)
    pointer=(svc.repository.root/'current.json').read_bytes()
    program='''
import os,sys
from pathlib import Path
from uuid import uuid4
from application.calculation_service import CalculationService
from application import storage
svc=CalculationService.open_project(sys.argv[1],actor='独立中断测试')
real=storage.replace_file
def interrupt(source,target,**kwargs):
    if Path(target)==svc.repository.root/'current.json':
        os._exit(73)
    return real(source,target,**kwargs)
storage.replace_file=interrupt
svc.run_cbe_verified(sys.argv[2],{'branch':'raw'},command_id=str(uuid4()),expected_revision=svc.get_project_view().revision_id)
'''
    child=subprocess.run([sys.executable,'-c',program,str(svc.repository.root),bid],capture_output=True,timeout=90)
    assert child.returncode==73,child.stderr.decode('utf-8','replace')
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    view=CalculationService.open_project(svc.repository.root,actor='中断后核对').get_project_view()
    assert not view.writes_allowed and any('未发布' in x for x in view.blockers)
