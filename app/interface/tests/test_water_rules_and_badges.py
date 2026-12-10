"""多水体规则、TDS/EC 来源徽章、删 Key 与 raw_unit 契约的前端单元测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INTERFACE = HERE.parent
sys.path.insert(0, str(INTERFACE))
sys.path.insert(0, str(INTERFACE.parent / "hydrochem_datalab"))

import deepseek_service as ds  # noqa: E402
import hydrochem_insights as hi  # noqa: E402
import report_generator as rg  # noqa: E402
import water_rules as wr  # noqa: E402


def test_default_rules_cover_handoff_examples():
    resolved = wr.resolve_water_bodies(
        ["GW-01", "ZK3", "SW-2", "R7", "DW-1", "XX-9"], wr.DEFAULT_RULES, {})
    assert resolved["GW-01"]["water_body"] == "地下水"
    assert resolved["ZK3"]["water_body"] == "地下水"
    assert resolved["SW-2"]["water_body"] == "地表水"
    assert resolved["R7"]["water_body"] == "地表水"
    assert resolved["DW-1"]["water_body"] == "饮用水"
    assert resolved["XX-9"]["water_body"] == "地下水"  # 默认回退
    assert resolved["GW-01"]["standard"] == "GB/T 14848-2017 III类"
    assert resolved["SW-2"]["standard"] == "GB 3838-2002 III类"
    assert resolved["DW-1"]["standard"] == "GB 5749-2022"


def test_rule_priority_manual_over_later_over_earlier():
    rules = [
        {"match_type": "前缀", "pattern": "A", "water_body": "地表水"},
        {"match_type": "前缀", "pattern": "A", "water_body": "饮用水"},
    ]
    resolved = wr.resolve_water_bodies(["A1"], rules, {})
    assert resolved["A1"]["water_body"] == "饮用水"  # 后定义优先
    resolved = wr.resolve_water_bodies(["A1"], rules, {"A1": "地下水"})
    assert resolved["A1"]["water_body"] == "地下水"  # 手动覆盖最高
    assert resolved["A1"]["source"] == "手动覆盖"


def test_match_types_keyword_regex_interval():
    assert wr.match_rule("XX-LAKE-3", {"match_type": "关键词", "pattern": "LAKE", "water_body": "地表水"})
    assert wr.match_rule("ZK2024-5", {"match_type": "正则", "pattern": r"^ZK\d{4}", "water_body": "地下水"})
    assert not wr.match_rule("ZK-5", {"match_type": "正则", "pattern": r"^ZK\d{4}", "water_body": "地下水"})
    assert wr.match_rule("S12", {"match_type": "区间", "pattern": "1-50", "water_body": "地表水"})
    assert not wr.match_rule("S99", {"match_type": "区间", "pattern": "1-50", "water_body": "地表水"})
    assert not wr.match_rule("S1", {"match_type": "正则", "pattern": "[", "water_body": "地表水"})


def test_remove_deepseek_secrets_preserves_other_services(tmp_path):
    target = tmp_path / "secrets.toml"
    target.write_text(
        'DEEPSEEK_API_KEY = "sk-should-be-removed"\n'
        'OTHER_SERVICE_KEY = "keep-me"\n'
        'DEEPSEEK_BASE_URL = "https://api.deepseek.com"\n'
        '\n[other]\n'
        'token = "keep-too"\n',
        encoding="utf-8")
    assert ds.remove_deepseek_secrets(target) is True
    text = target.read_text(encoding="utf-8")
    assert "DEEPSEEK" not in text
    assert "keep-me" in text and "keep-too" in text
    # 无 DeepSeek 条目时返回 False 且不改文件
    assert ds.remove_deepseek_secrets(target) is False
    assert ds.remove_deepseek_secrets(tmp_path / "missing.toml") is False


def test_remove_deepseek_secrets_drops_deepseek_table(tmp_path):
    target = tmp_path / "secrets.toml"
    target.write_text('[deepseek]\napi_key = "x"\n\n[mine]\nkey = "y"\n', encoding="utf-8")
    assert ds.remove_deepseek_secrets(target) is True
    text = target.read_text(encoding="utf-8")
    assert "deepseek" not in text and '"y"' in text


def test_assess_data_quality_includes_ec_and_remediation():
    profiles = [
        {"sample_id": "A1", "cbe_pct": 1.0, "status": "合格", "tds": 500.0, "tds_estimated": False,
         "EC": 800.0, "meq": {"Ca": 2, "Mg": 1, "Na": 1, "K": 0.1, "HCO3": 3, "SO4": 0.5, "Cl": 0.5}},
        {"sample_id": "A2", "cbe_pct": -12.0, "status": "不合格", "tds": 620.0, "tds_estimated": True,
         "EC": None, "meq": {"Ca": 2, "Mg": 1, "Na": 1, "HCO3": 3, "Cl": 0.5}},
    ]
    dq = hi.assess_data_quality(profiles)
    assert dq["measured_ec_pct"] == 50.0
    assert dq["measured_tds_pct"] == 50.0
    assert dq["remediation"], "应给出分级整改建议"
    assert any(r["level"] == "高" and "A2" in r["text"] for r in dq["remediation"])


def _profile(**kw):
    base = {
        "sample_id": "S-01", "cbe_pct": 1.0, "sum_cation": 10.0, "sum_anion": 9.8,
        "status": "合格", "water_type": "HCO3-Ca", "water_body": "地表水",
        "tds": 500.0, "tds_estimated": False, "tds_source": "实测",
        "EC": 780.0, "ec_source": "实测", "pH": 7.2,
        "cation_pct": {"Ca": 50.0, "Mg": 30.0, "Na+K": 20.0},
        "anion_pct": {"HCO3+CO3": 65.0, "SO4": 20.0, "Cl": 15.0},
        "gibbs_cat_ratio": 0.28, "gibbs_ani_ratio": 0.19,
        "gb14848": hi.evaluate_water_standard({"pH": 7.2}, "地表水"),
    }
    base.update(kw)
    return base


def test_report_badges_distinguish_measured_and_estimated():
    doc = rg.build_html_report(
        project_name="P", batch_name="b.xlsx", actor="t",
        profiles=[_profile(),
                  _profile(sample_id="S-02", tds_source="估算", tds_estimated=True, EC=None, ec_source=None)],
        water_body="地下水 1 · 地表水 1")
    assert "实测" in doc and "估算" in doc and "缺失" in doc
    assert "地表水" in doc and "GB 3838-2002" in doc
    assert "实测 EC 覆盖率" in doc


def test_charts_use_literature_annotations():
    profiles = [_profile()]
    piper = hi.render_piper_svg(profiles)
    gibbs = hi.render_gibbs_svg(profiles)
    cbe = hi.render_cbe_balance_svg(profiles)
    assert "Piper, 1944" in piper and "①" in piper
    assert "Gibbs, 1970" in gibbs and "回飞镖" in gibbs
    assert "ΣC" in cbe and "ΣA" in cbe  # 阳阴离子 meq 对比子图


def test_dual_verify_uses_raw_unit_not_default():
    captured = {}

    class FakeResp:
        status_code = 200
        content = json.dumps({
            "model": "deepseek-chat",
            "choices": [{"message": {"content": '{"sum_cation_meq": 1, "sum_anion_meq": 1, "cbe_pct": 0, "water_type": "HCO3-Ca", "steps": "ok"}'}}],
        }).encode("utf-8")

    class FakeSession:
        def post(self, url, headers=None, data=None, timeout=None):
            captured["payload"] = data.decode("utf-8")
            return FakeResp()

    res = ds.dual_verify_cbe(
        "S1",
        [{"ion": "EC", "raw_value": 780.0, "raw_unit": "µS/cm"},
         {"ion": "Ca", "raw_value": 40.0, "raw_unit": "mg/L"}],
        config={"api_key": "sk-test-12345678", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
        session=FakeSession())
    assert res["ok"] is True
    sent_text = json.dumps(json.loads(captured["payload"]), ensure_ascii=False)
    assert "780.0 µS/cm" in sent_text
    assert "上游未提供单位" not in sent_text
