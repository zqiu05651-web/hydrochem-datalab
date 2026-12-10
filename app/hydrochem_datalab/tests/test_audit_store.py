from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from uuid import uuid4

import pytest
from audit_trail import (
    AuditStore, AuditEvent, AuditValidationError, AuditIntegrityError, AuditWriteError,
    AuditCheckpointError, DuplicateAuditEventError, AuditEventNotFound, verify_full_export,
)
from audit_trail.model import GENESIS, canonical, digest


@pytest.fixture
def store(tmp_path): return AuditStore(tmp_path/'audit.sqlite', busy_timeout_ms=1000)


def add(store, run, **kw):
    return store.append_event(AuditEvent(**(dict(audit_run_id=run, actor='op', action='import',
        event_type='file_imported', status='success') | kw)))


def snapshot(store): return [e.to_dict() for e in store.query_events()], store.verify_audit_chain().head_hash


def test_storage_genesis_reopen_settings_and_parent(store):
    assert store.verify_audit_chain().event_count == 0
    run = store.start_run(actor='op', project_id='project', batch_id='batch')
    a = add(store, run, sample_ids=['S1'], timestamp='2026-11-26T00:00:00Z')
    b = add(store, run, parent_event_id=a.event_id, timestamp='2026-11-25T00:00:00Z')
    assert [e.sequence for e in store.query_events()] == [1, 2, 3]
    assert store.query_events()[0].previous_event_hash == GENESIS
    assert b.previous_event_hash == a.event_hash
    assert store.get_event(a.event_id) == a
    assert AuditStore(store.path).get_event(a.event_id) == a
    assert store.verify_audit_chain().valid
    with store._connection() as conn:
        assert conn.execute('PRAGMA foreign_keys').fetchone()[0] == 1
        assert conn.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        assert conn.execute('PRAGMA synchronous').fetchone()[0] == 2
        with pytest.raises(sqlite3.IntegrityError): conn.execute('INSERT INTO event_samples VALUES(999,?)', ('S',))
    with pytest.raises(AuditEventNotFound): store.get_event(str(uuid4()))


def test_duplicates_parents_run_lifecycle(store):
    r1 = store.start_run(actor='op'); r2 = store.start_run(actor='op')
    a = add(store, r1)
    before = snapshot(store)
    with pytest.raises(DuplicateAuditEventError): store.append_event(a.event)
    for run, parent in [(r2, a.event_id), (r1, str(uuid4()))]:
        with pytest.raises(AuditValidationError): add(store, run, parent_event_id=parent)
    e = AuditEvent(audit_run_id=r1, actor='op', action='import', event_type='file_imported', status='success')
    with pytest.raises(AuditValidationError): store.append_event(replace(e, parent_event_id=e.event_id))
    with pytest.raises(AuditValidationError): add(store, str(uuid4()))
    assert snapshot(store) == before
    with pytest.raises(AuditValidationError): store.end_run(r1, status='started')
    end = store.end_run(r1, status='blocked')
    assert end.event_type == 'run_completed' and end.status == 'blocked'
    with pytest.raises(AuditValidationError): store.end_run(r1, status='success')
    with pytest.raises(AuditValidationError): add(store, r1)
    assert store.verify_audit_chain().valid


def test_transaction_rollback(store, monkeypatch):
    run = store.start_run(actor='op'); before = snapshot(store)
    def fail(conn): raise sqlite3.OperationalError('injected commit')
    monkeypatch.setattr(store, '_commit', fail)
    with pytest.raises(AuditWriteError): add(store, run)
    assert snapshot(store) == before


def test_concurrent_append_and_end(store):
    run = store.start_run(actor='op')
    with ThreadPoolExecutor(max_workers=6) as pool:
        events = list(pool.map(lambda _: add(store, run), range(36)))
    assert len({e.sequence for e in events}) == 36
    def end(_):
        try: return store.end_run(run, status='success')
        except AuditValidationError: return None
    with ThreadPoolExecutor(max_workers=6) as pool: ends = list(pool.map(end, range(6)))
    assert sum(e is not None for e in ends) == 1
    assert store.verify_audit_chain().event_count == 38
    assert store.verify_audit_chain().valid


