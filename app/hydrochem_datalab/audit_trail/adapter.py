"""Explicit audit wrappers over frozen interfaces; never resolve upstream issues."""
from __future__ import annotations

import hashlib
import dataclasses
import math
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

from .model import (
    AuditEvent, AuditValidationError, AuditCommitAfterSuccessError, AuditCommitAfterFailureError,
    canonical, digest,
)

_UNSET = object()


def _stable_value(value):
    """Convert business result objects to stable structured data, never repr()."""
    if value is None or type(value) in (str, int, bool): return value
    if type(value) is float: return value if math.isfinite(value) else None
    if isinstance(value, Mapping): return {str(k): _stable_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [_stable_value(v) for v in value]
    if dataclasses.is_dataclass(value):
        return {field.name: _stable_value(getattr(value, field.name))
                for field in dataclasses.fields(value)}
    if hasattr(value, 'to_dict'):
        try: return _stable_value(value.to_dict())
        except TypeError: pass
    if hasattr(value, 'tolist'): return _stable_value(value.tolist())
    if hasattr(value, 'item'):
        try: return _stable_value(value.item())
        except (TypeError, ValueError): pass
    raise AuditValidationError(f'No stable serialization for {type(value).__name__}')


def _object_id(value): return digest(canonical(_stable_value(value)))


def _sample_ids(value):
    found = set()
    for attr in ('records', 'issues', 'findings', 'differences', 'formula_flags'):
        for item in getattr(value, attr, ()) or ():
            sample = getattr(item, 'sample_id', None)
            if sample is not None and str(sample).strip(): found.add(str(sample))
    index = getattr(getattr(value, 'cbe', value), 'index', None)
    if index is not None: found.update(str(item) for item in index)
    return tuple(sorted(found))


class AuditAdapter:
    def __init__(self, store, audit_run_id, *, actor, project_id=None, batch_id=None):
        if not isinstance(actor, str) or not actor.strip():
            raise AuditValidationError('An explicit operator identifier is required')
        self.store, self.audit_run_id, self.actor = store, audit_run_id, actor
        self.project_id, self.batch_id = project_id, batch_id
        self.current_workbook_sha256 = None

    def record(self, event_type, *, status='success', parent_event_id=None, details=None, **fields):
        fields.setdefault('project_id', self.project_id)
        fields.setdefault('batch_id', self.batch_id)
        # Only this event's participants belong in the payload and sample index.
        # AuditEvent validates and normalizes them; no run history is inherited.
        fields['sample_ids'] = fields.get('sample_ids') or ()
        stored = self.store.append_event(AuditEvent(
            audit_run_id=self.audit_run_id, actor=self.actor, event_type=event_type,
            action=event_type, status=status, parent_event_id=parent_event_id,
            details=details or {}, **fields))
        return stored

    def operation(self, function, *, started_type, completed_type, metadata=None,
                  blocked_exceptions=(), failed_type='operation_failed', started_details=None,
                  failure_metadata=None, project_id=_UNSET, batch_id=_UNSET, sample_ids=()):
        """Invoke once, only after the start event commits; preserve both errors on double failure."""
        context = {'sample_ids': sample_ids}
        if project_id is not _UNSET: context['project_id'] = project_id
        if batch_id is not _UNSET: context['batch_id'] = batch_id
        start = self.record(started_type, status='started', details=started_details, **context)
        try:
            result = function()
        except Exception as business_error:
            try:
                blocked = isinstance(business_error, blocked_exceptions)
                fields = failure_metadata(business_error) if failure_metadata else {}
                fields = {**context, **fields}
                self.record('cbe_computation_blocked' if blocked else failed_type,
                            status='blocked' if blocked else 'failed', parent_event_id=start.event_id,
                            **fields,
                            # Exception messages may contain raw cells or private paths.
                            error={'category': type(business_error).__name__})
            except Exception as audit_error:
                raise AuditCommitAfterFailureError(business_error, audit_error) from audit_error
            raise
        try:
            fields = metadata(result) if metadata else {}
            fields = {**context, **fields}
            self.record(completed_type, parent_event_id=start.event_id, **fields)
        except Exception as audit_error:
            raise AuditCommitAfterSuccessError(audit_error) from audit_error
        return result

    def import_workbook(self, path):
        from io_excel import read_workbook
        workbook = self.operation(lambda: read_workbook(path), started_type='file_import_started',
            completed_type='file_imported', failed_type='file_import_failed', metadata=lambda w: {
                'input_hashes': {'workbook': w.sha256}, 'object_type': 'workbook',
                'object_id': w.sha256,
                'details': {'filename': w.filename, 'extension': w.extension, 'engine': w.engine,
                            'sheets': list(w.sheet_names), 'file_size': w.file_size}})
        self.current_workbook_sha256 = workbook.sha256
        return workbook

    def register_batch(self, *, batch_id, file_sha256, sample_ids=()):
        """Record a caller-supplied actual batch identity; do not invent a batch object."""
        if not batch_id or not str(batch_id).strip(): raise AuditValidationError('Batch identity required')
        event = self.record('data_batch_registered', batch_id=batch_id, sample_ids=sample_ids,
                            input_hashes={'workbook': file_sha256}, object_type='workbook',
                            object_id=file_sha256)
        self.batch_id = str(batch_id)
        return event

    def layout_and_mapping(self, sheet):
        from layout_detect import detect_layout
        from column_mapper import map_headers
        def perform():
            layout = detect_layout(sheet)
            if layout.layout_type != 'horizontal':
                raise AuditValidationError('First adapter supports explicit horizontal layouts only')
            header = layout.header_rows[-1]
            cols = range(1, sheet.max_column + 1)
            headers = [sheet.cell(header, c).value for c in cols]
            units = [sheet.cell(layout.unit_row, c).value for c in cols] if layout.unit_row else None
            return layout, map_headers(headers, units=units)
        return self.operation(perform, started_type='layout_mapping_started',
            completed_type='layout_mapping_completed', metadata=lambda pair: {
                'input_hashes': ({'workbook': self.current_workbook_sha256}
                                 if self.current_workbook_sha256 else {}),
                'object_type': 'layout_mapping', 'object_id': _object_id({
                    'sheet': sheet.name, 'layout': pair[0].__dict__, 'mapping': pair[1].items}),
                'details': {'sheet': sheet.name, 'workbook_object_id': self.current_workbook_sha256,
                            'layout_type': pair[0].layout_type,
                            'mapped_columns': len(pair[1].items)}})

    def build_traces(self, workbook, sheet, layout):
        from trace import build_traces
        def perform():
            ion_columns = {p['column']: ion for ion, p in layout.ion_positions.items() if 'column' in p}
            sample_col = layout.sample_positions[0]['column']
            samples = {row: sheet.cell(row, sample_col).raw_text.strip()
                       for row in range(layout.data_start_row, layout.data_end_row + 1)
                       if sheet.cell(row, sample_col) and sheet.cell(row, sample_col).raw_text.strip()}
            return build_traces(sheet, file_sha256=workbook.sha256, ion_columns=ion_columns,
                header_texts={c: str(sheet.cell(layout.header_rows[-1], c).value or '') for c in ion_columns},
                mapping_methods={c: layout.ion_positions[i]['mapping_method'] for c, i in ion_columns.items()},
                sample_ids=samples, unit_by_column={c: layout.units[i]['text'] for c, i in ion_columns.items()})
        return self.operation(perform, started_type='trace_build_started', completed_type='trace_build_completed',
            metadata=lambda t: {'input_hashes': {'workbook': workbook.sha256},
                                'object_type': 'trace_table', 'object_id': _object_id(t),
                                'sample_ids': _sample_ids(t),
                                'details': {'sheet': sheet.name, 'trace_count': len(t.records)}})

    def clean(self, traces, **kwargs):
        from core.cleaning import clean_records
        if kwargs.get('detection_report') is not None:
            raise AuditValidationError('Audit wrapper cannot write DetectionReport')
        result = self.operation(lambda: clean_records(traces, **kwargs), sample_ids=_sample_ids(traces),
            started_type='data_cleaning_started', completed_type='data_cleaning_completed',
            failed_type='data_cleaning_failed', metadata=lambda c: {
                'batch_id': c.batch_id, 'sample_ids': _sample_ids(c),
                'input_hashes': ({'workbook': traces.file_sha256}
                                 if getattr(traces, 'file_sha256', None) else {}),
                'object_type': 'cleaning_result', 'object_id': _object_id(c),
                'details': {'record_count': len(c.records),
                'issue_count': len(c.issues), 'bdl_count': c.bdl_count, 'bdl_method': c.bdl_method}})
        self.record_cleaning_confirmations(result)
        return result

    def record_bdl(self, cleaning_result):
        records = [r for r in cleaning_result.records if r.is_bdl]
        normalized = [{'sample_id': r.sample_id, 'ion': r.ion, 'trace_id': r.trace_id,
                       'value_type': r.value_type, 'is_bdl_replacement': r.is_bdl_replacement,
                       'detection_limit': r.detection_limit,
                       'bdl_replacement_value': r.bdl_replacement_value,
                       'effective_unit': r.effective_unit,
                       'requires_confirmation': r.requires_confirmation, 'issue_type': r.issue_type}
                      for r in records]
        samples = tuple(sorted({r['sample_id'] for r in normalized}))
        summary_id = str(uuid4())
        chunks, current = [], []
        for item in normalized:
            trial = current + [item]
            if len(canonical({'records': trial}).encode('utf-8')) > 48000:
                if not current:
                    raise AuditValidationError('A single BDL record exceeds the safe event detail size')
                chunks.append(current); current = [item]
            else:
                current = trial
        if current: chunks.append(current)
        batch_id = cleaning_result.batch_id or self.batch_id
        summary = AuditEvent(audit_run_id=self.audit_run_id, actor=self.actor,
            event_type='bdl_handling_recorded', action='BDL handling summary', status='success',
            event_id=summary_id, project_id=self.project_id, batch_id=batch_id, sample_ids=samples,
            input_hashes=({'workbook': self.current_workbook_sha256}
                          if self.current_workbook_sha256 else {}),
            object_type='cleaning_result', object_id=_object_id(cleaning_result),
            details={'bdl_method': cleaning_result.bdl_method, 'record_count': len(normalized),
                     'detail_event_count': len(chunks), 'summary': True})
        details = [AuditEvent(audit_run_id=self.audit_run_id, actor=self.actor,
            event_type='bdl_handling_recorded', action='BDL handling detail batch', status='success',
            project_id=self.project_id, batch_id=batch_id,
            sample_ids=tuple(sorted({r['sample_id'] for r in chunk})), object_type='bdl_detail_batch',
            object_id=f'{summary_id}:{index}', parent_event_id=summary_id,
            details={'summary_event_id': summary_id, 'record_batch_index': index, 'records': chunk})
            for index, chunk in enumerate(chunks, 1)]
        # The store commits the summary and all dynamically-sized detail batches atomically.
        stored = self.store.append_events((summary, *details))
        return stored

    def record_external_confirmation(self, confirmation):
        # Observe an existing confirmed upstream record, without resolving anything here.
        if not getattr(confirmation, 'resolved', False) or not getattr(confirmation, 'confirmed_by', ''):
            raise AuditValidationError('Only an externally completed confirmation may be recorded')
        return self.record('manual_confirmation_recorded', object_type='detection_issue',
            object_id=confirmation.event_id,
            sample_ids=(str(confirmation.sample_id),) if confirmation.sample_id else (), details={
                'prior_status': 'unresolved', 'result_status': 'confirmed',
                'confirmed_by': confirmation.confirmed_by,
                'trace_ids': list(confirmation.conflicting_trace_ids),
                'issue_type': confirmation.error_type})

    def resolve_duplicates(self, trace_table, resolutions, *, detection_report=None):
        """Observe the real TraceTable resolution without mutating a DetectionReport."""
        if detection_report is not None:
            raise AuditValidationError('The audit adapter never calls DetectionReport.mark_resolved')
        resolutions = tuple(resolutions)
        by_key = {(r.sample_id, r.ion): r for r in resolutions}
        duplicates = {(d.sample_id, d.ion): d for d in trace_table.duplicates}
        def metadata(result):
            rows = []
            for key, resolution in sorted(by_key.items()):
                duplicate = duplicates[key]
                rows.append({'sample_id': resolution.sample_id, 'ion': resolution.ion,
                    'prior_status': 'unresolved', 'result_status': 'confirmed',
                    'selected_trace_id': resolution.selected_trace_id,
                    'trace_ids': list(duplicate.conflicting_trace_ids),
                    'confirmed_by': resolution.confirmed_by, 'confirmed_at': resolution.confirmed_at})
            return {'object_type': 'trace_duplicate_resolution', 'object_id': _object_id(rows),
                'sample_ids': tuple(r['sample_id'] for r in rows),
                'details': {'confirmations': rows, 'resolved_trace_table_id': _object_id(result)}}
        return self.operation(lambda: trace_table.resolve_duplicates(resolutions, detection_report=None),
            sample_ids=tuple(sorted({r.sample_id for r in resolutions})),
            started_type='manual_confirmation_started', completed_type='manual_confirmation_recorded',
            metadata=metadata, failed_type='operation_failed',
            failure_metadata=lambda _: {'object_type': 'trace_duplicate_resolution',
                'object_id': _object_id([r.__dict__ for r in resolutions]),
                'sample_ids': tuple(sorted({r.sample_id for r in resolutions})),
                'details': {'confirmation_kind': 'duplicate_sample', 'result_status': 'failed'}},
            started_details={'confirmation_kind': 'duplicate_sample'})

    def confirm_pairing_issue(self, pairing_report, issue_id, *, confirmed_by, rationale, trace_ids=()):
        """Call the frozen pairing confirmation once; persist only its actual result."""
        issue = next((i for i in pairing_report.issues if i.issue_id == issue_id), None)
        if issue is None: raise AuditValidationError('Unknown pairing issue')
        if any(c.issue_id == issue_id for c in pairing_report.confirmations):
            raise AuditValidationError('Pairing issue is already confirmed')
        def metadata(item):
            return {'object_type': 'pairing_issue', 'object_id': issue_id,
                'sample_ids': (issue.sample_id,) if issue.sample_id else (),
                'details': {'prior_status': 'unresolved', 'result_status': 'confirmed',
                    'pairing_report_id': _object_id(pairing_report), 'issue_id': item.issue_id,
                    'confirmed_by': item.confirmed_by, 'confirmed_at': item.confirmed_at,
                    'trace_ids': list(item.trace_ids), 'rationale': item.rationale}}
        return self.operation(lambda: pairing_report.confirm(issue_id, confirmed_by=confirmed_by,
            rationale=rationale, trace_ids=tuple(trace_ids)),
            sample_ids=(issue.sample_id,) if issue.sample_id else (),
            started_type='manual_confirmation_started', completed_type='manual_confirmation_recorded',
            metadata=metadata, failed_type='operation_failed',
            failure_metadata=lambda _: {'object_type': 'pairing_issue', 'object_id': issue_id,
                'sample_ids': (issue.sample_id,) if issue.sample_id else (),
                'details': {'confirmation_kind': 'pairing', 'issue_id': issue_id,
                            'prior_status': 'unresolved', 'result_status': 'failed'}},
            started_details={'confirmation_kind': 'pairing', 'issue_id': issue_id})

    def record_cleaning_confirmations(self, cleaning_result):
        """Record explicit unit confirmations already present in CleaningResult."""
        events = []
        for row in cleaning_result.records:
            if not row.unit_confirmed_value or not row.unit_confirmed_by: continue
            events.append(AuditEvent(audit_run_id=self.audit_run_id, actor=self.actor,
                event_type='manual_confirmation_recorded', action='cleaning unit confirmation observed',
                status='success', project_id=self.project_id,
                batch_id=getattr(row, 'batch_id', None) or self.batch_id,
                sample_ids=(row.sample_id,), object_type='cleaning_unit_confirmation',
                object_id=row.trace_id, details={'prior_status': 'unconfirmed_or_unset',
                    'result_status': 'confirmed', 'trace_id': row.trace_id, 'ion': row.ion,
                    'unit': row.unit_confirmed_value, 'confirmed_by': row.unit_confirmed_by,
                    'confirmed_at': row.unit_confirmed_at}))
        if not events: return ()
        try:
            stored = self.store.append_events(events)
            return stored
        except Exception as audit_error: raise AuditCommitAfterSuccessError(audit_error) from audit_error

    def pair(self, workbook, *, sample_ids=None):
        from formula_pairing import pair_workbook_sheets
        return self.operation(lambda: pair_workbook_sheets(workbook),
            sample_ids=tuple(sample_ids or ()),
            started_type='data_pairing_started', completed_type='data_pairing_completed',
            metadata=lambda p: {'input_hashes': {'workbook': workbook.sha256},
                'object_type': 'pairing_report', 'object_id': _object_id(p),
                'sample_ids': tuple(sorted(set(sample_ids or ()) | set(_sample_ids(p)))), 'details': {
                'difference_count': len(p.differences), 'issue_count': len(p.issues),
                'formula_count': len(p.formula_flags), 'unresolved_count': len(p.unresolved_issues)}})

    def compute_cbe(self, source, units, meq, *, trace_table, detection_report, **kwargs):
        from core.consistency import (compute_cbe_verified, UnconfirmedIssueError,
                                      TraceCoverageError, MissingContextError)
        return self.operation(lambda: compute_cbe_verified(source, units, meq, trace_table=trace_table,
            detection_report=detection_report, **kwargs), started_type='cbe_computation_started',
            sample_ids=_sample_ids(source),
            completed_type='cbe_computation_completed',
            blocked_exceptions=(UnconfirmedIssueError, TraceCoverageError, MissingContextError),
            metadata=lambda r: {'sample_ids': tuple(str(x) for x in r.cbe.index),
                                'input_hashes': ({'workbook': trace_table.file_sha256}
                                                 if getattr(trace_table, 'file_sha256', None) else {}),
                                'object_type': 'cbe_result', 'object_id': _object_id(r),
                                'details': {'sample_count': len(r.cbe),
                                            'statuses': [str(x) for x in r.cbe['status']]}})

    def quality_checks(self, data, *, sample_ids=None, **kwargs):
        from core.quality_control import run_quality_checks
        return self.operation(lambda: run_quality_checks(data, **kwargs),
            sample_ids=tuple(sorted(set(sample_ids or ()) | set(_sample_ids(data)))),
            started_type='quality_control_started', completed_type='quality_control_completed',
            metadata=lambda q: {'quality_report_run_id': q.run_id,
                'sample_ids': tuple(sorted(set(sample_ids or ()) | set(_sample_ids(q)) | set(_sample_ids(data)))),
                'object_type': 'quality_report', 'object_id': q.run_id,
                'input_hashes': {'workbook': kwargs['input_file_sha256']},
                'rule_versions': {f.rule_id: f.rule_version for f in q.findings},
                'details': {'finding_count': len(q.findings)}})

    def diagnostics(self, quality_report, *, sample_ids=None):
        from core.diagnostics import run_diagnostics
        return self.operation(lambda: run_diagnostics(quality_report),
            sample_ids=tuple(sorted(set(sample_ids or ()) | set(_sample_ids(quality_report)))),
            started_type='diagnostics_started', completed_type='diagnostics_completed',
            metadata=lambda d: {'quality_report_run_id': quality_report.run_id,
                'input_hashes': {'workbook': quality_report.input_file_sha256},
                'diagnostic_report_run_id': d.run_id,
                'sample_ids': tuple(sorted(set(sample_ids or ()) | set(_sample_ids(d)) |
                                           set(_sample_ids(quality_report)))),
                'object_type': 'diagnostic_report', 'object_id': d.run_id,
                'details': {'finding_count': len(d.findings)}})

    def export_result(self, exporter, path):
        """Wrap an explicitly supplied real exporter; this module invents no report format."""
        path = Path(path)
        return self.operation(lambda: exporter(path), started_type='report_export_started',
            completed_type='report_exported', metadata=lambda _: {
                'output_hashes': {'export': hashlib.sha256(path.read_bytes()).hexdigest()},
                'object_type': 'export_file',
                'object_id': hashlib.sha256(path.read_bytes()).hexdigest(),
                'details': {'filename': path.name}})
