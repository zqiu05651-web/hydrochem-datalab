"""Native Stage3C full/excerpt/checkpoint boundaries and snapshot pagination."""
import copy
import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4
import pytest
from test_batch5_export_contracts import b5_template,b5_ready,b5_exported_template,b5_exported,submit,request,saved,profile
from batch5.audit_views import AuditQueryService
from batch5.export_models import normalize_request
from batch5.verify_bundle import verify_bundle
from application.audit_facade import checked_store
from application.errors import ValidationError
from audit_trail.store import AuditStore,verify_full_export


def test_A01_filter_before_pagination_and_object_context(b5_exported):
    svc,bid,_,r=b5_exported;view=svc.get_project_view()
    query=AuditQueryService(svc.repository.root,actor='审计查看者')
    filters={'object_id':r.object_id,'status':'success'}
    page=query.query(filters,expected_revision=view.revision_id,page_size=1)
    expected=[e.to_dict() for e in checked_store(svc.repository.database_path).query_events() if e.object_id==r.object_id and e.status=='success']
    assert page['matched_total']==len(expected) and page['events']==expected[:1]
    unfiltered=query.query({},expected_revision=view.revision_id,page_size=1)
    assert unfiltered['next_cursor']
    p2=query.query({},expected_revision=view.revision_id,cursor=unfiltered['next_cursor'],page_size=1)
    assert p2['events'][0]['sequence']==unfiltered['events'][0]['sequence']+1
    ref=saved(svc,r)['object_refs'][0]
    context=query.get_object_audit(ref,expected_revision=view.revision_id)
    assert any(e['event_id']==ref['terminal_event_id'] for e in context['direct'])
    assert all(e['object_id']!=ref['object_id'] for e in context['relation_context'])
    with pytest.raises(ValidationError):query.query({'project_id':str(uuid4())},expected_revision=view.revision_id)


def test_A02_cursor_rejects_new_audit_head_and_query(b5_exported):
    svc,_,_,_=b5_exported;view=svc.get_project_view();query=AuditQueryService(svc.repository.root,actor='查看者')
    page=query.query({},expected_revision=view.revision_id,page_size=1)
    with pytest.raises(ValidationError):query.query({'status':'success'},expected_revision=view.revision_id,cursor=page['next_cursor'])
    project=__import__('application.storage',fromlist=['read_json']).read_json(svc.repository.root/'project.json')
    from application.audit_facade import adapter_for
    adapter_for(checked_store(svc.repository.database_path),project,'独立审计测试者',None).record(
        'manual_confirmation_started',status='started',object_type='test_note',object_id=str(uuid4()),details={'test':'audit_only'})
    with pytest.raises(ValidationError):query.query({},expected_revision=view.revision_id,cursor=page['next_cursor'])


def test_A03_full_unchanged_cutoff_receipt_and_chain(b5_ready):
    svc,_,root=b5_ready;r=submit(svc,request(mode='audit_full'));record=saved(svc,r)
    data=(svc.repository.root/record['package']['path']).read_bytes()
    with zipfile.ZipFile(io.BytesIO(data))as z:
        raw=z.read('audit/full.jsonl');cutoff=root/'cutoff.jsonl';cutoff.write_bytes(raw)
        events=[json.loads(s)for s in raw.splitlines()]
        assert r.audit_event_ids[-1] not in {e.get('event_id') for e in events}
        assert not any('/cbe/' in n for n in z.namelist())
    full=root/'after.jsonl';checked_store(svc.repository.database_path).export_full_audit(full)
    assert verify_full_export(cutoff).event_count==record['audit_anchor']['event_count']
    receipt=svc.get_publication_receipt(r.object_id,expected_revision=r.revision_id)
    result=verify_bundle(data,receipt=receipt,full_audit_path=full)
    assert result['audit']=='full_chain_valid_at_cutoff'
    assert result['publication']=='receipt_verified_against_supplied_full_chain'
    damaged=root/'damaged.jsonl';damaged.write_bytes(raw.replace(b'"actor":',b'"ACTOR":',1))
    with pytest.raises(Exception):verify_full_export(damaged)


