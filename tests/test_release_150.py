"""Public 1.5.0 regression checks using only synthetic records and no external engine."""
import csv
import importlib.util
import io
from pathlib import Path

import pytest

from derived_binding import profiles_digest
from ph_origin import PH_LABELS, adopted_ph_source, ph_label, ph_summary
from phreeqc_si_ext import samples_csv_bytes

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "extensions/phreeqc_si/run_si.py"


def load_bridge():
    spec = importlib.util.spec_from_file_location("test_public_si", SCRIPT)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


@pytest.mark.parametrize("provenance,code,label", [
    ({"synthetic": True}, "synthetic", "模拟"),
    ({"declared_nature": "simulated", "correction": {}}, "synthetic_corrected", "模拟（人工更正）"),
    ({"declared_nature": "formula_derived"}, "formula_derived", "公式派生"),
    ({"declared_nature": "measured"}, "declared_measured", "声明为实测·未核实"),
    ({"declared_nature": "measured", "verification_state": "formal_review", "label": "实测"},
     "reviewed_measured", "实测（已核对）"),
    ({"declared_nature": "measured", "verification_state": "formal_review", "label": "实测",
      "correction": {"corrected_value": 7.5}}, "corrected", "人工更正"),
    ({"declared_nature": "measured", "authorization": "approved_for_calculation"},
     "external", "外部处理·未独立核实"),
    ({"declared_nature": "formula_derived", "authorization": "approved_for_calculation"},
     "external_formula", "外部处理·公式派生·未独立核实"),
    ({"declared_nature": "measured", "verification_state": "formal_review", "label": "实测",
      "ambiguous_source": True}, "unverified", "输入值（来源未核实）"),
    ({}, "unverified", "输入值（来源未核实）"),
])
def test_ph_roundtrip(tmp_path, provenance, code, label):
    runner = load_bridge()
    assert runner.PH_LABELS == PH_LABELS
    actual = adopted_ph_source(provenance)
    assert actual == code
    profile = {"sample_id": "GW01", "mg": {"pH": 7.5}, "pH_source": actual}
    path = tmp_path / "inputs.csv"
    path.write_bytes(samples_csv_bytes([profile]))
    record, = runner.read_samples(path)
    assert record["values"]["pH"] == 7.5
    assert runner.ph_source(record) == code
    assert runner.PH_LABELS[code] == ph_label(code) == label


def test_missing_and_zero_are_distinct(tmp_path):
    runner = load_bridge()
    rows = [{"sample_id": "A", "mg": {}, "pH_source": "synthetic"},
            {"sample_id": "B", "mg": {"pH": 0.0}, "pH_source": "synthetic"}]
    path = tmp_path / "samples.csv"
    path.write_bytes(samples_csv_bytes(rows))
    records = runner.read_samples(path)
    assert [runner.ph_source(r) for r in records] == ["assumed_default", "synthetic"]
    assert "assumed default pH 7" in runner.build_pqi(records)
    assert "默认假设pH=7" in ph_label("assumed_default")


def test_legacy_claim_does_not_prove_measurement(tmp_path):
    runner = load_bridge()
    path = tmp_path / "legacy.csv"
    path.write_text("Sample,pH,pH_source\nA,7.5,measured\nB,7.2,\nC,7,unknown\n", encoding="utf8")
    records = runner.read_samples(path)
    assert [runner.ph_source(row) for row in records] == ["unverified"] * 3
    assert "measured value" not in runner.build_pqi(records)
    assert ph_label("measured") == "输入值（来源未核实）"


def test_column_origin_is_independent_of_other_simulated_fields():
    records = [{"sample_id": "Mix", "pH_source": "declared_measured",
                "mg": {"pH": 7.1}, "provenance_labels": ["TDS:模拟", "模拟记录"]}]
    row, = csv.DictReader(io.StringIO(samples_csv_bytes(records).decode("utf-8-sig")))
    assert row["pH_source"] == "declared_measured"
    assert profiles_digest(records) != profiles_digest([dict(records[0], pH_source="synthetic")])
    assert "模拟 1 个" in ph_summary(records + [{"pH_source": "synthetic"}])


def test_light_hint_agrees_with_launcher():
    from launch import streamlit_command
    assert "--theme.base=light" in streamlit_command(8515)
    source = (ROOT / "app/interface/workspace_ui.py").read_text(encoding="utf8")
    assert "固定使用浅色主题" in source
    assert "Light（日间）" not in source


@pytest.mark.parametrize("anon", [False, True])
def test_si_report_keeps_row_origins(anon):
    from report_generator import build_html_report

    rows = [{"样品编号": sample, "pH_source": code, "Calcite": 0.2, "Dolomite": 0.1,
             "Gypsum": -1.0, "Halite": -2.0} for sample, code in
            (("GW01", "synthetic"), ("SW01", "assumed_default"), ("SW02", "measured"))]
    profiles = [{"sample_id": r["样品编号"], "mg": {}, "cbe_pct": 1.0,
                 "sum_cation": 5.05, "sum_anion": 4.95, "status": "合格", "water_type": "混合型",
                 "tds": 305.0, "tds_estimated": False, "water_body": "地下水",
                 "cation_pct": {}, "anion_pct": {}, "gb14848": {}} for r in rows]
    result = build_html_report(project_name="Demo", batch_name="Demo", actor="Test",
                               profiles=profiles, anonymous_report=anon, phreeqc_si={"rows": rows})
    block = result.split("<h2>饱和指数（PHREEQC")[1].split("</section>")[0]
    assert "pH 实测" not in block
    assert "<td>模拟</td>" in block and "<td>输入值（来源未核实）</td>" in block
    assert "<td>默认假设pH=7（缺少输入值）</td>" in block
    if anon:
        assert "GW01" not in block