@pytest.mark.parametrize('mutation', ['payload', 'actor', 'event_hash', 'previous_event_hash', 'gap', 'delete', 'reorder', 'samples'])
def test_tamper_detection(store, mutation):
    run = store.start_run(actor='op'); add(store, run); add(store, run)
    with store._connection() as conn:
        if mutation in ('payload', 'actor', 'event_hash', 'previous_event_hash'):
            value = '{}' if mutation == 'payload' else 'tampered'
            conn.execute(f'UPDATE events SET {mutation}=? WHERE sequence=2', (value,))
        elif mutation == 'gap': conn.execute('UPDATE events SET sequence=8 WHERE sequence=3')
        elif mutation == 'delete': conn.execute('DELETE FROM events WHERE sequence=2')
        elif mutation == 'reorder':
            conn.execute('UPDATE events SET sequence=9 WHERE sequence=3')
            conn.execute('UPDATE events SET sequence=3 WHERE sequence=2')
            conn.execute('UPDATE events SET sequence=2 WHERE sequence=9')
        else: conn.execute("INSERT INTO event_samples VALUES(2,'forged')")
    result = store.verify_audit_chain()
    assert not result.valid and result.sequence is not None and result.error
    with pytest.raises(AuditIntegrityError): store.create_checkpoint(store.path.parent/'cp.json')


def test_queries_exports_backup_summary(store, tmp_path):
    run = store.start_run(actor='op', project_id='P', batch_id='B')
    a = add(store, run, sample_ids=['S'], project_id='P', batch_id='B')
    store.end_run(run, status='success')
    before = snapshot(store)
    assert store.query_events(sample_id='S') == (a,)
    # Start, import and end all retain the explicitly supplied project/batch identity.
    assert [e.event_type for e in store.query_events(project_id='P', batch_id='B', actor='op', audit_run_id=run)] == ['run_started', 'file_imported', 'run_completed']
    assert store.query_events(event_type='file_imported', start_time=a.timestamp, end_time=a.timestamp) == (a,)
    assert len(store.query_events(limit=1)) == 1
    assert not store.query_events(sample_id='absent')
    with pytest.raises(AuditValidationError): store.query_events(limit=-1)
    with pytest.raises(AuditValidationError): store.query_events(start_time='2027-01-01T00:00:00Z', end_time='2026-01-01T00:00:00Z')
    full = store.export_full_audit(tmp_path/'full.jsonl')
    assert full.event_count == 3 and verify_full_export(full.path).head_hash == before[1]
    partial = store.export_audit_excerpt(tmp_path/'partial.jsonl', filters={'sample_id':'S'})
    lines = Path(partial.path).read_text(encoding='utf-8').splitlines()
    assert json.loads(lines[0])['partial'] and json.loads(lines[1]) == a.to_dict()
    assert not partial.full_chain_verified
    with pytest.raises(AuditIntegrityError): verify_full_export(partial.path)
    Path(full.path).write_text('\n'.join(Path(full.path).read_text(encoding='utf-8').splitlines()[:-1]), encoding='utf-8')
    with pytest.raises(AuditIntegrityError): verify_full_export(full.path)
    assert store.get_audit_summary()['runs'] == {run:'success'}
    backup = AuditStore(store.backup(tmp_path/'backup.sqlite'))
    assert snapshot(backup) == before
    assert snapshot(store) == before


def test_checkpoint_normal_stale_modified_truncated(store, tmp_path):
    run = store.start_run(actor='op'); add(store, run)
    cp = tmp_path/'cp.json'; before = snapshot(store)
    store.create_checkpoint(cp)
    assert store.verify_checkpoint(cp).status == 'matched'
    assert store.read_checkpoint(cp).sequence == 2
    assert snapshot(store) == before
    saved = cp.read_bytes(); add(store, run)
    assert store.verify_checkpoint(cp).status == 'stale' and cp.read_bytes() == saved
    store.create_checkpoint(cp)
    with store._connection() as conn: conn.execute('DELETE FROM events WHERE sequence=3')
    assert store.verify_audit_chain().valid
    assert store.verify_checkpoint(cp).status == 'tail_truncated'
    modified = json.loads(cp.read_bytes()); modified['checkpoint']['head_hash'] = 'a'*64
    cp.write_text(canonical(modified), encoding='utf-8')
    with pytest.raises(AuditIntegrityError): store.read_checkpoint(cp)
    cp.write_bytes(b'broken')
    with pytest.raises(AuditIntegrityError): store.read_checkpoint(cp)


