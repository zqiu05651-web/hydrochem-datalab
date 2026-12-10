from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = PROJECT_ROOT / "BASELINE_STAGE3A.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _assert_stage3a_files_match(project_root: Path) -> None:
    baseline = json.loads((project_root / "BASELINE_STAGE3A.json").read_text(encoding="utf-8"))
    for relative, expected in baseline["files"].items():
        target = project_root / relative
        assert target.is_file(), relative
        actual = _sha256(target)
        assert actual == expected.upper(), (
            f"Stage 3A 冻结文件已修改：{relative}; expected={expected}; actual={actual}"
        )


def test_stage3a_manifest_freezes_only_new_qc_files():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["stage"] == "3A"
    assert baseline["baseline_version"] == "0.3.0"
    assert baseline["stage3_overall_status"] == "in_progress"
    assert baseline["acceptance_status"] == "implementation_complete_pending_review"
    declared = set(baseline["production_files"]) | set(baseline["test_files"])
    assert set(baseline["files"]) == declared
    assert set(baseline["production_files"]) == {
        "core/quality_control.py",
        "core/quality_control_rules.py",
    }
    assert "tests/test_quality_control_b_rules.py" in baseline["test_files"]
    assert set(baseline["production_files"]) == {
        "core/quality_control.py",
        "core/quality_control_rules.py",
    }
    assert baseline["gate_isolation"]["gate_adapter_implemented"] is False
    assert baseline["gate_isolation"]["qc_blocking_is_not_connected_to_formal_gate"] is True
    _assert_stage3a_files_match(PROJECT_ROOT)


def test_mad_robust_coefficient_is_defined_once_in_qc_constants():
    rules = (PROJECT_ROOT / "core/quality_control_rules.py").read_text(encoding="utf-8")
    quality_control = (PROJECT_ROOT / "core/quality_control.py").read_text(encoding="utf-8")
    assert rules.count("MAD_ROBUST_Z_COEFFICIENT = 0.6745") == 1
    assert "MAD_ROBUST_Z_COEFFICIENT" in quality_control
    assert "0.6745" not in quality_control


def test_modified_stage3a_frozen_copy_is_detected(tmp_path):
    shutil.copyfile(BASELINE_PATH, tmp_path / "BASELINE_STAGE3A.json")
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    for relative in baseline["files"]:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / relative, target)
    with (tmp_path / "core" / "quality_control_rules.py").open("ab") as handle:
        handle.write(b"\n# altered copy\n")

    with pytest.raises(AssertionError, match="Stage 3A 冻结文件已修改"):
        _assert_stage3a_files_match(tmp_path)


def test_historical_baseline_file_identities_are_unchanged():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    for relative, expected in baseline["historical_baseline_sha256"].items():
        if relative == "BASELINE_STAGE2B2.json":
            continue
        assert _sha256(PROJECT_ROOT / relative) == expected.upper(), relative
    stage2b2 = json.loads((PROJECT_ROOT / "BASELINE_STAGE2B2.json").read_text(encoding="utf-8"))
    ref = baseline["upstream_baseline_revision_reference"]
    assert ref["original_baseline_json_sha256"] == baseline["historical_baseline_sha256"]["BASELINE_STAGE2B2.json"]
    assert _sha256(PROJECT_ROOT / "BASELINE_STAGE2B2.json") == ref["current_baseline_json_sha256"].upper()
    assert ref["original_frozen_baseline_sha256"] == ref["original_baseline_json_sha256"]
    assert ref["approved_revision_baseline_sha256"] == ref["current_baseline_json_sha256"]
    assert any(item["revision"] == ref["revision"] for item in stage2b2["revision_history"])


def test_authorized_stage2b2_metadata_revision_preserves_history_and_matches_script():
    stage2b2 = json.loads((PROJECT_ROOT / "BASELINE_STAGE2B2.json").read_text(encoding="utf-8"))
    revisions = stage2b2["revision_history"]
    revision = next(item for item in revisions if item["revision"] == "2026-11-25-workbook-metadata-determinism")
    assert revision["file"] == "scripts/make_sample_xlsx.py"
    assert revision["sha256_before"] == "3C310F03AF62D41930671135453E275B8D071B574FD62F80E2D0D28C7A0001A4"
    assert _sha256(PROJECT_ROOT / revision["file"]) == revision["sha256_after"]
    assert revision["verification"]["repeatability_test_runs"] >= 20
    assert revision["verification"]["repeatability_test_passed"] == revision["verification"]["repeatability_test_runs"]
    assert revision["verification"]["archive_member_content_differences"] == 0


def test_stage2b2_historical_and_approved_revision_identities_are_explicit():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    reference = baseline["upstream_baseline_revision_reference"]
    assert reference["original_frozen_version"] == "1.0.0"
    assert reference["original_frozen_baseline_sha256"] == baseline["historical_baseline_sha256"]["BASELINE_STAGE2B2.json"]
    assert reference["approved_revision_baseline_sha256"] == _sha256(PROJECT_ROOT / "BASELINE_STAGE2B2.json")
    assert reference["approved_revision_date"] == "2026-11-25"
    assert "dcterms:modified" in reference["approved_revision_reason"]
    assert reference["approved_revision_scope"] == "Only stabilize generated workbook metadata; no cell data, formulas, styles, sheet structure, or business logic changed."
    record = reference["formal_revision_record"]
    assert record["path"] == "BASELINE_STAGE2B2.json"
    assert record["revision_entry"] == "revision_history[revision=2026-11-25-workbook-metadata-determinism]"
    assert record["sha256"] == _sha256(PROJECT_ROOT / "BASELINE_STAGE2B2.json")
    assert reference["repeatability_test"]["runs"] == reference["repeatability_test"]["passed"] == 20
    assert reference["stage2b2_regression_tests"] == {"passed": 42, "failed": 0, "skipped": 0}

