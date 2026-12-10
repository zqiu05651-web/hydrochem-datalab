"""水化学扩展分析、SVG 图件与 HTML 报告生成器的单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app"
sys.path.insert(0, str(APP / "interface"))
sys.path.insert(0, str(APP / "hydrochem_datalab"))

import hydrochem_insights as hi  # noqa: E402
import report_generator as rg  # noqa: E402


def test_classify_shukarev_identifies_major_ions():
    res = hi.classify_shukarev({
        "Ca": 3.0, "Mg": 1.8, "Na": 0.5, "K": 0.1,
        "HCO3": 4.2, "SO4": 0.8, "Cl": 0.4,
    })
    assert res["water_type"] == "HCO3-Ca·Mg"
    assert abs(sum(res["cation_pct"].values()) - 100.0) < 1e-6
    assert abs(sum(res["anion_pct"].values()) - 100.0) < 1e-6


def test_classify_shukarev_handles_empty():
    res = hi.classify_shukarev({})
    assert res["water_type"] == "数据不足"


def test_evaluate_gb14848_detects_exceedance():
    ok_res = hi.evaluate_gb14848({"pH": 7.2, "TDS": 650.0, "Cl": 80.0})
    assert ok_res["ok"] is True

    bad_res = hi.evaluate_gb14848({"pH": 7.2, "TDS": 1500.0, "F": 1.6})
    assert bad_res["ok"] is False
    assert len(bad_res["exceeded"]) == 2


def test_svg_renderers_produce_valid_vectors():
    profiles = [
        {
            "sample_id": "DEMO-A1",
            "cbe_pct": -1.25,
            "sum_cation": 10.2,
            "sum_anion": 10.46,
            "status": "合格",
            "water_type": "HCO3-Ca·Mg",
            "tds": 700.0,
            "tds_estimated": False,
            "pH": 7.2,
            "cation_pct": {"Ca": 50.0, "Mg": 30.0, "Na+K": 20.0},
            "anion_pct": {"HCO3+CO3": 65.0, "SO4": 20.0, "Cl": 15.0},
            "gibbs_cat_ratio": 0.28,
            "gibbs_ani_ratio": 0.19,
            "gb14848": {"summary": "所测 3 项均在 III 类参考限值内", "exceeded": [], "ok": True},
        }
    ]
    piper = hi.render_piper_svg(profiles)
    gibbs = hi.render_gibbs_svg(profiles)
    cbe = hi.render_cbe_balance_svg(profiles)
    assert "<svg" in piper and "DEMO-A1" in piper
    assert "<svg" in gibbs and "DEMO-A1" in gibbs
    assert "<svg" in cbe and "DEMO-A1" in cbe


def test_build_html_report_includes_all_sections():
    profiles = [
        {
            "sample_id": "S-01",
            "cbe_pct": 6.8,
            "sum_cation": 12.0,
            "sum_anion": 10.47,
            "status": "警告",
            "water_type": "Cl-Na",
            "tds": 1200.0,
            "tds_estimated": False,
            "pH": 7.4,
            "cation_pct": {"Ca": 15.0, "Mg": 10.0, "Na+K": 75.0},
            "anion_pct": {"HCO3+CO3": 20.0, "SO4": 20.0, "Cl": 60.0},
            "gibbs_cat_ratio": 0.83,
            "gibbs_ani_ratio": 0.75,
            "gb14848": {"summary": "超出 III 类参考：TDS=1200.00 (>1000.0 mg/L)", "exceeded": ["TDS"], "ok": False},
        }
    ]
    doc = rg.build_html_report(
        project_name="演示项目",
        batch_name="demo.xlsx",
        actor="tester",
        profiles=profiles,
        qc_findings=[{"rule_id": "QC-1", "sample_id": "S-01", "status": "warning", "message": "CBE 偏高"}],
        ai_diagnosis="建议复核 Cl 与 HCO3 滴定结果。",
        object_id="obj12345",
        revision_id="rev98765",
    )
    assert "<!DOCTYPE html>" in doc
    assert "演示项目" in doc
    assert "Piper 三线图" in doc
    assert "Gibbs 图" in doc
    assert "Cl-Na" in doc
    assert "建议复核 Cl 与 HCO3 滴定结果。" in doc
    assert "obj12345" in doc


def test_water_standard_switches_between_groundwater_and_surface():
    gw = hi.evaluate_water_standard({"pH": 8.8, "NO3": 60.0}, "地下水")
    assert gw["ok"] is False
    assert "GB/T 14848" in gw["standard"]

    sw = hi.evaluate_water_standard({"pH": 8.8, "NO3": 60.0}, "地表水")
    assert sw["ok"] is False
    assert "GB 3838" in sw["standard"]


def test_assess_data_quality_scores_and_bias():
    profiles = [
        {"sample_id": "A1", "cbe_pct": 1.2, "status": "合格", "tds": 500.0, "tds_estimated": False,
         "meq": {"Ca": 2, "Mg": 1, "Na": 1, "K": 0.1, "HCO3": 3, "SO4": 0.5, "Cl": 0.5}},
        {"sample_id": "A2", "cbe_pct": -6.5, "status": "警告", "tds": 620.0, "tds_estimated": True,
         "meq": {"Ca": 2, "Mg": 1, "Na": 1, "K": 0.1, "HCO3": 3, "SO4": 0.5, "Cl": 0.5}},
    ]
    dq = hi.assess_data_quality(profiles)
    assert dq["cbe_pass_rate"] == 50.0
    assert dq["max_abs_sample"] == "A2"
    assert dq["measured_tds_pct"] == 50.0
    assert dq["ion_coverage_pct"] == 100.0


def test_dual_verify_cbe_parses_ai_json():
    import json
    import deepseek_service as ds

    class FakeResp:
        status_code = 200
        content = json.dumps({
            "model": "deepseek-chat",
            "choices": [{"message": {"content": '```json\n{"sum_cation_meq": 10.2, "sum_anion_meq": 10.4, "cbe_pct": -0.97, "water_type": "HCO3-Ca", "steps": "ok"}\n```'}}],
        }).encode("utf-8")

    class FakeSession:
        def post(self, *args, **kwargs):
            return FakeResp()

    res = ds.dual_verify_cbe(
        "S1",
        [{"ion": "Ca", "raw_value": 100.0, "unit": "mg/L"}],
        config={"api_key": "sk-test-12345678", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
        session=FakeSession(),
    )
    assert res["ok"] is True
    assert res["data"]["cbe_pct"] == -0.97

