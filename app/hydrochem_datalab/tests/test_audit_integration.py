from dataclasses import replace
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from audit_trail import (
    AuditStore, AuditWriteError, AuditValidationError, AuditCommitAfterSuccessError,
    AuditCommitAfterFailureError, verify_full_export,
)
from audit_trail.adapter import AuditAdapter
from core.cleaning import clean_records
from core.consistency import compute_cbe_verified, UnconfirmedIssueError
from core.units import convert_dataframe
from detection_report import DetectionReport, ConfirmationItem
from trace import TraceTable

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/'tests/fixtures/sample_hydrochem.xlsx'
IONS = ('Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F')


@pytest.fixture
def adapter(tmp_path):
    store = AuditStore(tmp_path/'audit.sqlite')
    run = store.start_run(actor='test-operator')
    return AuditAdapter(store, run, actor='test-operator')


@pytest.mark.parametrize('business_fails,audit_fails', [(False,False),(False,True),(True,False),(True,True)])
def test_operation_exception_semantics(adapter, monkeypatch, business_fails, audit_fails):
    business_error = RuntimeError('original business failure')
    audit_error = AuditWriteError('injected completion failure')
    business = Mock(side_effect=business_error) if business_fails else Mock(return_value='real-result')
    record = adapter.record
    def write(kind, **kwargs):
        if kind != 'data_cleaning_started' and audit_fails: raise audit_error
        return record(kind, **kwargs)
    monkeypatch.setattr(adapter, 'record', write)
    call = lambda: adapter.operation(business, started_type='data_cleaning_started',
                                     completed_type='data_cleaning_completed')
    if business_fails and audit_fails:
        with pytest.raises(AuditCommitAfterFailureError) as caught: call()
        assert caught.value.business_error is business_error
        assert caught.value.audit_error is audit_error and caught.value.__cause__ is audit_error
    elif business_fails:
        with pytest.raises(RuntimeError) as caught: call()
        assert caught.value is business_error
        assert adapter.store.query_events()[-1].event_type == 'operation_failed'
    elif audit_fails:
        with pytest.raises(AuditCommitAfterSuccessError) as caught: call()
        assert caught.value.audit_error is audit_error and caught.value.__cause__ is audit_error
    else:
        assert call() == 'real-result'
        assert adapter.store.query_events()[-1].event_type == 'data_cleaning_completed'
    business.assert_called_once_with()


def test_operation_start_failure_never_calls_business(adapter, monkeypatch):
    business = Mock()
    def fail(*args, **kwargs): raise AuditWriteError('start failed')
    monkeypatch.setattr(adapter, 'record', fail)
    with pytest.raises(AuditWriteError):
        adapter.operation(business, started_type='data_cleaning_started', completed_type='data_cleaning_completed')
    business.assert_not_called()


def test_external_confirmation_records_truth_without_mutation(adapter):
    unresolved = ConfirmationItem(error_type='UNPARSEABLE_BDL', message='needs review')
    with pytest.raises(AuditValidationError): adapter.record_external_confirmation(unresolved)
    # Synthetic external snapshot, not a call that resolves a business issue.
    confirmed = replace(unresolved, resolved=True, confirmed_by='external-reviewer', event_id='issue-1')
    before = confirmed.to_dict()
    e = adapter.record_external_confirmation(confirmed)
    assert e.details['confirmed_by'] == 'external-reviewer'
    assert confirmed.to_dict() == before and not unresolved.resolved


def _source(cleaning, traces, sample):
    records = [r for r in cleaning.records if r.sample_id == sample and r.ion in IONS]
    assert len(records) == len(IONS)
    values = {r.ion: r.analysis_value for r in records}
    units = {r.ion: r.effective_unit for r in records}
    source = pd.DataFrame([values], index=[sample])
    meq = convert_dataframe(source, units, 'meq/L')
    selected = TraceTable(records=tuple(r for r in traces.records if r.sample_id == sample and r.ion in IONS),
                          file_sha256=traces.file_sha256)
    return source, units, meq, selected


@pytest.mark.parametrize('sheet_name,sample,expected_blocked', [
    ('地下水','D001',True), ('修正后地下水','D01',True), ('地下水','D01',False)])
