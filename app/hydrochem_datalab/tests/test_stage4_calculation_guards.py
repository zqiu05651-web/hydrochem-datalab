import hashlib
import json
from pathlib import Path
from tests.test_baseline_stage4 import boundary_errors

ROOT=Path(__file__).resolve().parents[1]


def test_batch3_independent_registration_and_preserved_old_files():
    b=json.loads((ROOT/'BASELINE_STAGE4_BATCH3.json').read_text(encoding='utf-8'))
    assert b['formal_acceptance_record'] is None
    assert b['implementation_status']=='implementation_complete_pending_review'
    assert b['delivery_target']=='Python 3.14.x' and b['actual_python']=='3.14.6'
    assert set(b['files'])==set(b['production_files'])|set(b['test_files'])|set(b['documentation_files'])
    for name,h in {**b['files'],**b['preserved_files']}.items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest().upper()==h,name


def test_ui_and_application_boundaries_and_no_duplicate_scientific_implementation():
    for p in (ROOT/'application').glob('calculation_*.py'):
        assert not boundary_errors(p.read_text(encoding='utf-8')),p.name
    assert not boundary_errors((ROOT/'application/repository_calculation.py').read_text(encoding='utf-8'))
    for p in [ROOT/'app_stage4_batch3.py',ROOT/'pages/3_配对与CBE.py']:
        assert not boundary_errors(p.read_text(encoding='utf-8'),ui=True),p.name
    s=(ROOT/'application/calculation_service.py').read_text(encoding='utf-8')
    assert 'compute_cbe_verified(' in s
    assert 'trace_table=inputs.trace_table' in s and 'detection_report=inputs.detection_report' in s


def test_baseline_repair_history_is_retained_and_acceptance_not_elevated():
    b=json.loads((ROOT/'BASELINE_STAGE4_BATCH2.json').read_text(encoding='utf-8'))
    assert b['formal_acceptance_record'] is None
    revision=b['revision_history'][-1]
    assert revision['revision']=='2026-11-27-isolated-ui-repair-registration'
    assert len(revision['scope'])==2 and not revision['formal_acceptance_changed']
    assert '939' in revision['historical_full_suite']


def test_launcher_uses_loopback_and_suppresses_first_run_email():
    s=(ROOT/'run_stage4_batch3.bat').read_text(encoding='utf-8')
    assert '127.0.0.1' in s and '--server.showEmailPrompt false' in s
    assert 'credentials.toml' not in s and 'app_stage4_batch3.py' in s
