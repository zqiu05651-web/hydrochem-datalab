from __future__ import annotations

import hashlib
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = PROJECT_ROOT / "BASELINE_STAGE2B2.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def test_stage2b2_manifest_covers_implementation_fixture_and_tests():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["stage"] == "2b-2b"
    assert baseline["baseline_name"] == "stage2b2-integration-and-gate"
    assert baseline["acceptance_status"] == "complete"
    assert baseline["known_limitations"] == []
    declared = set(baseline["test_files"]) | set(baseline["production_files"]) | set(baseline["fixture_files"])
    assert baseline["files"].keys() == declared
    assert "formula_pairing.py" in baseline["production_files"]
    assert "scripts/make_sample_xlsx.py" in baseline["production_files"]
    assert "formula_pairing.py" not in baseline["unfrozen_allowlist"]
    for relative, expected in baseline["files"].items():
        path = PROJECT_ROOT / relative
        assert path.is_file(), relative
        assert _sha256(path) == expected, relative


def test_stage2b2_manifest_references_previous_frozen_baselines():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["previous_baselines"] == [
        "BASELINE_STAGE1.json",
        "BASELINE_STAGE2A.json",
        "BASELINE_STAGE2B1.json",
    ]


def test_stage2b2_cross_stage_cleaning_hash_matches_stage2b1():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    stage2b1 = json.loads((PROJECT_ROOT / "BASELINE_STAGE2B1.json").read_text(encoding="utf-8"))
    stage2b2_files = baseline["files"]
    for relative, expected in baseline["cross_stage_sha256"].items():
        assert _sha256(PROJECT_ROOT / relative) == expected
        registered_hash = stage2b1["files"].get(relative, stage2b2_files.get(relative))
        assert expected == registered_hash

