"""Explicit file protection, service ownership and page-copy difference gate."""
import ast
import copy
import hashlib
import inspect
import json
from pathlib import Path

import pytest

from application.calculation_reference_view import ReferenceCalculationService
from application.calculation_service import CalculationService
from application.repository_calculation import CalculationRepository
from tests.test_baseline_stage4 import boundary_errors

ROOT = Path(__file__).resolve().parents[1]
ORIGINALS = {'pages/2_清洗与确认.py': '5E2828578C5DCD78D6D929841E7177D962A1C6BB5F9841CA9C8C3983EFC8B8A5',
             'pages/3_配对与CBE.py': '7BE783440A468551652A60520672AB4C46CB2D7AD5D7398DBF6AAB96F1CFB360'}
WRITES = ('create_project', 'register_source', 'parse_source', 'save_mapping_review', 'confirm_unit',
          'build_trace_artifact', 'run_cleaning', 'confirm_duplicates', 'run_pairing',
          'confirm_pairing_issue', 'confirm_analysis_issue', 'run_cbe_verified')
PATHS = ('application/calculation_reference_view.py', 'app_stage4_batch3_guided.py', 'run_stage4_batch3_guided.bat',
         'pages/4_分步输入准备.py', 'pages/5_配对与CBE_分步衔接.py', 'tests/test_stage4_guided_ui.py',
         'tests/test_stage4_guided_guards.py', 'tests/test_stage4_non_ion_references.py',
         'tests/test_stage4_non_ion_integration.py', 'tests/test_stage4_non_ion_ui.py',
         'docs/STAGE4_GUIDED_UI_DESIGN.md', 'docs/STAGE4_GUIDED_UI_ACCEPTANCE.md', 'BASELINE_STAGE4_GUIDED_UI.json')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def service_calls(source):
    result = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == 'service':
            result.setdefault(node.func.attr, []).append(ast.dump(node, include_attributes=False))
    return result


def copy_gate_errors(originals, new_page):
    errors = []
    for name, text in originals.items():
        if hashlib.sha256(text.encode('utf-8')).hexdigest().upper() != ORIGINALS[name]:
            errors.append('original source changed: ' + name)
    old_calls = service_calls(originals['pages/3_配对与CBE.py'])
    new_calls = service_calls(new_page)
    # The six calculation commands/reads must keep their entire AST argument
    # contract. All preparation calls are explicitly removed from this page.
    retained = {'run_pairing', 'confirm_pairing_issue', 'confirm_analysis_issue',
                'preview_calculation_inputs', 'run_cbe_verified', 'get_cbe_explanation'}
    allowed_reads = {'get_project_view', 'get_preparation_view', 'get_analysis_view',
                     'get_non_ion_reference_view', 'get_non_ion_reference_details'}
    if set(new_calls) != retained | allowed_reads:
        errors.append('unexpected added/removed service call')
    for name in retained:
        if old_calls.get(name) != new_calls.get(name):
            errors.append('changed calculation contract: ' + name)
    return errors


def test_exact_thirteen_files_new_baseline_and_all_old_source_hashes():
    baseline = json.loads((ROOT / 'BASELINE_STAGE4_GUIDED_UI.json').read_text(encoding='utf-8'))
    assert set(baseline['files']) | {'BASELINE_STAGE4_GUIDED_UI.json'} == set(PATHS)
    assert baseline['formal_acceptance_record'] is None and baseline['freeze_status'] == 'not_frozen'
    assert baseline['actual_python'] == '3.14.6'
    for name, sha in {**baseline['files'], **baseline['preserved_files']}.items():
        assert digest(ROOT / name) == sha, name


def test_no_write_overrides_and_repository_is_exact_inherited_chain():
    assert {name for name, value in ReferenceCalculationService.__dict__.items() if not name.startswith('_') and callable(value)} == {
        'get_reference_unit_options', 'get_non_ion_reference_view', 'get_non_ion_reference_details'}
    for name in WRITES:
        new, old = getattr(ReferenceCalculationService, name), getattr(CalculationService, name)
        assert getattr(new, '__func__', new) is getattr(old, '__func__', old), name
    svc = ReferenceCalculationService(ROOT.parent / 'unopened project', actor='只核对构造，不写项目')
    assert type(svc.repository) is CalculationRepository


def test_page_copy_difference_gate_whole_original_and_exact_command_contracts():
    originals = {p: (ROOT / p).read_bytes().decode('utf-8') for p in ORIGINALS}
    new = (ROOT / 'pages/5_配对与CBE_分步衔接.py').read_text(encoding='utf-8')
    assert copy_gate_errors(originals, new) == []
    changed = {**originals, 'pages/3_配对与CBE.py': originals['pages/3_配对与CBE.py'] + '\n# future fix\n'}
    assert copy_gate_errors(changed, new)
    assert copy_gate_errors(originals, new.replace('expected_revision=view.revision_id', 'expected_revision=None'))
    assert copy_gate_errors(originals, new + '\nservice.run_cleaning(bid, {})\n')


def test_ui_boundaries_and_calculation_page_has_no_preparation_writes():
    for name in ('app_stage4_batch3_guided.py', 'pages/4_分步输入准备.py', 'pages/5_配对与CBE_分步衔接.py'):
        source = (ROOT / name).read_text(encoding='utf-8')
        assert not boundary_errors(source, ui=True), name
        assert 'repository.' not in source
        assert not [node for node in ast.walk(ast.parse(source))
                    if isinstance(node, (ast.Name, ast.Attribute))
                    and (node.id if isinstance(node, ast.Name) else node.attr).startswith('unsafe_')]
    calls = service_calls((ROOT / 'pages/5_配对与CBE_分步衔接.py').read_text(encoding='utf-8'))
    assert not (set(WRITES) - {'run_pairing', 'confirm_pairing_issue', 'confirm_analysis_issue', 'run_cbe_verified'}) & set(calls)
    source = (ROOT / 'pages/4_分步输入准备.py').read_text(encoding='utf-8')
    assert 'get_reference_unit_options(' in source
    assert "['mg/L','mmol/L','meq/L']" not in source


def test_launcher_is_local_only_and_email_suppression_is_explicit():
    source = (ROOT / 'run_stage4_batch3_guided.bat').read_text(encoding='utf-8')
    assert '127.0.0.1' in source and '--server.showEmailPrompt false' in source
    assert 'app_stage4_batch3_guided.py' in source and 'credentials.toml' not in source
