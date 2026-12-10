"""A separate additive baseline; historical guards remain unchanged."""
import ast
import hashlib
import json
from pathlib import Path

from tests.test_baseline_stage4 import boundary_errors

ROOT=Path(__file__).resolve().parents[1]
EXPECTED={'application/bulk_preparation.py','app_stage4_batch3_bulk.py','run_stage4_batch3_bulk.bat',
          'pages/6_批量输入准备.py','tests/test_stage4_bulk_preparation.py','tests/test_stage4_bulk_ui.py',
          'tests/test_stage4_bulk_guards.py','docs/STAGE4_BULK_PREPARATION.md','BASELINE_STAGE4_BULK_UI.json'}


def test_additive_scope_and_all_171_old_files_remain_identical():
    baseline=json.loads((ROOT/'BASELINE_STAGE4_BULK_UI.json').read_text(encoding='utf-8'))
    assert set(baseline['files'])|{'BASELINE_STAGE4_BULK_UI.json'}==EXPECTED
    assert len(baseline['preserved_files'])==171
    assert baseline['formal_acceptance_record'] is None and baseline['freeze_status']=='not_frozen'
    for path,expected in {**baseline['files'],**baseline['preserved_files']}.items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest().upper()==expected,path


def test_new_ui_calls_only_application_and_has_no_repository_or_scientific_shortcut():
    for path in ('app_stage4_batch3_bulk.py','pages/6_批量输入准备.py'):
        source=(ROOT/path).read_text(encoding='utf-8')
        assert not boundary_errors(source,ui=True)
        assert 'repository.' not in source
        tree=ast.parse(source)
        assert not [n for n in ast.walk(tree) if isinstance(n,ast.keyword) and (n.arg or '').startswith('unsafe_')]
    source=(ROOT/'application/bulk_preparation.py').read_text(encoding='utf-8')
    assert not boundary_errors(source)
    assert 'convert_dataframe(' not in source and 'compute_cbe(' not in source


def test_new_entry_keeps_old_project_identity_enforcement_and_local_launcher():
    source=(ROOT/'app_stage4_batch3_bulk.py').read_text(encoding='utf-8')
    assert 'ReferenceCalculationService.open_project' in source
    assert 'software_identity' not in source and 'project.json' not in source
    launcher=(ROOT/'run_stage4_batch3_bulk.bat').read_text(encoding='utf-8')
    assert '127.0.0.1' in launcher and '--server.showEmailPrompt false' in launcher
