"""Event-local sample links must never inherit another operation or batch."""
from dataclasses import replace
import json
from pathlib import Path
import sqlite3

import pandas as pd
import pytest

from audit_trail import AuditIntegrityError, AuditStore, AuditValidationError, verify_full_export
from audit_trail.adapter import AuditAdapter
from core.cleaning import clean_records
from core.consistency import UnconfirmedIssueError
from core.quality_control import run_quality_checks
from core.units import convert_dataframe
from detection_report import ConfirmationItem, DetectionReport
from formula_pairing import PairingIssue, PairingReport
from io_excel import MissingExcelFileError
from trace import DuplicateResolution, DuplicateSampleError, TraceTable
from _excel_fixtures import write_xlsx
from _trace_fixtures import covering_trace_table


SHA = 'a' * 64
GOLDEN_A = dict(Na=100, K=5, Ca=60, Mg=20, HCO3=300, Cl=90, SO4=80, NO3=10, F=1)
UNITS = {ion: 'mg/L' for ion in GOLDEN_A}


@pytest.fixture
def adapter(tmp_path):
    store = AuditStore(tmp_path / 'audit.sqlite')
    run = store.start_run(actor='reviewer', project_id='P')
    return AuditAdapter(store, run, actor='reviewer', project_id='P')


def frame(sample):
    return pd.DataFrame([GOLDEN_A], index=[sample])


def qc(sample):
    return run_quality_checks(frame(sample), input_file_sha256=SHA, units_map=UNITS,
                              water_types={sample: 'groundwater'})


def test_sample_ids_do_not_leak_between_events(adapter):
    e1 = adapter.record('diagnostics_completed', sample_ids=('S1',))
    e2 = adapter.record('diagnostics_completed', sample_ids=('S2',))
    assert e1.sample_ids == ('S1',)
    assert e2.sample_ids == ('S2',)
    assert adapter.store.query_events(sample_id='S1') == (e1,)
    assert adapter.store.query_events(sample_id='S2') == (e2,)


def test_same_adapter_distinct_batches_have_exact_sample_queries(adapter):
    e1 = adapter.register_batch(batch_id='b1', file_sha256=SHA, sample_ids=['S1'])
    e2 = adapter.register_batch(batch_id='b2', file_sha256='b' * 64, sample_ids=['S2'])
    assert e1.sample_ids == ('S1',) and e1.batch_id == 'b1'
    assert e2.sample_ids == ('S2',) and e2.batch_id == 'b2'
    assert adapter.store.query_events(sample_id='S1') == (e1,)
    assert adapter.store.query_events(sample_id='S2') == (e2,)
    assert adapter.store.query_events(batch_id='b1') == (e1,)
    assert adapter.store.query_events(batch_id='b2') == (e2,)
    assert adapter.batch_id == 'b2'


def test_multisample_event_is_queryable_by_each_participant_only(adapter):
    adapter.record('diagnostics_completed', sample_ids=('previous',))
    supplied = ['S3', 'S1', 'S2', 'S1']
    e = adapter.record('quality_control_completed', sample_ids=supplied)
    assert e.sample_ids == ('S1', 'S2', 'S3')
    assert supplied == ['S3', 'S1', 'S2', 'S1']
    for sample in e.sample_ids:
        assert adapter.store.query_events(sample_id=sample) == (e,)
    assert e not in adapter.store.query_events(sample_id='previous')


def test_events_without_samples_do_not_inherit_run_history(adapter):
    previous = adapter.record('diagnostics_completed', sample_ids=('S1',))
    for samples in (None, ()):
        fields = {} if samples is None else {'sample_ids': samples}
        e = adapter.record('report_exported', **fields)
        assert e.sample_ids == ()
    # A second run_started in the same run is still forbidden by the lifecycle guard.
    before = adapter.store.query_events()
    with pytest.raises(AuditValidationError):
        adapter.record('run_started', status='started')
    assert adapter.store.query_events() == before
    end = adapter.store.end_run(adapter.audit_run_id, status='success')
    assert end.sample_ids == ()
    new_run = adapter.store.start_run(actor='reviewer')
    start = adapter.store.query_events(audit_run_id=new_run)[0]
    assert start.event_type == 'run_started' and start.sample_ids == ()
    assert adapter.store.query_events(sample_id='S1') == (previous,)