def test_real_excel_end_to_end(adapter, tmp_path, sheet_name, sample, expected_blocked):
    before_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    workbook = adapter.import_workbook(FIXTURE)
    assert workbook.sha256.lower() == before_sha
    assert workbook.sheet_names == ('地下水','修正后地下水','地表水','修正后地表水')
    workbook_before = workbook.to_dict()
    adapter.register_batch(batch_id='fixture-batch', file_sha256=workbook.sha256, sample_ids=[sample])
    sheet = workbook.sheet(sheet_name)
    layout, mapping = adapter.layout_and_mapping(sheet)
    traces = adapter.build_traces(workbook, sheet, layout)
    trace_before = traces.to_dataframe().copy(deep=True)
    cleaning = adapter.clean(traces, mapping_report=mapping, batch_id='fixture-batch')
    cleaning_before = cleaning.to_dataframe().copy(deep=True)
    adapter.record_bdl(cleaning)
    pairing = adapter.pair(workbook); pairing_before = pairing.to_dict()
    source, units, meq, selected = _source(cleaning, traces, sample)
    source_before, meq_before = source.copy(deep=True), meq.copy(deep=True)
    report = DetectionReport()
    # Existing external business preparation, outside the audit layer; register real issues.
    for issue in cleaning.issues:
        if issue.sample_id == sample and issue.ion in IONS: report.add(issue)
    if sheet_name.startswith('修正后'):
        for issue in pairing.issues:
            if issue.sample_id == sample and issue.sheet == sheet_name:
                report.add(ConfirmationItem(error_type=issue.code, message=issue.message,
                    sheet=issue.sheet, sample_id=issue.sample_id, ion=issue.ion,
                    conflicting_trace_ids=issue.trace_ids))
    detection_before = report.to_dict()
    baseline_result = None
    if expected_blocked:
        with pytest.raises(UnconfirmedIssueError) as baseline:
            compute_cbe_verified(source, units, meq, trace_table=selected, detection_report=report)
        with pytest.raises(UnconfirmedIssueError) as audited:
            adapter.compute_cbe(source, units, meq, trace_table=selected, detection_report=report)
        assert str(audited.value) == str(baseline.value)
    else:
        baseline_result = compute_cbe_verified(source, units, meq, trace_table=selected, detection_report=report)
        audited_result = adapter.compute_cbe(source, units, meq, trace_table=selected, detection_report=report)
        pd.testing.assert_frame_equal(audited_result.cbe, baseline_result.cbe)
        assert audited_result.cbe.loc[sample,'cbe_pct'] == pytest.approx(-1.1786, abs=1e-4)
    qc = adapter.quality_checks(source, input_file_sha256=workbook.sha256, units_map=units,
        water_types={sample:'groundwater'}, cleaning_result=cleaning, trace_table=selected,
        detection_report=report, pairing_report=pairing, cbe_result=baseline_result)
    qc_before = qc.to_dict(); qc_id = qc.run_id
    diag = adapter.diagnostics(qc); diag_before = diag.to_dict(); diag_id = diag.run_id
    assert diag.source_quality_run_id == qc_id
    assert qc.run_id == qc_id and diag.run_id == diag_id
    if expected_blocked:
        with pytest.raises(UnconfirmedIssueError):
            compute_cbe_verified(source, units, meq, trace_table=selected, detection_report=report)
    else:
        after = compute_cbe_verified(source, units, meq, trace_table=selected, detection_report=report)
        pd.testing.assert_frame_equal(after.cbe, baseline_result.cbe)
    adapter.store.end_run(adapter.audit_run_id, status='blocked' if expected_blocked else 'success')
    events = adapter.store.query_events(audit_run_id=adapter.audit_run_id)
    kinds = [e.event_type for e in events]
    for required in ['run_started','file_imported','data_cleaning_started','data_cleaning_completed',
                     'quality_control_completed','diagnostics_completed','run_completed']:
        assert required in kinds
    cbe_type = 'cbe_computation_blocked' if expected_blocked else 'cbe_computation_completed'
    assert cbe_type in kinds and kinds[0] == 'run_started' and kinds[-1] == 'run_completed'
    assert kinds.index('file_imported') < kinds.index('data_cleaning_completed') < kinds.index(cbe_type) < kinds.index('quality_control_completed') < kinds.index('diagnostics_completed')
    imported = next(e for e in events if e.event_type == 'file_imported')
    assert imported.details['sheets'] == workbook.sheet_names and imported.details['engine'] == workbook.engine
    assert imported.details['filename'] == FIXTURE.name
    assert imported.input_hashes['workbook'] == before_sha
    by_id = {e.event_id:e for e in events}
    for e in events:
        assert e.audit_run_id == adapter.audit_run_id
        assert not e.parent_event_id or by_id[e.parent_event_id].sequence < e.sequence
        if e.event_type == 'quality_control_completed': assert e.quality_report_run_id == qc_id
        if e.event_type == 'diagnostics_completed': assert e.diagnostic_report_run_id == diag_id
        assert 'raw_text' not in json.dumps(e.to_dict(), ensure_ascii=False)
    full = adapter.store.export_full_audit(tmp_path/'full.jsonl')
    exported = [json.loads(x) for x in Path(full.path).read_text(encoding='utf-8').splitlines()[1:]]
    assert exported == [e.to_dict() for e in events]
    assert verify_full_export(full.path).head_hash == events[-1].event_hash
    part = adapter.store.export_audit_excerpt(tmp_path/'partial.jsonl', filters={'event_type':cbe_type})
    assert part.partial and not part.full_chain_verified and part.event_count == 1
    cp_path = tmp_path/'checkpoint.json'
    cp = adapter.store.create_checkpoint(cp_path, full_export_path=full.path)
    assert adapter.store.read_checkpoint(cp_path) == cp
    assert adapter.store.verify_checkpoint(cp_path).status == 'matched'
    assert cp.event_count == len(events) and cp.head_hash == events[-1].event_hash
    assert workbook.to_dict() == workbook_before and report.to_dict() == detection_before
    assert pairing.to_dict() == pairing_before and qc.to_dict() == qc_before and diag.to_dict() == diag_before
    for actual, expected in [(source,source_before),(meq,meq_before),(traces.to_dataframe(),trace_before),
                             (cleaning.to_dataframe(),cleaning_before)]: pd.testing.assert_frame_equal(actual, expected)
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == before_sha


def test_real_import_failure_and_export(adapter, tmp_path):
    with pytest.raises(Exception): adapter.import_workbook(tmp_path/'absent.xlsx')
    e = adapter.store.query_events()[-1]
    assert e.event_type == 'file_import_failed' and e.status == 'failed'
    path = tmp_path/'actual.txt'
    def export(p): p.write_text('derived metadata only',encoding='utf-8'); return p
    assert adapter.export_result(export, path) == path
    assert adapter.store.query_events()[-1].output_hashes['export'] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_clean_wrapper_rejects_detection_mutation(adapter):
    with pytest.raises(AuditValidationError): adapter.clean(None, detection_report=DetectionReport())
