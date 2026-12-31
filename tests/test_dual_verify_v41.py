"""批 17 注：假回复三元组已改为算术自洽（ΣA 由 ΣC 与 CBE 反解），
原夹具 ΣC/ΣA/CBE 互不一致正是批 17 内部自洽层要拦截的情形；
各场景的 CBE 极差/中位数/稳定性意图不变。
v4.1 双重验证契约测试：等效权重表 prompt、temperature 策略、单位拦截、
一致分级、5 次中位数 + 分层稳定性闸 + 采用闸。全部离线假 session。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))

import deepseek_service as ds  # noqa: E402

CFG = {"api_key": "sk-test-12345678", "base_url": "https://api.deepseek.com",
       "model": "deepseek-chat"}

IONS = [{"ion": "Ca", "raw_value": 80.2, "raw_unit": "mg/L"},
        {"ion": "HCO3", "raw_value": 305.0, "raw_unit": "mg/L"},
        {"ion": "Na", "raw_value": 46.0, "raw_unit": "mg/L"}]


class FakeResp:
    def __init__(self, content):
        self.status_code = 200
        self.content = json.dumps({
            "model": "deepseek-chat",
            "choices": [{"message": {"content": content}}],
        }).encode("utf-8")


class ScriptedSession:
    """每次 post 依次返回预置的 JSON 文本，并记录 payload。"""

    def __init__(self, contents):
        self.contents = list(contents)
        self.payloads = []

    def post(self, url, headers=None, data=None, timeout=None):
        self.payloads.append(json.loads(data.decode("utf-8")))
        idx = min(len(self.payloads) - 1, len(self.contents) - 1)
        return FakeResp(self.contents[idx])


def _json(c, a, cbe):
    return json.dumps({"sum_cation_meq": c, "sum_anion_meq": a, "cbe_pct": cbe, "steps": "s"})


def test_prompt_has_eq_table_grouping_precision_and_temp0():
    sess = ScriptedSession([_json(4.0, 5.0, -11.11)])
    res = ds.dual_verify_cbe("S1", IONS, config=CFG, session=sess)
    assert res["ok"] is True
    payload = sess.payloads[0]
    assert payload["temperature"] == 0
    text = json.dumps(payload["messages"], ensure_ascii=False)
    assert "等效权重" in text and "20.039" in text  # Ca: 40.078/2
    assert "阳离子（计入 ΣC）" in text and "阴离子（计入 ΣA）" in text
    assert "至少 4 位小数" in text
    assert "water_type" not in text and "舒卡列夫" not in text


def test_chat_default_temperature_stays_03():
    sess = ScriptedSession(["你好"])
    res = ds.chat("hi", config=CFG, session=sess)
    assert res.ok is True
    assert sess.payloads[0]["temperature"] == 0.3


def test_missing_unit_intercepts_without_sending():
    sess = ScriptedSession([_json(1, 1, 0)])
    ions = [{"ion": "Ca", "raw_value": 80.2},  # 无任何单位
            {"ion": "Na", "raw_value": 46.0, "raw_unit": "mg/L"}]
    res = ds.dual_verify_cbe("S1", ions, config=CFG, session=sess)
    assert res["ok"] is False
    assert res["error_kind"] == "missing_unit"
    assert res["missing_units"] == [{"sample_id": "S1", "ion": "Ca"}]
    assert sess.payloads == []  # 一次都没有发送
    res_m = ds.dual_verify_cbe_multi("S1", ions, config=CFG, session=sess)
    assert res_m["ok"] is False and res_m["error_kind"] == "missing_unit"
    assert sess.payloads == []


def test_dual_grade_boundaries():
    assert ds.dual_grade(0.2) == "一致"
    assert ds.dual_grade(0.21) == "近似一致"
    assert ds.dual_grade(1.0) == "近似一致"
    assert ds.dual_grade(1.01) == "差异"
    assert ds.dual_grade(None) is None


def test_multi_median_spread_and_temp03():
    sess = ScriptedSession([_json(8.0, 9.1858, -6.9), _json(8.1, 9.2262, -6.5),
                            _json(8.1, 9.2448, -6.6), _json(8.2, 9.3214, -6.4),
                            _json(8.1, 9.2355, -6.55)])
    res = ds.dual_verify_cbe_multi("GW-01", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["ok"] is True and res["n_runs"] == 5
    assert res["median"]["cbe_pct"] == -6.55
    assert abs(res["spread_cbe"] - 0.5) < 1e-9
    assert res["stability"] == "stable" and res["adopted"] is True
    assert all(p["temperature"] == 0.3 for p in sess.payloads)


def test_multi_unstable_by_relative_spread():
    # ΣC 五次值相对极差 > 3%（绝对极差 0.9 / 中位数 8.1 ≈ 11%）
    sess = ScriptedSession([_json(7.6, 9.2, -9.5), _json(8.5, 9.1899, -3.9),
                            _json(8.1, 9.2448, -6.6), _json(8.1, 9.2448, -6.6),
                            _json(8.1, 9.2448, -6.6)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.6)
    assert res["adopted"] is False and res["adopt_reason"] == "spread_too_large"
    assert res["stability"] == "unstable"
    assert any("ΣC 相对极差" in t for t in res["stability_triggers"])


def test_multi_cbe_gate_tiered_by_mineralization():
    # 稀样品：(ΣC+ΣA) 中位数 ≈ 3.0 < 4，CBE 极差 0.8 ≤ 放宽阈值 1.0 → 稳定
    sess = ScriptedSession([_json(1.48, 1.6994, -6.9), _json(1.5, 1.6949, -6.1),
                            _json(1.5, 1.7086, -6.5), _json(1.49, 1.6904, -6.3),
                            _json(1.5, 1.7051, -6.4)])
    res = ds.dual_verify_cbe_multi("DIL", IONS, config=CFG, session=sess, software_cbe=-6.4)
    assert res["cbe_spread_gate"] == 1.0
    assert res["stability"] == "stable" and res["adopted"] is True
    # 高矿化度：同样的 CBE 极差 0.8 > 阈值 0.5 → 不稳定
    sess2 = ScriptedSession([_json(8.0, 9.1858, -6.9), _json(8.1, 9.1524, -6.1),
                             _json(8.1, 9.2262, -6.5), _json(8.05, 9.1325, -6.3),
                             _json(8.1, 9.2, -6.4)])
    res2 = ds.dual_verify_cbe_multi("CONC", IONS, config=CFG, session=sess2, software_cbe=-6.4)
    assert res2["cbe_spread_gate"] == 0.5
    # v4.3 规则变更（用户定版）：该场景只有 CBE 极差一条触发，排除最离群的
    # -6.9 后其余 4 次极差 0.4 ≤ 0.5 判稳 → 改为排除异常值后采用；
    # 5 次原始口径仍可在 *_full 字段看到不稳定。原 v4.1 断言（unstable /
    # 不采用）已被新规则取代，见 tests/test_dual_verify_v43.py。
    assert res2["stability"] == "stable" and res2["adopted"] is True
    assert res2["adopt_reason"] == "outlier_excluded"
    assert res2["stability_triggers_full"]


def test_multi_delta_gate_marks_not_adopted():
    # 五次高度一致（稳定），但中位数与软件差 2.0 > 1.0 → 差异闸不采用
    sess = ScriptedSession([_json(8.6, 9.4199, -4.55)] * 5)
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["stability"] == "stable"
    assert res["adopted"] is False and res["adopt_reason"] == "delta_too_large"
