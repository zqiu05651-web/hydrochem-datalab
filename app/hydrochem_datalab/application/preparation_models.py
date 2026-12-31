"""Batch 2 application-only values; no changes to frozen public models."""
from dataclasses import dataclass
from datetime import datetime, timezone

VERSION = 'stage4-batch2-preparation-0.1.0'
SCHEMA = 1
POLICY = 'application_missing_nd_policy_v1'
REVIEW_STATES = ('unreviewed', 'provisional', 'user_confirmed')
BASES = ('original_detection_record', 'laboratory_statement', 'user_formal_review', 'temporary_inference')
DETECTION_STATES = ('detected_quantified', 'detected_below_quantification',
    'nondetect_limit_known', 'nondetect_limit_unknown', 'missing', 'invalid_result',
    'not_applicable', 'marker_unresolved')
# B2: reporting_basis 与 metric/unit/source_nature 并列为列的一等属性。
AXES = ('metric', 'unit', 'source_nature', 'reporting_basis')
FUTURE = ('pairing', 'cbe', 'qc', 'diagnostics')

def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')

@dataclass(frozen=True)
class ReviewRecord:
    review_id: str
    target_ref: dict
    review_state: str
    basis_type: str
    actor: str
    recorded_at: str
    reason: str
    evidence_refs: tuple
    decision: object
    input_fingerprint: str
    supersedes_review_id: str | None = None

@dataclass(frozen=True)
class CleaningArtifact:
    result: object
    report: object
    policy_decisions: tuple
    detection_states: tuple
