from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = PROJECT_ROOT / "BASELINE_STAGE3B.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _assert_stage3b_files_match(project_root: Path) -> None:
    baseline = json.loads((project_root / "BASELINE_STAGE3B.json").read_text(encoding="utf-8"))
    for relative, expected in baseline["files"].items():
        target = project_root / relative
        assert target.is_file(), relative
        actual = _sha256(target)
        assert actual == expected.upper(), f"Stage 3B 冻结文件已修改：{relative}; expected={expected}; actual={actual}"


def test_stage3b_manifest_covers_only_new_diagnostics_module_and_tests():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["stage"] == "3B"
    assert baseline["acceptance_status"] == "implementation_complete_pending_review"
    assert baseline["stage3_overall_status"] == "in_progress"
    declared = set(baseline["production_files"]) | set(baseline["test_files"])
    assert set(baseline["files"]) == declared
    assert set(baseline["production_files"]) == {"core/diagnostics.py"}
    assert set(baseline["test_files"]) == {"tests/test_diagnostics.py", "tests/test_baseline_stage3b.py"}
    assert baseline["upstream_baselines"]["BASELINE_STAGE3A.json"]["acceptance_status"] == "accepted_and_frozen"
    assert baseline["gate_isolation"]["formal_cbe_gate_modified"] is False
    assert baseline["gate_isolation"]["quality_report_is_read_only_input"] is True
    _assert_stage3b_files_match(PROJECT_ROOT)


def test_stage3b_references_frozen_stage1_through_stage3a_baselines():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    for name, expected in baseline["upstream_baseline_sha256"].items():
        assert _sha256(PROJECT_ROOT / name) == expected.upper(), name
    stage3a = json.loads((PROJECT_ROOT / "BASELINE_STAGE3A.json").read_text(encoding="utf-8"))
    assert stage3a["formal_acceptance_record"]["status"] == "accepted_and_frozen"
    for relative, expected in stage3a["files"].items():
        assert _sha256(PROJECT_ROOT / relative) == expected.upper(), relative


def test_modified_stage3b_frozen_copy_is_detected(tmp_path):
    shutil_copy_manifest_and_files(tmp_path)
    with (tmp_path / "core" / "diagnostics.py").open("ab") as handle:
        handle.write(b"\n# altered copy\n")
    with pytest.raises(AssertionError, match="Stage 3B 冻结文件已修改"):
        _assert_stage3b_files_match(tmp_path)


def shutil_copy_manifest_and_files(target_root: Path) -> None:
    import shutil

    shutil.copyfile(BASELINE_PATH, target_root / "BASELINE_STAGE3B.json")
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    for relative in baseline["files"]:
        target = target_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / relative, target)
