"""Actual producer/consumer integration, fresh projects and independent audit chains."""
import copy

import pytest

from application.calculation_codecs import load_verified
from application.calculation_reference_view import ReferenceCalculationService
from application.errors import StaleRevisionError, PublicationError
from application.storage import file_sha256
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import command, review, calculate, current, GOLD
from tests.test_stage4_non_ion_references import make_reference_project, view_for


def test_full_chain_formal_inputs_cbe_trace_audit_reopen_and_idempotency(runtime):
    svc, bid, raw = make_reference_project(runtime)
    sha = file_sha256(raw)
    preview = svc.preview_calculation_inputs(bid, expected_revision=svc.get_project_view().revision_id)
    assert preview['ready'] and set(preview['source']['columns']) == set(preview['units'])
    assert not set(preview['units']) & {'TDS', 'pH', 'EC', 'TEMP'}
    saved = calculate(svc, bid)
    assert saved.outcome == 'published' and current(svc, bid)['status'] == 'completed'
    explanation = svc.get_cbe_explanation(bid, saved.object_id, 'A', revision_id=saved.revision_id)
    assert explanation['trace_attached'] and len(explanation['input_provenance']) == 9
    assert all(p['file_sha256'] == sha for p in explanation['input_provenance'])
    events = svc.query_audit()
    assert {'file_import_started', 'data_batch_registered',
            'manual_confirmation_recorded', 'trace_build_completed', 'data_cleaning_completed',
            'cbe_computation_completed'} <= {e['event_type'] for e in events}
    assert all(e['project_id'] == svc.get_project_view().project_id for e in events)
    assert all(e['batch_id'] in (None, bid) for e in events)
    reopened = ReferenceCalculationService.open_project(svc.repository.root, actor='独立测试者')
    assert reopened.get_project_view().writes_allowed
    assert current(reopened, bid)['object_id'] == saved.object_id
    assert len(view_for(reopened, bid)['records']) == 8
    assert calculate(reopened, bid).reused and reopened.query_audit() == events
    assert file_sha256(raw) == sha


def test_change_only_reference_values_keeps_meq_and_cbe_science_identical(runtime):
    one, bid1, _ = make_reference_project(runtime, rows=[['A', *GOLD, 700, 7, 900, 10]])
    two, bid2, _ = make_reference_project(runtime, rows=[['A', *GOLD, 9000, 12, 1, -50]])
    p1 = one.preview_calculation_inputs(bid1, expected_revision=one.get_project_view().revision_id)
    p2 = two.preview_calculation_inputs(bid2, expected_revision=two.get_project_view().revision_id)
    assert p1['source'] == p2['source'] and p1['meq'] == p2['meq'] and p1['units'] == p2['units']
    calculate(one, bid1); calculate(two, bid2)
    a = load_verified(current(one, bid1)['value']); b = load_verified(current(two, bid2)['value'])
    assert a.cbe['cbe_pct'].equals(b.cbe['cbe_pct'])
    assert a.cbe['status'].equals(b.cbe['status'])
    assert view_for(one, bid1)['records'][0]['original_value'] != view_for(two, bid2)['records'][0]['original_value']


def test_non_ion_unit_change_invalidates_old_cbe_then_restores_with_current_inputs(runtime):
    svc, bid, _ = make_reference_project(runtime)
    old = calculate(svc, bid).object_id
    svc.confirm_unit(bid, {'column': 13, 'unit': 'mS/cm'}, review(), command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert current(svc, bid)['status'] == 'invalidated'
    with pytest.raises(Exception, match='失效'):
        svc.get_cbe_explanation(bid, old, 'A', revision_id=svc.get_project_view().revision_id)
    svc.run_cleaning(bid, {'method': 1}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert calculate(svc, bid).outcome == 'published'
    assert next(r for r in view_for(svc, bid)['records'] if r['metric'] == 'EC')['effective_unit'] == 'mS/cm'


def test_two_independent_sessions_reject_stale_mapping_without_audit_or_overwrite(runtime):
    a, bid, _ = make_reference_project(runtime)
    b = ReferenceCalculationService.open_project(a.repository.root, actor='标签B')
    v1 = a.get_project_view().revision_id
    b.confirm_unit(bid, {'column': 13, 'unit': 'mS/cm'}, review(), command_id=command(), expected_revision=v1)
    v2 = b.get_project_view().revision_id; events = b.query_audit()
    with pytest.raises(StaleRevisionError):
        a.confirm_unit(bid, {'column': 13, 'unit': 'µS/cm'}, review(), command_id=command(), expected_revision=v1)
    assert a.get_project_view().revision_id == v2 and a.query_audit() == events
    assert next(r for r in view_for(a, bid)['records'] if r['metric'] == 'EC')['effective_unit'] == 'mS/cm'


def test_provisional_stays_blocked_and_reference_originals_are_still_visible(runtime):
    svc, bid, _ = make_reference_project(runtime, formal=False)
    result = calculate(svc, bid)
    assert result.outcome == 'blocked' and current(svc, bid)['value'] is None
    assert len(view_for(svc, bid)['records']) == 8
    assert all(r['unit_review_state'] == 'provisional' and r['effective_unit'] is None for r in view_for(svc, bid)['records'])
    assert svc.query_audit()[-1]['status'] == 'blocked'


def test_failing_audit_does_not_publish_candidate_or_claim_saved(runtime, monkeypatch):
    from audit_trail.adapter import AuditAdapter
    svc, bid, _ = make_reference_project(runtime)
    before = (svc.repository.root / 'current.json').read_bytes()
    original = AuditAdapter.record
    def failing(self, event_type, *args, **kwargs):
        if event_type == 'manual_confirmation_recorded':
            raise OSError('独立故障注入：审计失败')
        return original(self, event_type, *args, **kwargs)
    monkeypatch.setattr(AuditAdapter, 'record', failing)
    with pytest.raises(PublicationError):
        svc.confirm_unit(bid, {'column': 13, 'unit': 'mS/cm'}, review(), command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert (svc.repository.root / 'current.json').read_bytes() == before
    assert not ReferenceCalculationService.open_project(svc.repository.root, actor='复核者').get_project_view().writes_allowed


def test_pairing_corrected_chain_uses_real_predecessor_outputs(runtime):
    from tests.test_stage4_calculation_pairing import paired_project
    svc0, bids = paired_project(runtime)
    svc = ReferenceCalculationService.open_project(svc0.repository.root, actor='独立测试者')
    bid = bids[1]
    svc.run_pairing(bid, {'peer_batch_ids': [bids[0]], 'tolerance': .01}, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert current(svc, bid, 'pairing')['status'] == 'completed'
    assert calculate(svc, bid, {'branch': 'corrected'}).outcome == 'published'
    assert svc.get_cbe_explanation(bid, current(svc, bid)['object_id'], 'A', revision_id=svc.get_project_view().revision_id)['trace_attached']