@pytest.mark.parametrize('stage', ['write', 'validate', 'replace', 'commit'])
@pytest.mark.parametrize('existing', [False, True])
def test_checkpoint_faults_preserve_old(store, tmp_path, monkeypatch, stage, existing):
    run = store.start_run(actor='op'); cp = tmp_path/'cp.json'
    if existing: store.create_checkpoint(cp)
    old = cp.read_bytes() if existing else None
    add(store, run); before = snapshot(store)
    def fail(*args): raise OSError('injected '+stage)
    name = {'write':'_write_temp', 'validate':'_validate_temp', 'replace':'_replace', 'commit':'_commit'}[stage]
    original = getattr(store, name); calls = []
    def once(*args):
        calls.append(1)
        if len(calls) == 1: return fail(*args)
        return original(*args)
    monkeypatch.setattr(store, name, once)
    with pytest.raises(AuditCheckpointError) as info: store.create_checkpoint(cp)
    assert not info.value.state_uncertain
    assert (cp.read_bytes() if cp.exists() else None) == old
    assert snapshot(store) == before
    assert not list(tmp_path.glob('*.tmp')) and not list(tmp_path.glob('.*.tmp'))


def test_checkpoint_restore_failure_is_uncertain(store, tmp_path, monkeypatch):
    run = store.start_run(actor='op'); cp = tmp_path/'cp.json'; store.create_checkpoint(cp)
    add(store, run); before = snapshot(store)
    def commit_fail(conn): raise sqlite3.OperationalError('commit failed')
    def restore_fail(*args): raise OSError('restore failed')
    monkeypatch.setattr(store, '_commit', commit_fail)
    monkeypatch.setattr(store, '_restore_checkpoint', restore_fail)
    with pytest.raises(AuditCheckpointError) as caught: store.create_checkpoint(cp)
    assert caught.value.state_uncertain
    assert isinstance(caught.value.original_error, sqlite3.OperationalError)
    assert isinstance(caught.value.recovery_error, OSError)
    assert snapshot(store) == before
    assert AuditStore(store.path).verify_checkpoint(cp).status == 'uncommitted_checkpoint'


def test_checkpoint_crash_after_replace_before_commit(store, tmp_path):
    run = store.start_run(actor='op'); cp = tmp_path/'cp.json'; store.create_checkpoint(cp)
    add(store, run); before = snapshot(store)
    code = """
import os,sys
from audit_trail import AuditStore
s=AuditStore(sys.argv[1])
s._commit=lambda conn: os._exit(73)
s.create_checkpoint(sys.argv[2])
"""
    result = subprocess.run([sys.executable, '-c', code, str(store.path), str(cp)], check=False)
    assert result.returncode == 73
    reopened = AuditStore(store.path)
    assert reopened.verify_checkpoint(cp).status == 'uncommitted_checkpoint'
    assert snapshot(reopened) == before


