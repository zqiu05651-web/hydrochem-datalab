"""Real publisher integration and immutable export contracts on disposable projects."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4
import pytest

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE.parent/'hydrochem_datalab'))
sys.path.insert(0,str(HERE))
from test_quality_service import prepared,command
from quality_service import QualityService
from batch5.export_service import ExportService
from batch5.export_repository import ExportRepository
from batch5.export_models import digest,replay_message,ExportRecord
from batch5.verify_bundle import verify_bundle
from application import storage
from application.errors import ValidationError,StaleRevisionError
from application.audit_facade import checked_store


def runtime_root():
    configured=os.environ.get('HYDROCHEM_BATCH5_TEST_ROOT')
    root=Path(configured).expanduser().resolve() if configured else Path(tempfile.gettempdir()).resolve()/'hcb5'
    for unsafe in (Path.home()/'Documents',Path.home()/'Desktop'):
        assert root!=unsafe.resolve() and unsafe.resolve() not in root.parents,'Use disposable test root outside Documents/Desktop'
    root.mkdir(parents=True,exist_ok=True)
    return root


@pytest.fixture(scope='session')
def b5_template():
    root=runtime_root()/('tpl_'+uuid4().hex[:8]);root.mkdir()
    svc,bid,raw=prepared(root,cbe=True)
    return svc.repository.root,bid,raw


@pytest.fixture
def b5_ready(b5_template):
    source,bid,raw=b5_template
    root=runtime_root()/uuid4().hex[:8];root.mkdir()
    shutil.copytree(source,root/'project')
    svc=ExportService(root/'project',actor='Batch5独立测试者')
    assert svc.get_project_view().writes_allowed
    return svc,bid,root


@pytest.fixture(scope='session')
def b5_exported_template(b5_template):
    source,bid,raw=b5_template
    root=runtime_root()/('exp_'+uuid4().hex[:8]);root.mkdir()
    shutil.copytree(source,root/'p')
    svc=ExportService(root/'p',actor='Batch5独立测试者');r=submit(svc,request(bid))
    return svc.repository.root,bid,r


@pytest.fixture
def b5_exported(b5_exported_template):
    source,bid,r=b5_exported_template
    root=runtime_root()/uuid4().hex[:8];root.mkdir();shutil.copytree(source,root/'p')
    return ExportService(root/'p',actor='Batch5独立测试者'),bid,root,r


def request(bid=None,mode='minimal_results',**kw):return {'mode':mode,'batch_id':bid,**kw}
def submit(svc,req=None,**kw):
    return svc.submit(req or request(),command_id=kw.get('cmd',command()),expected_revision=kw.get('rev',svc.get_project_view().revision_id))
def saved(svc,result):return svc.get_project_view().state['exports']['objects'][result.object_id]
def profile(q,bid):
    return q.save_quality_profile(bid,{'water_types':{},'references':{},'review_state':'user_confirmed','reason':'独立配置测试'},
        command_id=command(),expected_revision=q.get_project_view().revision_id)


def test_N01_nonempty_old_new_reopen_receipt_and_historical_replay(b5_ready):
    svc,bid,root=b5_ready;cmd=command();req=request(bid)
    result=submit(svc,req,cmd=cmd);old=copy.deepcopy(saved(svc,result))
    storage.write_new_json(root/'N01_BEFORE.json',svc.get_project_view().state)
    assert len(old)==22 and old['files'] and old['object_refs']
    receipt=svc.get_publication_receipt(result.object_id,expected_revision=result.revision_id)
    assert receipt['producer_revision_id']==result.revision_id
    q=QualityService.open_project(svc.repository.root,actor='旧版普通写入者')
    p=profile(q,bid)
    assert q.get_project_view().state['exports']['objects'][result.object_id]==old
    cleaning=q.run_cleaning(bid,{'method':1},command_id=command(),expected_revision=p.revision_id)
    assert q.get_project_view().state['exports']['objects'][result.object_id]==old
    storage.write_new_json(root/'N01_AFTER.json',q.get_project_view().state)
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(HERE)+os.pathsep+str(HERE.parent/'hydrochem_datalab')}
    code="from batch5.export_service import ExportService;from application import storage;import sys;v=ExportService(sys.argv[1],actor='重开者').get_project_view();assert v.writes_allowed,v.blockers;print(storage.canonical_bytes(v.state['exports']).decode())"
    output=subprocess.check_output([sys.executable,'-X','utf8','-B','-c',code,str(svc.repository.root)],env=env,text=True,encoding='utf-8')
    reopened=json.loads(output)
    storage.write_new_json(root/'N01_RELOAD.json',reopened)
    assert reopened['objects'][result.object_id]==old
    replay=submit(svc,req,cmd=cmd,rev=result.revision_id)
    assert replay.reused and replay.revision_id==result.revision_id!=svc.get_project_view().revision_id
    assert replay_message(replay)=='该命令此前已完成，结果见版本 '+result.revision_id+'。'
    new=submit(svc,request(mode='audit_full'))
    assert saved(svc,result)==old and new.object_id!=result.object_id
    assert svc.get_publication_receipt(result.object_id,expected_revision=new.revision_id)==receipt
    assert old['created_at']==saved(svc,result)['created_at'] and old['export_id']==result.object_id
    storage.write_new_json(root/'N01_RECEIPT.json',receipt)


def test_P02_replay_download_no_audit_and_different_request_refused(b5_ready):
    svc,bid,_=b5_ready;cmd=command();r=submit(svc,request(bid),cmd=cmd)
    store=checked_store(svc.repository.database_path);before=store.get_audit_summary()
    record=saved(svc,r)
    a=svc.read_download(r.object_id,expected_revision=r.revision_id)
    b=svc.read_download(r.object_id,expected_revision=r.revision_id)
    replay=submit(svc,request(bid),cmd=cmd)
    assert replay.reused and a['data']==b['data'] and saved(svc,r)==record
    assert store.get_audit_summary()==before
    with pytest.raises(ValidationError):submit(svc,request(mode='audit_full'),cmd=cmd)
    with pytest.raises(StaleRevisionError):submit(svc,request(),rev=str(uuid4()))
    assert svc.get_project_view().revision_id==r.revision_id


def test_E01_X02_saved_cbe_to_package_verify_receipt(b5_ready):
    svc,bid,_=b5_ready;view=svc.get_project_view()
    plan=svc.preflight(request(bid),expected_revision=view.revision_id)
    assert plan['cbe_count']==1
    assert type(svc.repository) is ExportRepository
    before=copy.deepcopy(view.state['batches']);r=submit(svc,request(bid))
    current=svc.get_project_view();assert current.writes_allowed,current.blockers
    assert current.state['batches']==before
    record=saved(svc,r)
    verified=verify_bundle(svc.repository.root/record['package']['path'],expected_package_sha=record['package']['sha256'],
        expected_manifest_sha=record['manifest']['sha256'],receipt=svc.get_publication_receipt(r.object_id,expected_revision=r.revision_id))
    assert verified['numeric_payloads']=='verified' and verified['publication'].startswith('receipt_internally')
    assert record['publication']['producer_revision_id']==r.revision_id
    assert len(record['object_refs'][0]['source_refs'])>0


@pytest.mark.parametrize('field', ['schema','created_at','export_id','dependencies_sha256','publication'])
def test_P01_strict_record_rejects_corruption(b5_exported,field):
    svc,_,_,r=b5_exported;bad=copy.deepcopy(saved(svc,r));bad[field]=None
    with pytest.raises((ValidationError,TypeError,ValueError,KeyError)):ExportRecord.load(bad)


def test_P01_namespace_history_cannot_be_removed_or_changed(b5_exported):
    svc,_,_,r=b5_exported;state=svc.get_project_view().state
    for change in ('remove','timestamp','schema'):
        bad=copy.deepcopy(state)
        if change=='remove':del bad['exports']
        elif change=='timestamp':bad['exports']['objects'][r.object_id]['created_at']='2000-01-01T00:00:00Z'
        else:bad['exports']['schema']=2
        with pytest.raises((ValidationError,KeyError)):
            svc.repository.preserve(state,bad);svc.repository.validate_namespace(bad,svc.get_project_view().project_id)


def test_P01_repository_validation_never_constructs_quality_service(b5_exported,monkeypatch):
    svc,_,_,r=b5_exported
    def forbidden(*a,**k):raise AssertionError('Repository secretly constructed service')
    monkeypatch.setattr(QualityService,'__init__',forbidden)
    assert svc.repository.inspect().writes_allowed
    assert svc.repository.get_publication_receipt(r.object_id,expected_revision=r.revision_id)['export_id']==r.object_id


@pytest.mark.parametrize('field',['context_sha256','source_refs','required_event_ids','read_revision_id'])
def test_P01_candidate_reference_forgery_rejected(b5_exported,field):
    svc,_,_,r=b5_exported;view=svc.get_project_view();state=copy.deepcopy(view.state)
    ref=state['exports']['objects'][r.object_id]['object_refs'][0]
    ref[field]='0'*64 if field=='context_sha256'else []if field=='source_refs'else [str(uuid4())]if field=='required_event_ids'else str(uuid4())
    with pytest.raises(ValidationError):svc.repository.validate_namespace(state,view.project_id)
