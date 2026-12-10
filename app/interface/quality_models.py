"""Batch4 application schemas; frozen scientific objects are not extended."""
from dataclasses import dataclass

SCHEMA = 1
VERSION = 'stage4-batch4-quality-0.1.0'
POLICY_VERSION = 'evidence-eligibility-v1'
MAD_NOTICE = '不可评估：缺少已确认的水体类型。'
DIAGNOSTIC_NOTICE = '排查线索，非原因结论。'
PURPOSES = ('correction_proof', 'source_nature_proof', 'marker_interpretation', 'detection_limit')
ROLES = ('unknown', 'independent_measurement', 'nonindependent_derived')
SEMANTIC_PATHS = ('hydrochem_datalab/core/quality_control.py',
    'hydrochem_datalab/core/quality_control_rules.py', 'hydrochem_datalab/core/diagnostics.py',
    'interface/ui_external_inputs.py', 'interface/ui_approved_calculation.py',
    'interface/quality_models.py', 'interface/quality_codecs.py', 'interface/quality_context.py',
    'interface/quality_dependencies.py', 'interface/repository_quality.py', 'interface/quality_service.py')
POLICY_PATHS = tuple(p for p in SEMANTIC_PATHS if not p.startswith('hydrochem_datalab/'))


def empty_quality():
    return {'schema': SCHEMA, 'profiles': {}, 'profile_id': None, 'artifacts': {},
            'current': {}, 'commands': {}, 'evidence_verifications': {}}


@dataclass(frozen=True)
class QCInputContext:
    metadata: dict
    data: object
    units: dict
    traces: object
    cleaning: object
    detection: object
    pairing: object = None
    cbe: object = None
