"""阶段2a冻结基线测试；冻结文件变化时失败且不自动更新基线。"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = PROJECT_ROOT / "BASELINE_STAGE2A.json"
REQUIRED_MESSAGE = "阶段2a基线文件被修改，需用户批准后才能更新基线"

FROZEN_FILES = (
    "io_excel.py",
    "layout_detect.py",
    "column_mapper.py",
    "trace.py",
    "core/consistency.py",
    "detection_report.py",
)


def _load_baseline(project_root: Path = PROJECT_ROOT) -> dict:
    baseline_path = project_root / "BASELINE_STAGE2A.json"
    assert baseline_path.exists(), f"缺少阶段2a基线文件：{baseline_path}"
    with baseline_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_frozen_file_matches(relative_path: str, project_root: Path = PROJECT_ROOT) -> None:
    baseline = _load_baseline(project_root)
    expected = baseline["sha256"][relative_path]
    target = project_root / relative_path
    assert target.exists(), f"阶段2a文件缺失：{relative_path}"
    actual = _sha256(target)
    assert actual.upper() == expected.upper(), (
        f"{REQUIRED_MESSAGE}\n"
        f"文件：{relative_path}\n"
        f"预期 SHA256：{expected}\n"
        f"实际 SHA256：{actual}"
    )


def test_baseline_file_has_required_fields():
    baseline = _load_baseline()
    for key in (
        "baseline_name",
        "baseline_version",
        "created_date",
        "original_stage2a_zip_sha256",
        "protected_files",
        "sha256",
        "allowed_changes",
    ):
        assert key in baseline, f"BASELINE_STAGE2A.json 缺少字段：{key}"
    assert set(baseline["protected_files"]) == set(baseline["sha256"]) == set(FROZEN_FILES)
    assert len(baseline["original_stage2a_zip_sha256"]) == 64
    assert [item["file"] for item in baseline["allowed_changes"]] == [
        "core/consistency.py",
        "detection_report.py",
    ]


@pytest.mark.parametrize("relative_path", FROZEN_FILES)
def test_stage2a_frozen_file_matches_baseline(relative_path):
    _assert_frozen_file_matches(relative_path)


def test_allowed_change_record_is_consistent():
    baseline = _load_baseline()
    allowed = {item["file"]: item for item in baseline["allowed_changes"]}
    consistency = allowed["core/consistency.py"]
    assert consistency["sha256_after"].upper() == baseline["sha256"]["core/consistency.py"].upper()
    assert consistency["sha256_before"] != consistency["sha256_after"]

    report_change = allowed["detection_report.py"]
    assert report_change["sha256_before"].upper() == (
        "4A5007DA8B7501DB3B5BB7CA4C5CE913C0182114C7F480462C1E00D6E3A7AC76"
    )
    assert report_change["sha256_after"].upper() == baseline["sha256"]["detection_report.py"].upper()
    assert report_change["approved_date"] == "2026-11-24"
    assert report_change["reason"] == "重复事件需按来源区分，引入event_id"


def test_modified_detection_report_copy_fails_frozen_check(tmp_path):
    shutil.copyfile(BASELINE_PATH, tmp_path / "BASELINE_STAGE2A.json")
    shutil.copyfile(PROJECT_ROOT / "detection_report.py", tmp_path / "detection_report.py")
    with (tmp_path / "detection_report.py").open("ab") as handle:
        handle.write(b"\n# tampered copy\n")

    with pytest.raises(AssertionError, match=REQUIRED_MESSAGE):
        _assert_frozen_file_matches("detection_report.py", tmp_path)