@pytest.mark.parametrize('samples', ['S1', [''], [None], [1]])
def test_record_keeps_model_sample_validation(adapter, samples):
    before = adapter.store.query_events()
    with pytest.raises(AuditValidationError):
        adapter.record('diagnostics_completed', sample_ids=samples)
    assert adapter.store.query_events() == before


@pytest.mark.parametrize('outcome', ['success', 'failed'])
def test_operation_does_not_inherit_previous_event_samples(adapter, outcome):
    prior = adapter.record('diagnostics_completed', sample_ids=('S1',))
    def perform():
        if outcome == 'failed':
            raise ValueError('synthetic business failure')
        return 'result'
    def invoke():
        return adapter.operation(perform, started_type='diagnostics_started',
            completed_type='diagnostics_completed',
            metadata=lambda _: {'sample_ids': ('S2',)},
            failure_metadata=lambda _: {'sample_ids': ('S2',)})
    if outcome == 'failed':
        with pytest.raises(ValueError):
            invoke()
    else:
        assert invoke() == 'result'
    start, end = adapter.store.query_events()[-2:]
    assert start.sample_ids == () and end.sample_ids == ('S2',)
    assert adapter.store.query_events(sample_id='S1') == (prior,)
    assert adapter.store.query_events(sample_id='S2') == (end,)


def test_distinct_business_operations_do_not_cross_link_samples(adapter, tmp_path):
    store = adapter.store
    def check(operation, expected):
        count = len(store.query_events())
        result = operation()
        events = store.query_events()[count:]
        assert len(events) == 2
        assert all(e.sample_ids == (expected,) for e in events)
        assert store.query_events(sample_id=expected) == events
        return result

    traces = covering_trace_table(frame('S1'))
    before_traces = traces.to_dataframe().copy(deep=True)
    check(lambda: adapter.clean(traces, batch_id='b-clean'), 'S1')
    path = write_xlsx(tmp_path / 'pair.xlsx',
        [['样品编号', 'Na (mg/L)', 'Cl (mg/L)', 'SO4 (mg/L)'], ['S2', 100, 90, 80]],
        sheet_name='地下水', extra_sheets={'修正后地下水': [
            ['样品编号', 'Na (mg/L)', 'Cl (mg/L)', 'SO4 (mg/L)'], ['S2', 100, 90, 80]]})
    from io_excel import read_workbook
    workbook = read_workbook(path)
    check(lambda: adapter.pair(workbook, sample_ids=('S2',)), 'S2')
    source = frame('S3')
    meq = convert_dataframe(source, UNITS, 'meq/L')
    cbe = check(lambda: adapter.compute_cbe(source, UNITS, meq,
        trace_table=covering_trace_table(source), detection_report=DetectionReport()), 'S3')
    assert cbe.cbe.loc['S3', 'cbe_pct'] == pytest.approx(-1.1786, abs=1e-4)
    check(lambda: adapter.quality_checks(frame('S4'), input_file_sha256=SHA,
        units_map=UNITS, water_types={'S4': 'groundwater'}), 'S4')
    quality = qc('S5')
    before_quality = quality.to_dict()
    check(lambda: adapter.diagnostics(quality), 'S5')
    assert quality.to_dict() == before_quality
    pd.testing.assert_frame_equal(traces.to_dataframe(), before_traces)
    assert store.verify_audit_chain().valid


def test_blocked_cbe_records_only_current_input_samples(adapter):
    prior = adapter.record('diagnostics_completed', sample_ids=('S1',))
    source = frame('S2')
    report = DetectionReport()
    report.add(ConfirmationItem(error_type='UNPARSEABLE_BDL', sample_id='S2',
        ion='Na', message='Unknown detection limit requires review'))
    before = report.to_dict()
    with pytest.raises(UnconfirmedIssueError):
        adapter.compute_cbe(source, UNITS, convert_dataframe(source, UNITS, 'meq/L'),
            trace_table=covering_trace_table(source), detection_report=report)
    start, end = adapter.store.query_events()[-2:]
    assert start.sample_ids == ('S2',) and end.sample_ids == ('S2',)
    assert end.event_type == 'cbe_computation_blocked'
    assert adapter.store.query_events(sample_id='S1') == (prior,)
    assert adapter.store.query_events(sample_id='S2') == (start, end)
    assert report.to_dict() == before


