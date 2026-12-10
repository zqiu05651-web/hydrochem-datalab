import ast
import hashlib
import json
from pathlib import Path
from tests.test_baseline_stage4 import boundary_errors

ROOT=Path(__file__).resolve().parents[1]

def test_batch2_independent_registration_and_all_original_hashes():
    b=json.loads((ROOT/'BASELINE_STAGE4_BATCH2.json').read_text(encoding='utf-8'))
    assert b['stage']=='stage4_batch2'
    assert b['delivery_target']=='Python 3.14.x'
    assert b['formal_acceptance_record'] is None
    assert b['implementation_status'] in ('implementation_in_progress','implementation_complete_pending_review')
    for name,sha in b['files'].items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest().upper()==sha,name
    assert not set(b['files'])&set(b['original_project_files'])
    for name,sha in b['original_project_files'].items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest().upper()==sha,name

def test_new_entry_and_page_service_boundaries_and_no_formula_execution():
    for path in (ROOT/'application').glob('*.py'):
        assert not boundary_errors(path.read_text(encoding='utf-8')),path.name
    for path in [ROOT/'app_stage4_batch2.py',*(ROOT/'pages').rglob('*.py')]:
        assert not boundary_errors(path.read_text(encoding='utf-8'),ui=True),path.name
    source=(ROOT/'application/preparation_service.py').read_text(encoding='utf-8')
    tree=ast.parse(source)
    assert not any(isinstance(n,ast.Name) and n.id=='compute_cbe_verified' for n in ast.walk(tree))

def test_independent_launcher_skips_email_without_editing_user_config():
    source=(ROOT/'run_stage4_batch2.bat').read_text(encoding='utf-8')
    assert '--server.showEmailPrompt false' in source and '127.0.0.1' in source
    assert 'credentials.toml' not in source
