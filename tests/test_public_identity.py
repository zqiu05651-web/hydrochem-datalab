import hashlib
import json
from pathlib import Path

from application.repository import software_identity
import quality_dependencies as qc
from batch5 import export_dependencies as export

BACKEND = Path(__file__).resolve().parents[1] / 'app' / 'hydrochem_datalab'


def test_complete_public_baseline():
    baseline = json.loads((BACKEND / 'BASELINE_PUBLIC_15.json').read_text('utf8'))['files']
    production = {f.relative_to(BACKEND).as_posix() for f in BACKEND.rglob('*.py')
                  if 'tests' not in f.relative_to(BACKEND).parts}
    assert {'core/__init__.py', 'scripts/check_phase1.py'} <= production
    assert set(baseline) == production | {'requirements-stage4-batch1.lock.txt'}
    for name, expected in baseline.items():
        assert hashlib.sha256((BACKEND / name).read_bytes()).hexdigest() == expected, name


def test_public_combination():
    quality, bundle = qc.semantic_identity(), export.semantic_identity()
    assert qc.acceptance_status()['status'] == export.acceptance_status()['status'] == 'accepted'
    assert dict(running_software_identity=software_identity(),
                backend_identity=bundle['backend_identity'],
                qc_extension_identity=quality['extension_identity'],
                qc_policy_fingerprint=quality['policy_fingerprint'],
                batch5_extension_identity=bundle['extension_identity']) == EXPECTED


EXPECTED = {
    "running_software_identity": "b86b25e1802b08cf28cdb513724761d6c8fb2af326a128b5f90f5f4e6220236a",
    "backend_identity": "a72ed6937491bdc981bbef32cc61d69a2911d33e2b4097bda08af7ba138ea411",
    "qc_extension_identity": "1e9b54a62edda9c041f71bc12971e54b6cd325706c7f55067ef19da0c0e76af6",
    "qc_policy_fingerprint": "730531aa9d107e3266a3ba3cafe3606ca7822f96f19db77f9bb0dc3d6cba9448",
    "batch5_extension_identity": "374a3852f62e29b835d3e714f0dd12a6239d3ee766bc9648ed59abf73e943e78"
}
