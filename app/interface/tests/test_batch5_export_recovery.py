"""Failure evidence and real process interruption. No repair or discarded failures."""
import copy
import os
from pathlib import Path
import subprocess
import sys
import pytest
from test_batch5_export_contracts import b5_template,b5_ready,b5_exported_template,b5_exported,submit,request,saved
from batch5.export_service import ExportService
from batch5.export_models import digest,failure_details
from application import storage
from application.errors import PublicationError,ValidationError,StaleRevisionError
from application.audit_facade import checked_store
from audit_trail.adapter import AuditAdapter


@pytest.mark.parametrize('phase',['start','bytes','fsync','manifest','candidate_audit','terminal','pointer','crc'])
def test_P03_failure_each_boundary_preserves_pointer_and_evidence(b5_ready,monkeypatch,phase):
    svc,bid,root=b5_ready;pointer=(svc.repository.root/'current.json').read_bytes()
    record=AuditAdapter.record;write=storage.write_new_json;atomic=storage.atomic_json
    def audit(self,event_type,**kwargs):
        if (phase=='start' and event_type=='report_export_started') or (phase=='terminal' and event_type=='report_exported'):
            raise OSError('isolated audit fault '+phase)
        return record(self,event_type,**kwargs)
    def candidate(path,value,*a,**kw):
        if phase=='manifest' and Path(path).name=='manifest.json':raise OSError('isolated manifest fault')
        return write(path,value,*a,**kw)
    def publish(path,value,*a,**kw):
        if phase=='pointer' and Path(path).name=='current.json':raise OSError('isolated pointer fault')
        return atomic(path,value,*a,**kw)
    monkeypatch.setattr(AuditAdapter,'record',audit);monkeypatch.setattr(storage,'write_new_json',candidate);monkeypatch.setattr(storage,'atomic_json',publish)
    if phase=='bytes':
        original=Path.open
        def broken(self,*a,**kw):
            if self.name=='README.txt':raise OSError('isolated byte write fault')
            return original(self,*a,**kw)
        monkeypatch.setattr(Path,'open',broken)
    if phase=='fsync':
        def fail(fd):raise OSError('isolated fsync fault')
        import batch5.export_package as package
        monkeypatch.setattr(package,'fsync',fail)
    if phase=='candidate_audit':
        real=svc.repository.validate_namespace;calls=[]
        def guard(*a,**kw):
            if a[0].get('exports'):calls.append(1)
            if len(calls)>1:raise ValidationError('isolated final candidate validation fault')
            return real(*a,**kw)
        monkeypatch.setattr(svc.repository,'validate_namespace',guard)
    if phase=='crc':
        import zipfile
        monkeypatch.setattr(zipfile.ZipFile,'testzip',lambda self:'bad-member')
    with pytest.raises(PublicationError):submit(svc,request(bid))
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    assert (svc.repository.root/'.write_blocked.json').exists()
    assert not ExportService(svc.repository.root,actor='故障重开者').get_project_view().writes_allowed


@pytest.mark.parametrize('phase',['candidate','terminal','pointer'])
def test_P04_real_subprocess_exit_has_no_automatic_recovery(b5_ready,phase):
    svc,bid,root=b5_ready;pointer=(svc.repository.root/'current.json').read_bytes()
    script='''
import os,sys
from pathlib import Path
from application import storage
from audit_trail.adapter import AuditAdapter
from batch5.export_service import ExportService
from uuid import uuid4
s=ExportService(sys.argv[1],actor='中断测试者');phase=sys.argv[2]
orig=storage.write_new_json;atomic=storage.atomic_json;record=AuditAdapter.record
def write(p,v,*a,**k):
    if phase=='candidate' and Path(p).name=='export_manifest.json':os._exit(91)
    return orig(p,v,*a,**k)
def publish(p,v,*a,**k):
    if phase=='pointer' and Path(p).name=='current.json':os._exit(91)
    return atomic(p,v,*a,**k)
def audit(self,t,**k):
    if phase=='terminal' and t=='report_exported':os._exit(91)
    return record(self,t,**k)
storage.write_new_json=write;storage.atomic_json=publish;AuditAdapter.record=audit
s.submit({'mode':'minimal_results'},command_id=str(uuid4()),expected_revision=s.get_project_view().revision_id)
'''
    r=subprocess.run([sys.executable,'-X','utf8','-B','-c',script,str(svc.repository.root),phase],capture_output=True,text=True,timeout=90)
    assert r.returncode==91,r.stderr
    assert (svc.repository.root/'current.json').read_bytes()==pointer
    view=ExportService(svc.repository.root,actor='中断核对者').get_project_view()
    assert not view.writes_allowed and view.blockers


def test_P04_two_services_stale_writer_rejected(b5_ready):
    svc,bid,_=b5_ready;other=ExportService(svc.repository.root,actor='第二标签')
    before=svc.get_project_view().revision_id;r=submit(svc,request(bid));audit=checked_store(svc.repository.database_path).get_audit_summary()
    with pytest.raises(StaleRevisionError):submit(other,request(bid),rev=before)
    assert svc.get_project_view().revision_id==r.revision_id
    assert checked_store(svc.repository.database_path).get_audit_summary()==audit


@pytest.mark.parametrize('which',['package','manifest','ordinary'])
def test_P01_corrupt_file_blocks_inspect_read_and_reopen(b5_exported,which):
    svc,bid,_,r=b5_exported;obj=saved(svc,r)
    row=obj['package'] if which=='package' else obj['manifest'] if which=='manifest' else obj['files'][0]
    p=svc.repository.root/row['path'];p.write_bytes(p.read_bytes()+b'broken')
    assert not svc.get_project_view().writes_allowed
    with pytest.raises(ValidationError):svc.read_download(r.object_id,expected_revision=r.revision_id)
    assert not ExportService(svc.repository.root,actor='重开者').get_project_view().writes_allowed


def test_P03_business_and_failure_audit_errors_both_recorded(b5_ready,monkeypatch):
    svc,bid,_=b5_ready
    import batch5.export_service as module
    def build(*a,**kw):raise OSError('distinct-business-failure')
    original=AuditAdapter.record
    def audit(self,event_type,**kw):
        if event_type=='operation_failed':raise RuntimeError('distinct-audit-failure')
        return original(self,event_type,**kw)
    monkeypatch.setattr(module,'build_package',build);monkeypatch.setattr(AuditAdapter,'record',audit)
    with pytest.raises(PublicationError)as caught:submit(svc,request(bid))
    evidence=(svc.repository.root/'.write_blocked.json').read_text(encoding='utf-8')
    details=failure_details(caught.value)
    storage.write_new_json(svc.repository.root.parent/'failure_details.json',details)
    assert 'RuntimeError' in evidence and details['primary_error']['type']=='RuntimeError'
    assert details['business_error']=={'type':'OSError','message':'distinct-business-failure'}
