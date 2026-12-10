from dataclasses import dataclass
import hashlib
import json
import sqlite3

import pytest

from audit_trail import AuditStore, AuditValidationError
from audit_trail.adapter import AuditAdapter
from audit_trail.model import canonical, digest
from formula_pairing import PairingIssue, PairingReport
from trace import DuplicateResolution, DuplicateSampleError, TraceTable


def make_adapter(tmp_path, *, project='P-01', batch='B-01'):
    store = AuditStore(tmp_path / 'audit.sqlite')
    run = store.start_run(actor='reviewer', project_id=project, batch_id=batch)
    return store, AuditAdapter(store, run, actor='reviewer', project_id=project, batch_id=batch)


def test_context_object_and_multisample_queries(tmp_path):
    store, adapter = make_adapter(tmp_path)
    event = adapter.record('quality_control_completed', sample_ids=('S001', 'S002'),
                           object_type='quality_report', object_id='report-run-1')
    assert event.project_id == 'P-01' and event.batch_id == 'B-01'
    assert event.sample_ids == ('S001', 'S002')
    assert store.query_events(project_id='P-01')[-1].event_id == event.event_id
    assert store.query_events(batch_id='B-01')[-1].event_id == event.event_id
    assert store.query_events(sample_id='S001')[-1].event_id == event.event_id
    assert store.query_events(audit_run_id=adapter.audit_run_id)[-1].event_id == event.event_id
    adapter.operation(lambda: {'ok': True}, started_type='layout_mapping_started',
        completed_type='layout_mapping_completed', batch_id='B-override',
        metadata=lambda value: {'object_type': 'mapping', 'object_id': 'stable-map-1'})
    assert store.query_events(audit_run_id=adapter.audit_run_id)[-2].batch_id == 'B-override'
    assert store.query_events(audit_run_id=adapter.audit_run_id)[-1].batch_id == 'B-override'
    other = AuditAdapter(store, store.start_run(actor='reviewer', project_id='P-02', batch_id='B-02'),
                         actor='reviewer', project_id='P-02', batch_id='B-02')
    other.record('diagnostics_completed', sample_ids=('S001',))
    assert {e.project_id for e in store.query_events(sample_id='S001')} == {'P-01', 'P-02'}
    assert event in store.query_events(project_id='P-01', audit_run_id=adapter.audit_run_id)


def test_duplicate_and_pairing_confirmation_record_only_success(tmp_path):
    store, adapter = make_adapter(tmp_path)
    duplicate = DuplicateSampleError(sheet='Sheet1', sample_id='S001', ion='Na',
        conflicting_cells=('B2', 'C2'), conflicting_trace_ids=('f:Sheet1!B2', 'f:Sheet1!C2'))
    table = TraceTable(records=(), duplicates=(duplicate,))
    invalid = DuplicateResolution(sample_id='S001', ion='Na', selected_trace_id='not-a-trace',
                                  confirmed_by='reviewer')
    with pytest.raises(ValueError): adapter.resolve_duplicates(table, (invalid,))
    failed = store.query_events(audit_run_id=adapter.audit_run_id)[-1]
    assert failed.event_type == 'operation_failed' and failed.status == 'failed'
    resolution = DuplicateResolution(sample_id='S001', ion='Na',
        selected_trace_id='f:Sheet1!B2', confirmed_by='reviewer')
    resolved = adapter.resolve_duplicates(table, (resolution,))
    assert resolved.is_ready_for_computation and not table.is_ready_for_computation
    event = store.query_events(sample_id='S001')[-1]
    assert event.event_type == 'manual_confirmation_recorded'
    assert event.details['confirmations'][0]['result_status'] == 'confirmed'

    issue = PairingIssue('issue-1', 'FORMULA', 'review required', True,
        sheet='Raw', sample_id='S001', ion='Na', trace_ids=('f:Raw!B2',))
    report = PairingReport((), (), (), (issue,))
    with pytest.raises(ValueError):
        adapter.confirm_pairing_issue(report, 'issue-1', confirmed_by='', rationale='')
    assert report.confirmations == []
    assert store.query_events(audit_run_id=adapter.audit_run_id)[-1].event_type == 'operation_failed'
    confirmed = adapter.confirm_pairing_issue(report, 'issue-1', confirmed_by='reviewer',
        rationale='Reviewed source workbook', trace_ids=('f:Raw!B2',))
    assert confirmed.issue_id == 'issue-1' and report.is_ready_for_computation
    pairing_event = store.query_events(sample_id='S001')[-1]
    assert pairing_event.details['result_status'] == 'confirmed'
    with pytest.raises(AuditValidationError):
        adapter.resolve_duplicates(table, (resolution,), detection_report=object())


@dataclass(frozen=True)
class BDLRecord:
    sample_id: str
    ion: str
    trace_id: str
    is_bdl: bool = True
    value_type: str = 'BDL'
    is_bdl_replacement: bool = False
    detection_limit: float | None = None
    bdl_replacement_value: float | None = None
    effective_unit: str = 'mg/L'
    requires_confirmation: bool = True
    issue_type: str = 'UNPARSEABLE_BDL'
    unit_confirmed_value: str | None = None
    unit_confirmed_by: str | None = None
    unit_confirmed_at: str | None = None