def test_import_mapping_trace_and_export_do_not_inherit_samples(adapter, tmp_path):
    prior = adapter.register_batch(batch_id='old', file_sha256=SHA, sample_ids=('S1',))
    path = write_xlsx(tmp_path / 'new.xlsx',
        [['样品编号', 'Na (mg/L)', 'Cl (mg/L)', 'SO4 (mg/L)'], ['S2', 100, 90, 80]],
        sheet_name='地下水')
    workbook = adapter.import_workbook(path)
    layout, _ = adapter.layout_and_mapping(workbook.sheets[0])
    traces = adapter.build_traces(workbook, workbook.sheets[0], layout)
    assert {r.sample_id for r in traces.records} == {'S2'}
    trace_end = adapter.store.query_events()[-1]
    assert trace_end.sample_ids == ('S2',)
    assert adapter.store.query_events(sample_id='S2') == (trace_end,)
    def export(p):
        p.write_text('metadata only', encoding='utf-8')
    adapter.export_result(export, tmp_path / 'result.txt')
    with pytest.raises(MissingExcelFileError):
        adapter.import_workbook(tmp_path / 'missing.xlsx')
    for event in adapter.store.query_events()[2:]:
        if event.event_id != trace_end.event_id:
            assert event.sample_ids == ()
    assert adapter.store.query_events(sample_id='S1') == (prior,)


def test_bdl_and_unit_confirmation_do_not_seed_later_events(adapter):
    prior = adapter.record('diagnostics_completed', sample_ids=('S1',))
    traces = covering_trace_table(frame('S2'))
    records = tuple(replace(r, raw_text='<检出限', parsed_value=None) for r in traces.records)
    cleaning = clean_records(TraceTable(records=records, file_sha256=SHA), batch_id='bdl')
    bdl_events = adapter.record_bdl(cleaning)
    assert len(bdl_events) == 2 and all(e.sample_ids == ('S2',) for e in bdl_events)
    confirmed = clean_records(covering_trace_table(frame('S3')), batch_id='units',
        unit_confirmed_values={'Na': 'mg/L'}, unit_confirmed_by={'Na': 'reviewer'})
    confirmations = adapter.record_cleaning_confirmations(confirmed)
    assert len(confirmations) == 1 and confirmations[0].sample_ids == ('S3',)
    following = adapter.record('diagnostics_completed', sample_ids=('S4',))
    assert following.sample_ids == ('S4',)
    assert adapter.store.query_events(sample_id='S1') == (prior,)
    assert adapter.store.query_events(sample_id='S2') == bdl_events
    assert adapter.store.query_events(sample_id='S3') == confirmations
    assert adapter.store.query_events(sample_id='S4') == (following,)


def test_duplicate_pairing_and_external_confirmations_are_event_local(adapter):
    prior = adapter.record('diagnostics_completed', sample_ids=('S1',))
    duplicate = DuplicateSampleError(sheet='Sheet', sample_id='S2', ion='Na',
        conflicting_cells=('B2', 'C2'), conflicting_trace_ids=('f:Sheet!B2', 'f:Sheet!C2'))
    resolution = DuplicateResolution(sample_id='S2', ion='Na',
        selected_trace_id='f:Sheet!B2', confirmed_by='reviewer')
    adapter.resolve_duplicates(TraceTable(records=(), duplicates=(duplicate,)), (resolution,))
    issue = PairingIssue('pair-1', 'FORMULA', 'Review required', True,
                         sheet='Raw', sample_id='S3', ion='Na')
    adapter.confirm_pairing_issue(PairingReport((), (), (), (issue,)), 'pair-1',
                                  confirmed_by='reviewer', rationale='Checked source')
    confirmation = ConfirmationItem(error_type='UNIT_MISSING', sample_id='S4',
        message='Externally confirmed', resolved=True, confirmed_by='reviewer', event_id='unit-1')
    external = adapter.record_external_confirmation(confirmation)
    for sample in ('S2', 'S3'):
        events = adapter.store.query_events(sample_id=sample)
        assert len(events) == 2
        assert [e.event_type for e in events] == ['manual_confirmation_started', 'manual_confirmation_recorded']
        assert all(e.sample_ids == (sample,) for e in events)
    assert external.sample_ids == ('S4',)
    assert adapter.store.query_events(sample_id='S1') == (prior,)
    assert adapter.store.query_events(sample_id='S4') == (external,)


