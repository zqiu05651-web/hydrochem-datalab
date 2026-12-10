"""Independent Stage 3C registration; historical identities remain untouched."""
import hashlib
import json
from pathlib import Path
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def verify(root):
    baseline = json.loads((root/'BASELINE_STAGE3C.json').read_text(encoding='utf-8'))
    for name, expected in baseline['files'].items():
        assert sha(root/name) == expected, name
    for name, expected in baseline['upstream_baseline_sha256'].items():
        assert sha(root/name) == expected, name


def test_stage3c_registered_files_and_upstream_identities():
    verify(ROOT)
    b = json.loads((ROOT/'BASELINE_STAGE3C.json').read_text(encoding='utf-8'))
    assert b['acceptance_status'] == 'implementation_complete_pending_review'
    assert b['stage3_overall_status'] == 'in_progress'
    assert set(b['files']) == set(b['production_files']) | set(b['test_files'])
    assert set(b['production_files']) == {'audit_trail/__init__.py','audit_trail/model.py',
                                        'audit_trail/store.py','audit_trail/adapter.py'}
    assert len(b['upstream_baseline_sha256']) == 6


def test_historical_frozen_files_still_match():
    for path in ROOT.glob('BASELINE_*.json'):
        if path.name == 'BASELINE_STAGE3C.json': continue
        baseline = json.loads(path.read_text(encoding='utf-8'))
        for key in ('files','sha256','stage1_sha256','stage2a_sha256','cross_stage_sha256'):
            for name, expected in baseline.get(key, {}).items():
                assert sha(ROOT/name) == expected.upper(), (path.name, name)
    a = json.loads((ROOT/'BASELINE_STAGE3A.json').read_text(encoding='utf-8'))
    b = json.loads((ROOT/'BASELINE_STAGE3B.json').read_text(encoding='utf-8'))
    assert a['formal_acceptance_record']['status'] == 'accepted_and_frozen'
    assert b['formal_acceptance_addendum']['status'] == 'accepted_and_frozen'


def test_stage3c_tampered_copy_fails(tmp_path):
    shutil.copyfile(ROOT/'BASELINE_STAGE3C.json',tmp_path/'BASELINE_STAGE3C.json')
    baseline = json.loads((ROOT/'BASELINE_STAGE3C.json').read_text(encoding='utf-8'))
    for name in [*baseline['files'], *baseline['upstream_baseline_sha256']]:
        target = tmp_path/name; target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/name, target)
    with (tmp_path/'audit_trail/model.py').open('ab') as handle: handle.write(b'\n# altered copy\n')
    with pytest.raises(AssertionError, match='model.py'): verify(tmp_path)


def test_audit_adapter_never_resolves_or_imports_unsafe_entry():
    import ast
    allowed_pairing_wrapper = False
    for path in (ROOT/'audit_trail').glob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        names = [n.attr for n in ast.walk(tree) if isinstance(n,ast.Attribute)]
        names += [n.id for n in ast.walk(tree) if isinstance(n,ast.Name)]
        assert 'mark_resolved' not in names
        assert not any(name.startswith('unsafe_') for name in names)
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef): continue
            calls_confirm = any(isinstance(child, ast.Attribute) and child.attr == 'confirm'
                                for child in ast.walk(node))
            if calls_confirm:
                assert node.name == 'confirm_pairing_issue', 'Only the explicit pairing wrapper may call confirm'
            if node.name == 'confirm_pairing_issue': allowed_pairing_wrapper = calls_confirm
    assert allowed_pairing_wrapper
