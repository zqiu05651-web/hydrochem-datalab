"""阶段1冻结基线测试：三个内核文件的 SHA256 必须与 BASELINE_STAGE1.json 一致。

失败时不会自动更新基线，也不会修改冻结文件——必须等用户批准。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = PROJECT_ROOT / "BASELINE_STAGE1.json"


def _load_baseline() -> dict:
    assert BASELINE_PATH.exists(), f"缺少阶段1基线文件：{BASELINE_PATH}"
    with BASELINE_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_baseline_file_has_required_fields():
    baseline = _load_baseline()
    for key in ("baseline_name", "baseline_version", "created_date", "protected_files", "sha256"):
        assert key in baseline, f"BASELINE_STAGE1.json 缺少字段：{key}"
    assert set(baseline["protected_files"]) == set(baseline["sha256"])
    assert len(baseline["sha256"]) == 3


@pytest.mark.parametrize(
    "relative_path",
    ["core/constants.py", "core/units.py", "core/cbe.py"],
)
def test_frozen_kernel_matches_baseline(relative_path):
    baseline = _load_baseline()
    expected = baseline["sha256"][relative_path]
    target = PROJECT_ROOT / relative_path
    assert target.exists(), f"阶段1内核文件缺失：{relative_path}"
    actual = _sha256(target)
    assert actual.upper() == expected.upper(), (
        "阶段1内核被修改，需用户批准后才能更新基线\n"
        f"文件：{relative_path}\n"
        f"预期 SHA256：{expected}\n"
        f"实际 SHA256：{actual}"
    )


def test_baseline_sha_values_are_well_formed():
    baseline = _load_baseline()
    for relative_path, digest in baseline["sha256"].items():
        assert len(digest) == 64 and digest == digest.upper()
        assert all(character in "0123456789ABCDEF" for character in digest), relative_path