def test_bdl_detail_batches_link_only_their_own_records(adapter):
    from test_audit_incremental import BDLRecord, Cleaning
    prior = adapter.record('diagnostics_completed', sample_ids=('previous',))
    records = tuple(BDLRecord(f'S{i:02d}', 'Na', ('表' * 1000) + f':Sheet!B{i}')
                    for i in range(40))
    summary, *children = adapter.record_bdl(Cleaning(records))
    assert len(children) > 1
    assert summary.sample_ids == tuple(sorted(r.sample_id for r in records))
    for child in children:
        expected = tuple(sorted({r['sample_id'] for r in child.details['records']}))
        assert child.sample_ids == expected and child.parent_event_id == summary.event_id
    for record in records:
        expected = (summary, *(e for e in children if record.sample_id in e.sample_ids))
        assert adapter.store.query_events(sample_id=record.sample_id) == expected
    following = adapter.record('diagnostics_completed', sample_ids=('next',))
    assert following.sample_ids == ('next',)
    assert adapter.store.query_events(sample_id='previous') == (prior,)
    assert adapter.store.query_events(sample_id='next') == (following,)


def test_payload_sample_index_queries_and_full_export_agree(adapter, tmp_path):
    e1 = adapter.record('diagnostics_completed', sample_ids=('S1',))
    e2 = adapter.record('quality_control_completed', sample_ids=('S2', 'S3'))
    e3 = adapter.record('report_exported')
    store = adapter.store
    events = store.query_events()
    with sqlite3.connect(store.path) as conn:
        payloads = dict(conn.execute('SELECT sequence,payload FROM events'))
        links = list(conn.execute('SELECT sequence,sample_id FROM event_samples ORDER BY sequence,sample_id'))
    assert links == [(e1.sequence, 'S1'), (e2.sequence, 'S2'), (e2.sequence, 'S3')]
    for event in events:
        assert json.loads(payloads[event.sequence])['sample_ids'] == list(event.sample_ids)
    assert store.query_events(sample_id='S1') == (e1,)
    assert store.query_events(sample_id='S2') == (e2,)
    assert store.query_events(sample_id='S3') == (e2,)
    assert e3.sample_ids == ()
    full = store.export_full_audit(tmp_path / 'full.jsonl')
    lines = [json.loads(line) for line in Path(full.path).read_text(encoding='utf-8').splitlines()]
    assert lines[0]['partial'] is False
    assert lines[1:] == [e.to_dict() for e in events]
    verified = verify_full_export(full.path)
    chain = store.verify_audit_chain()
    assert verified.valid and chain.valid
    assert verified.event_count == chain.event_count == len(events)
    assert verified.head_hash == chain.head_hash == e3.event_hash
    assert store.query_events() == events


@pytest.mark.parametrize('mutation', ['add', 'remove', 'reassign'])
def test_tampered_sample_index_cannot_hide_payload_disagreement(adapter, tmp_path, mutation):
    e1 = adapter.record('diagnostics_completed', sample_ids=('S1',))
    e2 = adapter.record('diagnostics_completed', sample_ids=('S2',))
    store = adapter.store
    with sqlite3.connect(store.path) as conn:
        before = list(conn.execute('SELECT sequence,payload,event_hash FROM events ORDER BY sequence'))
        if mutation == 'add':
            conn.execute('INSERT INTO event_samples VALUES(?,?)', (e2.sequence, 'S1'))
        elif mutation == 'remove':
            conn.execute('DELETE FROM event_samples WHERE sequence=?', (e1.sequence,))
        else:
            conn.execute('UPDATE event_samples SET sample_id=? WHERE sequence=?', ('S1', e2.sequence))
    chain = store.verify_audit_chain()
    assert not chain.valid and chain.error == 'Sample index differs from payload'
    for sample in ('S1', 'S2', 'absent'):
        with pytest.raises(AuditIntegrityError, match='Sample index differs from payload'):
            store.query_events(sample_id=sample)
    with pytest.raises(AuditIntegrityError):
        store.export_full_audit(tmp_path / 'invalid.jsonl')
    assert not (tmp_path / 'invalid.jsonl').exists()
    with sqlite3.connect(store.path) as conn:
        assert list(conn.execute('SELECT sequence,payload,event_hash FROM events ORDER BY sequence')) == before