def test_checkpoint_snapshot_blocks_append_then_expires(store, tmp_path, monkeypatch):
    run = store.start_run(actor='op'); cp = tmp_path/'cp.json'; before = snapshot(store)
    entered, release = threading.Event(), threading.Event()
    original = store._validate_temp
    def pause(*args):
        entered.set(); assert release.wait(5); original(*args)
    monkeypatch.setattr(store, '_validate_temp', pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(store.create_checkpoint, cp)
        assert entered.wait(5)
        other = AuditStore(store.path, busy_timeout_ms=20)
        with pytest.raises(AuditWriteError): add(other, run)
        release.set(); checkpoint = future.result(timeout=5)
    assert checkpoint.sequence == checkpoint.event_count == len(before[0])
    assert store.verify_checkpoint(cp).status == 'matched'
    add(store, run)
    assert store.verify_checkpoint(cp).status == 'stale'


@pytest.mark.parametrize('suffix', ['', '-wal', '-shm'])
def test_checkpoint_refuses_database_paths(store, suffix):
    with pytest.raises(AuditValidationError): store.create_checkpoint(str(store.path)+suffix)


def test_multiprocess_append(store):
    run = store.start_run(actor='op')
    code = """
import sys
from audit_trail import AuditStore,AuditEvent
s=AuditStore(sys.argv[1])
for _ in range(6):
 s.append_event(AuditEvent(audit_run_id=sys.argv[2],actor='child',action='import',event_type='file_imported',status='success'))
"""
    processes = [subprocess.Popen([sys.executable,'-c',code,str(store.path),run]) for _ in range(3)]
    assert [p.wait(timeout=15) for p in processes] == [0,0,0]
    result = store.verify_audit_chain()
    assert result.valid and result.event_count == 19


def test_retrieval_filter_cannot_hide_modified_index(store):
    run = store.start_run(actor='op'); event = add(store, run, sample_ids=['S'])
    with store._connection() as conn:
        conn.execute("UPDATE events SET actor='hidden' WHERE event_id=?", (event.event_id,))
    with pytest.raises(AuditIntegrityError): store.query_events(actor='op')
    with pytest.raises(AuditIntegrityError): store.get_event(event.event_id)


def test_checkpoint_content_rehashed_and_wrong_database(store, tmp_path):
    store.start_run(actor='op'); path = tmp_path/'cp.json'; store.create_checkpoint(path)
    cp = json.loads(path.read_bytes())
    cp['checkpoint']['head_hash'] = 'a'*64
    cp['sha256'] = digest(canonical(cp['checkpoint']))
    path.write_text(canonical(cp), encoding='utf-8')
    assert store.verify_checkpoint(path).status == 'uncommitted_checkpoint'
    other = AuditStore(tmp_path/'other.sqlite')
    assert other.verify_checkpoint(path).status == 'database_mismatch'


def test_checkpoint_actual_temporary_corruption(store, tmp_path, monkeypatch):
    store.start_run(actor='op'); path = tmp_path/'cp.json'; store.create_checkpoint(path)
    old = path.read_bytes(); before = snapshot(store); original = store._write_temp
    def corrupt(*args):
        temp = original(*args); temp.write_bytes(b'corrupted temporary data'); return temp
    monkeypatch.setattr(store, '_write_temp', corrupt)
    with pytest.raises(AuditIntegrityError): store.create_checkpoint(path)
    assert path.read_bytes() == old and snapshot(store) == before
    assert not list(tmp_path.glob('.*.tmp'))


def test_checkpoint_verification_phase_waits_for_append(store, tmp_path, monkeypatch):
    run = store.start_run(actor='op'); other = AuditStore(store.path)
    entered, append_called, release = threading.Event(), threading.Event(), threading.Event()
    original = store._verify
    def pause(conn):
        result = original(conn); entered.set(); assert release.wait(5); return result
    monkeypatch.setattr(store, '_verify', pause)
    def append():
        append_called.set(); return add(other, run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        checkpoint = pool.submit(store.create_checkpoint, tmp_path/'cp.json')
        assert entered.wait(5)
        pending = pool.submit(append); assert append_called.wait(5)
        assert not pending.done()
        release.set()
        cp = checkpoint.result(timeout=5); appended = pending.result(timeout=5)
    assert cp.event_count == cp.sequence == 1 and appended.sequence == 2
    assert other.verify_checkpoint(tmp_path/'cp.json').status == 'stale'


def test_checkpoint_transaction_begin_failure(store, tmp_path):
    store.start_run(actor='op'); path = tmp_path/'cp.json'; store.create_checkpoint(path)
    old = path.read_bytes(); before = snapshot(store)
    other = AuditStore(store.path, busy_timeout_ms=10)
    with store._connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        with pytest.raises(AuditCheckpointError) as caught: other.create_checkpoint(path)
        assert isinstance(caught.value.original_error, sqlite3.OperationalError)
    assert path.read_bytes() == old and snapshot(store) == before


def test_uncommitted_event_transaction_recovers_on_process_exit(store):
    run = store.start_run(actor='op'); before = snapshot(store)
    code = """
import os,sys
from audit_trail import AuditStore,AuditEvent
s=AuditStore(sys.argv[1]); s._commit=lambda conn: os._exit(74)
s.append_event(AuditEvent(audit_run_id=sys.argv[2],actor='child',action='import',event_type='file_imported',status='success'))
"""
    child = subprocess.run([sys.executable,'-c',code,str(store.path),run])
    assert child.returncode == 74
    assert snapshot(AuditStore(store.path)) == before
