"""阶段2b-1基线冻结测试：阶段1/2a/2b-1 文件哈希与本轮基线一致。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_2B1 = PROJECT_ROOT / "BASELINE_STAGE2B1.json"
BASELINE_2A = PROJECT_ROOT / "BASELINE_STAGE2A.json"
BASELINE_1 = PROJECT_ROOT / "BASELINE_STAGE1.json"

STAGE1_FILES = ("core/constants.py", "core/units.py", "core/cbe.py")
STAGE2A_FILES = (
    "io_excel.py",
    "layout_detect.py",
    "column_mapper.py",
    "trace.py",
    "core/consistency.py",
    "detection_report.py",
)
STAGE2B1_REQUIRED_CODE_FILES = {
    "core/consistency.py",
    "core/cleaning.py",
    "core/duplicate_utils.py",
    "detection_report.py",
}
HANDOFF_DOCUMENT = "交接说明_给ChatGPT.md"


def _load(path: Path) -> dict:
    assert path.exists(), f"缺少基线文件：{path.name}"
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_stage2b1_baseline_has_required_fields():
    baseline = _load(BASELINE_2B1)
    for key in (
        "baseline_name",
        "stage",
        "created_date",
        "python_version",
        "files",
        "stage1_sha256",
        "stage2a_sha256",
        "test_files",
        "test_summary",
    ):
        assert key in baseline, f"BASELINE_STAGE2B1.json 缺少字段：{key}"
    assert baseline["stage"] == "2b-1"
    for key, value in baseline["test_summary"].items():
        assert isinstance(value, int) and value >= 0, key


def test_stage2b1_files_match_actual():
    baseline = _load(BASELINE_2B1)
    for relative_path, expected in baseline["files"].items():
        target = PROJECT_ROOT / relative_path
        assert target.exists(), f"基线记录的文件不存在：{relative_path}"
        actual = _sha256(target)
        assert actual.upper() == expected.upper(), (
            "阶段2b-1基线文件被修改，需用户批准后才能更新基线\n"
            f"文件：{relative_path}\n"
            f"预期 SHA256：{expected}\n"
            f"实际 SHA256：{actual}"
        )
    files = set(baseline["files"])
    assert STAGE2B1_REQUIRED_CODE_FILES <= files
    assert HANDOFF_DOCUMENT not in files
    assert (PROJECT_ROOT / HANDOFF_DOCUMENT).is_file()


def test_unknown_limit_bdl_change_has_explicit_user_approval_record():
    baseline = _load(BASELINE_2B1)
    change = next(
        item for item in baseline["authorized_changes"]
        if item["file"] == "core/cleaning.py"
        and item["change_id"] == "unknown-limit-bdl-no-auto-replacement"
    )
    assert change["approved_date"] == "2026-11-24"
    assert change["sha256_before"].upper() == "E6E97832F2C197C72FD298C3C7458AEA7C4D95A507123988B454CDF91D026532"
    assert change["sha256_after"].upper() == baseline["files"]["core/cleaning.py"].upper()
    assert {"detect_bdl", "bdl_replacement_value"} <= set(change["scope"])
    assert {item["file"] for item in change["related_test_changes"]} == {
        "tests/test_cleaning.py",
        "tests/test_baseline_stage2b1.py",
    }


def test_stage1_and_stage2a_hashes_agree_with_their_baselines():
    baseline = _load(BASELINE_2B1)
    stage1 = _load(BASELINE_1)["sha256"]
    stage2a = _load(BASELINE_2A)["sha256"]

    for relative_path in STAGE1_FILES:
        assert baseline["stage1_sha256"][relative_path].upper() == stage1[relative_path].upper()
        assert _sha256(PROJECT_ROOT / relative_path).upper() == stage1[relative_path].upper()

    for relative_path in STAGE2A_FILES:
        assert baseline["stage2a_sha256"][relative_path].upper() == stage2a[relative_path].upper()
        assert _sha256(PROJECT_ROOT / relative_path).upper() == stage2a[relative_path].upper()


def test_stage2b1_test_files_exist():
    baseline = _load(BASELINE_2B1)
    assert baseline["test_files"], "必须列出本轮测试文件"
    for relative_path in baseline["test_files"]:
        assert (PROJECT_ROOT / relative_path).exists(), f"测试文件缺失：{relative_path}"
    assert "tests/test_duplicate_event_resolution.py" in baseline["test_files"]
    assert "tests/test_detection_report_contracts.py" in baseline["test_files"]
