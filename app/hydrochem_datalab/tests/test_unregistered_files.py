"""Non-test Python files require a baseline entry or an explicit exception."""

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

UNFROZEN_ALLOWLIST = {
    "core/__init__.py": "Existing package exports; absent from the frozen stage1/2a/2b1 manifests.",
    "scripts/check_phase1.py": "Existing manual stage1 diagnostic script, not a production calculation entry.",
}


def _registered_files(root):
    registered = set()
    for path in root.glob("BASELINE_*.json"):
        baseline = json.loads(path.read_text(encoding="utf-8"))
        for field in ("files", "sha256", "stage1_sha256", "stage2a_sha256"):
            registered.update(baseline.get(field, {}))
    return registered


def _unregistered_files(root):
    production = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "tests" not in path.relative_to(root).parts
    }
    return production - _registered_files(root) - set(UNFROZEN_ALLOWLIST)


def test_all_non_test_python_files_are_registered():
    assert not _unregistered_files(PROJECT_ROOT), sorted(_unregistered_files(PROJECT_ROOT))


def test_allowlist_is_explicit_existing_and_unregistered():
    registered = _registered_files(PROJECT_ROOT)
    for name, reason in UNFROZEN_ALLOWLIST.items():
        assert reason.strip()
        assert (PROJECT_ROOT / name).is_file(), name
        assert name not in registered, f"Remove newly registered file from allowlist: {name}"


def test_new_unregistered_module_is_rejected(tmp_path):
    (tmp_path / "surprise.py").write_text("# unregistered\n", encoding="utf-8")
    assert _unregistered_files(tmp_path) == {"surprise.py"}
