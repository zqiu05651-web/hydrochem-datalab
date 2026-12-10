"""Independent Stage 4 registration. Historical baseline files remain untouched."""
import hashlib
import ast
import json
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_stage4_batch1_registered_files_and_actual_target():
    baseline = json.loads((ROOT / "BASELINE_STAGE4.json").read_text(encoding="utf-8"))
    assert baseline["stage"] == "stage4"
    assert baseline["delivery_target"] == "Python 3.14.x"
    assert baseline["actual_environment"]["python_version"] == "3.14.6"
    assert baseline["implementation_status"] in {"batch1_in_progress", "batch1_implementation_complete_pending_review"}
    assert baseline["formal_acceptance_record"] is None
    assert baseline["batch_scope"] == "batch1 only: service, persistence, horizontal import and explicit mapping; batches 2-6 not implemented"
    assert set(baseline["files"]) == set(baseline["production_files"]) | set(baseline["test_files"])
    assert set(baseline["production_files"]) == {
        "application/__init__.py", "application/audit_facade.py", "application/errors.py",
        "application/locking.py", "application/models.py", "application/repository.py",
        "application/service.py", "application/storage.py",
        "application/importing.py", "app.py",
    }
    assert set(baseline["test_files"]) == {
        "tests/test_stage4_foundations.py", "tests/test_baseline_stage4.py",
        "tests/test_stage4_import.py", "tests/test_stage4_ui.py",
    }
    for name, expected in baseline["files"].items():
        actual = hashlib.sha256((ROOT / name).read_bytes()).hexdigest().upper()
        assert actual == expected, name
    lock = json.loads((ROOT / "BASELINE_STAGE4.json").read_text(encoding="utf-8"))
    assert lock["environment_lock"]["path"] == "requirements-stage4-batch1.lock.txt"
    assert lock["environment_lock"]["sha256"] == hashlib.sha256(
        (ROOT / lock["environment_lock"]["path"]).read_bytes()).hexdigest().upper()


def test_stage4_preserves_all_seven_historical_baseline_identities():
    baseline = json.loads((ROOT / "BASELINE_STAGE4.json").read_text(encoding="utf-8"))
    assert len(baseline["upstream_baseline_sha256"]) == 7
    for name, expected in baseline["upstream_baseline_sha256"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest().upper() == expected, name


def boundary_errors(source, *, ui=False):
    tree, errors = ast.parse(source), []
    lower_modules = {
        "core", "audit_trail", "io_excel", "layout_detect", "column_mapper",
        "trace", "formula_pairing", "detection_report",
    }
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[-1] for alias in node.names)
            if ui and any(alias.name.split(".")[0] in lower_modules for alias in node.names):
                errors.append("ui_direct_backend_import")
        elif isinstance(node, ast.ImportFrom):
            names.extend(alias.name for alias in node.names)
            if any(alias.name == "*" for alias in node.names):
                errors.append("star_import")
            if ui and (node.module or "").split(".")[0] in lower_modules:
                errors.append("ui_direct_backend_import")
        elif isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        if any(name.startswith("unsafe_") for name in names):
            errors.append("unsafe_reference")
        if "compute_cbe" in names:
            errors.append("direct_cbe")
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in {"__import__", "import_module", "getattr", "eval", "exec"}:
                errors.append("dynamic_boundary")
        if ui and isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(text in node.value for text in ("自动修正", "一键合格")):
                errors.append("forbidden_ui_text")
    return errors


def test_stage4_service_and_present_or_future_ui_boundaries():
    for path in (ROOT / "application").glob("*.py"):
        assert not boundary_errors(path.read_text(encoding="utf-8")), path.name
    ui_files = list((ROOT / "pages").rglob("*.py"))
    if (ROOT / "app.py").exists():
        ui_files.append(ROOT / "app.py")
    for path in ui_files:
        assert not boundary_errors(path.read_text(encoding="utf-8"), ui=True), path.name


@pytest.mark.parametrize("source,expected", [
    ("from core.cbe import compute_cbe as renamed", "direct_cbe"),
    ("import io_excel as reader", "ui_direct_backend_import"),
    ("from core.consistency import unsafe_compute_cbe_for_tests as hidden", "unsafe_reference"),
    ("import importlib; importlib.import_module('core.cbe')", "dynamic_boundary"),
    ("from application import *", "star_import"),
    ("label = '一键合格'", "forbidden_ui_text"),
])
def test_boundary_guard_rejects_aliases_dynamic_imports_and_forbidden_text(source, expected):
    assert expected in boundary_errors(source, ui=True)


def test_exact_lock_matches_clean_venv_without_borrowing_system_packages():
    import importlib.metadata as metadata
    import sys
    assert sys.prefix != sys.base_prefix, "Run Stage 4 validation in the declared clean venv"
    normalize = lambda name: re.sub(r"[-_.]+", "-", name).lower()
    locked = {}
    for line in (ROOT / "requirements-stage4-batch1.lock.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        assert re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", line)
        name, version = line.split("==")
        locked[normalize(name)] = version
    installed = {normalize(item.metadata["Name"]): item.version for item in metadata.distributions()}
    assert installed == locked