@pytest.mark.parametrize('empty',[False,True])
def test_A04_native_excerpt_partial_and_independent_membership(b5_ready,monkeypatch,empty):
    svc,bid,root=b5_ready;calls=[];native=AuditStore.export_audit_excerpt
    def traced(self,path,*,filters):
        calls.append(copy.deepcopy(filters));return native(self,path,filters=filters)
    monkeypatch.setattr(AuditStore,'export_audit_excerpt',traced)
    filters={'event_type':'never_exists' if empty else 'cbe_computation_completed'}
    r=submit(svc,request(bid,mode='audit_excerpt',filters=filters));record=saved(svc,r)
    assert calls==[{**filters,'batch_id':bid}]
    result=verify_bundle(svc.repository.root/record['package']['path'])
    assert result['audit']=='membership_not_independently_verified'
    full=root/'after.jsonl';checked_store(svc.repository.database_path).export_full_audit(full)
    verified=verify_bundle(svc.repository.root/record['package']['path'],full_audit_path=full)
    assert verified['audit']=='membership_verified_against_supplied_full_chain'
    with zipfile.ZipFile(svc.repository.root/record['package']['path'])as z:
        lines=[json.loads(s)for s in z.read('audit/excerpt.jsonl').splitlines()]
        assert lines[0]['partial'] is True
        assert (len(lines)==1)==empty


@pytest.mark.parametrize('field',['object_id','status','object_type','limit','offset'])
def test_A04_unsupported_export_filters_are_explicitly_rejected(field):
    with pytest.raises(ValidationError):normalize_request(request(mode='audit_excerpt',filters={field:'x'}))


def test_A05_checkpoint_status_axes_and_no_automatic_repair(b5_exported):
    svc,bid,root,_=b5_exported;query=AuditQueryService(svc.repository.root,actor='只读核对者')
    cp=root/'checkpoint.json';full=root/'checkpoint_full.jsonl';store=checked_store(svc.repository.database_path)
    store.export_full_audit(full);store.create_checkpoint(cp,full_export_path=full)
    before=cp.read_bytes();status=query.get_status(checkpoint_path=cp,full_export_path=full)
    assert status['checkpoint_status']=='matched'
    profile(svc.quality,bid)
    stale=query.get_status(checkpoint_path=cp,full_export_path=full)
    assert stale['checkpoint_status']=='stale' and cp.read_bytes()==before
    missing=query.get_status(checkpoint_path=root/'missing.json')
    assert missing['checkpoint_status']=='missing'
    bad=root/'bad.json';bad.write_bytes(b'{')
    broken=query.get_status(checkpoint_path=bad)
    assert broken['checkpoint_status']!='matched'


@pytest.mark.parametrize('scenario',['database_mismatch','uncommitted_checkpoint','wrong_full','missing_full'])
def test_A05_checkpoint_independent_status_and_export_status(b5_exported,scenario):
    svc,_,root,_=b5_exported;query=AuditQueryService(svc.repository.root,actor='独立核对者')
    store=checked_store(svc.repository.database_path);cp=root/'cp.json';full=root/'full.jsonl'
    store.export_full_audit(full);store.create_checkpoint(cp,full_export_path=full)
    if scenario=='database_mismatch':
        other=AuditStore(root/'other.sqlite');other.create_checkpoint(root/'other_cp.json')
        status=query.get_status(checkpoint_path=root/'other_cp.json');assert status['checkpoint_status']=='database_mismatch'
    elif scenario=='uncommitted_checkpoint':
        import sqlite3
        with sqlite3.connect(svc.repository.database_path)as c:c.execute('DELETE FROM checkpoint_receipts')
        status=query.get_status(checkpoint_path=cp,full_export_path=full);assert status['checkpoint_status']=='uncommitted_checkpoint'and status['checkpoint_export_status']=='matched'
    else:
        path=root/'wrong.jsonl'
        if scenario=='wrong_full':path.write_bytes(b'broken')
        status=query.get_status(checkpoint_path=cp,full_export_path=path)
        assert status['checkpoint_status']=='matched'and status['checkpoint_export_status']==('mismatch'if scenario=='wrong_full'else 'missing')