@dataclass(frozen=True)
class Cleaning:
    records: tuple
    batch_id: str = 'B-01'
    bdl_method: int = 1


def test_cleaning_confirmation_records_only_existing_confirmed_values(tmp_path):
    store, adapter = make_adapter(tmp_path)
    unresolved = BDLRecord('S003', 'Cl', 'f:Sheet!C3')
    explicit = BDLRecord('S004', 'Cl', 'f:Sheet!C4', is_bdl=False,
        value_type='numeric', unit_confirmed_value='mg/L', unit_confirmed_by='reviewer',
        unit_confirmed_at='2026-11-25T10:00:00+08:00')
    rows = adapter.record_cleaning_confirmations(Cleaning((unresolved, explicit)))
    assert len(rows) == 1 and rows[0].sample_ids == ('S004',)
    assert rows[0].details['result_status'] == 'confirmed'
    assert rows[0].details['confirmed_by'] == 'reviewer'


def test_bdl_records_are_split_and_queryable_without_loss(tmp_path):
    store, adapter = make_adapter(tmp_path)
    records = tuple(BDLRecord(f'S{i:04d}', 'Na', ('表' * 800) + f':Sheet!A{i}') for i in range(220))
    result = adapter.record_bdl(Cleaning(records))
    assert len(result) > 2
    rows = store.query_events(batch_id='B-01', event_type='bdl_handling_recorded')
    assert len(rows) == len(result)
    summary = rows[0]
    children = [e for e in rows if e.event_id != summary.event_id]
    emitted = [r for e in children for r in e.details['records']]
    assert len(emitted) == len(records)
    assert {r['trace_id'] for r in emitted} == {r.trace_id for r in records}
    assert store.query_events(sample_id='S0001', event_type='bdl_handling_recorded')
    assert all(len(canonical(e.details).encode('utf-8')) <= 65536 for e in rows)
    assert store.verify_audit_chain().valid


def test_bdl_batch_append_rolls_back_entire_group(tmp_path, monkeypatch):
    store, adapter = make_adapter(tmp_path)
    cleaning = Cleaning(tuple(BDLRecord(f'S{i}', 'Na', f'f:S!A{i}') for i in range(10)))
    before = store.query_events()
    monkeypatch.setattr(store, '_commit', lambda conn: (_ for _ in ()).throw(RuntimeError('commit injected')))
    with pytest.raises(RuntimeError):
        adapter.record_bdl(cleaning)
    monkeypatch.undo()
    assert store.query_events() == before
    assert store.verify_audit_chain().valid


def test_checkpoint_validates_export_file_against_recorded_hash(tmp_path):
    store, adapter = make_adapter(tmp_path)
    adapter.record('diagnostics_completed', sample_ids=('S001',))
    export = store.export_full_audit(tmp_path / 'full.jsonl')
    checkpoint_path = tmp_path / 'checkpoint.json'
    store.create_checkpoint(checkpoint_path, full_export_path=export.path)
    assert store.verify_checkpoint(checkpoint_path).export_status == 'not_supplied'
    assert store.verify_checkpoint(checkpoint_path, full_export_path=export.path).export_status == 'matched'
    (tmp_path / 'full.jsonl').write_text('{}\n', encoding='utf-8')
    assert store.verify_checkpoint(checkpoint_path, full_export_path=export.path).export_status == 'mismatch'
    assert store.verify_checkpoint(checkpoint_path, full_export_path=tmp_path / 'missing.jsonl').export_status == 'missing'


def test_schema_migration_preserves_events_and_chain(tmp_path):
    store, adapter = make_adapter(tmp_path)
    event = adapter.record('quality_control_completed', sample_ids=('S001', 'S002'))
    before = store.verify_audit_chain()
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
        conn.execute('DELETE FROM event_samples WHERE sequence=?', (event.sequence,))
    migrated = AuditStore(store.path)
    assert migrated.verify_audit_chain().head_hash == before.head_hash
    assert [e.event_id for e in migrated.query_events(sample_id='S001')] == [event.event_id]


def test_checkpoint_event_structure_detects_invalid_end_parent(tmp_path):
    store, adapter = make_adapter(tmp_path)
    store.end_run(adapter.audit_run_id, status='success')
    before = store.verify_audit_chain()
    with sqlite3.connect(store.path) as conn:
        row = conn.execute("SELECT sequence,payload FROM events WHERE event_type='run_completed'").fetchone()
        payload = json.loads(row[1]); payload['parent_event_id'] = None
        # Rehash the mutated row so verification must reject its lifecycle structure.
        encoded = canonical(payload)
        conn.execute('UPDATE events SET payload=?,event_hash=? WHERE sequence=?',
                     (encoded, digest(encoded), row[0]))
    assert not store.verify_audit_chain().valid
    assert before.valid
