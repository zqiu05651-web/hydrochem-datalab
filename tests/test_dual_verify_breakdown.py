"""双重验证逐离子清单（ion_breakdown）内部一致性校验契约测试。

背景（2026-12-08 真机实测）：deepseek-chat 对 25 个真实样品一键核算
25/25 未采用，ΣC 系统性偏低、缺口与 Mg 当量吻合。修复：prompt 要求
逐离子清单（B），解析端对账（C）——清单缺离子或逐项和与自报 ΣC/ΣA
相对差 > 0.5% 的运行判无效，不进入中位数与稳定性统计。
未带清单的旧格式回复按既有路径处理（v4.1/v4.3 契约不变）。
全部离线假 session，复用 v4.1 测试脚手架。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))
sys.path.insert(0, str(HERE))

from test_dual_verify_v41 import CFG, IONS, ScriptedSession, _json  # noqa: E402

import deepseek_service as ds  # noqa: E402

# IONS = Ca 80.2 / HCO3 305.0 / Na 46.0 mg/L
# meq: Ca 4.0022, Na 2.0009 → ΣC 6.0031；HCO3 4.9986 → ΣA 4.9986；CBE 9.13
FULL_BD = [
    {"ion": "Ca", "mg_per_l": 80.2, "eq_weight": 20.039, "meq_per_l": 4.0022},
    {"ion": "Na", "mg_per_l": 46.0, "eq_weight": 22.99, "meq_per_l": 2.0009},
    {"ion": "HCO3", "mg_per_l": 305.0, "eq_weight": 61.017, "meq_per_l": 4.9986},
]

IONS_MG = IONS + [{"ion": "Mg", "raw_value": 73.9, "raw_unit": "mg/L"}]
# Mg 73.9 mg/L → 6.0816 meq；ΣC = 12.0847，ΣA = 4.9986，CBE = 41.47
FULL_BD_MG = [
    {"ion": "Ca", "mg_per_l": 80.2, "eq_weight": 20.039, "meq_per_l": 4.0022},
    {"ion": "Na", "mg_per_l": 46.0, "eq_weight": 22.99, "meq_per_l": 2.0009},
    {"ion": "Mg", "mg_per_l": 73.9, "eq_weight": 12.153, "meq_per_l": 6.0816},
    {"ion": "HCO3", "mg_per_l": 305.0, "eq_weight": 61.017, "meq_per_l": 4.9986},
]
NO_MG_BD = [e for e in FULL_BD_MG if e["ion"] != "Mg"]


def _json_bd(c, a, cbe, bd):
    return json.dumps({"ion_breakdown": bd, "sum_cation_meq": c,
                       "sum_anion_meq": a, "cbe_pct": cbe, "steps": "s"})


def test_prompt_requires_itemized_breakdown():
    sess = ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, FULL_BD)])
    res = ds.dual_verify_cbe("S1", IONS, config=CFG, session=sess)
    assert res["ok"] is True
    text = json.dumps(sess.payloads[0]["messages"], ensure_ascii=False)
    assert "ion_breakdown" in text and "逐离子清单" in text
    assert "不得遗漏" in text and "逐项相加" in text
    assert "Na、K、Ca、Mg" in text


def test_consistent_breakdown_single_ok():
    sess = ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, FULL_BD)])
    res = ds.dual_verify_cbe("S1", IONS, config=CFG, session=sess)
    assert res["ok"] is True
    assert res["data"]["sum_cation_meq"] == 6.0031


def test_breakdown_missing_mg_is_invalid_single():
    sess = ScriptedSession([_json_bd(12.0847, 4.9986, 41.47, NO_MG_BD)])
    res = ds.dual_verify_cbe("S1", IONS_MG, config=CFG, session=sess)
    assert res["ok"] is False
    assert res["error_kind"] == "breakdown_invalid"
    assert "清单缺 Mg" in res["breakdown_problem"]


def test_breakdown_sum_mismatch_is_invalid_single():
    # 清单逐项和 6.0031，自报 ΣC 7.5000（相对差约 20% > 0.5%）
    sess = ScriptedSession([_json_bd(7.5, 4.9986, 19.98, FULL_BD)])
    res = ds.dual_verify_cbe("S1", IONS, config=CFG, session=sess)
    assert res["ok"] is False
    assert res["error_kind"] == "breakdown_invalid"
    assert "逐项和与自报 ΣC 不符" in res["breakdown_problem"]


def test_breakdown_absent_keeps_legacy_path():
    sess = ScriptedSession([_json(6.0031, 4.9986, 9.13)])
    res = ds.dual_verify_cbe("S1", IONS, config=CFG, session=sess)
    assert res["ok"] is True


def test_multi_consistent_breakdown_adopted():
    sess = ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, FULL_BD)] * 5)
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   software_cbe=9.13)
    assert res["ok"] is True and res["adopted"] is True
    assert res["n_runs"] == 5 and res["invalid_runs"] == []


def test_multi_missing_mg_run_excluded_from_stats():
    good = _json_bd(12.0847, 4.9986, 41.47, FULL_BD_MG)
    bad = _json_bd(12.0847, 4.9986, 41.47, NO_MG_BD)
    sess = ScriptedSession([good, good, bad, good, good])
    res = ds.dual_verify_cbe_multi("S1", IONS_MG, config=CFG, session=sess,
                                   software_cbe=41.47)
    assert res["ok"] is True and res["adopted"] is True
    # 无效运行不进入中位数/稳定性统计：有效次数 4，中位数仍为好运行的值
    assert res["n_runs"] == 4
    assert abs(res["median"]["sum_cation_meq"] - 12.0847) < 1e-9
    assert len(res["invalid_runs"]) == 1
    assert res["invalid_runs"][0]["run"] == 3
    assert "清单缺 Mg" in res["invalid_runs"][0]["reason"]
    # runs 明细中该次为失败且带原因
    assert res["runs"][2]["ok"] is False
    assert res["runs"][2]["error_kind"] == "breakdown_invalid"


def test_multi_all_runs_invalid_returns_failure_with_reason():
    bad = _json_bd(12.0847, 4.9986, 41.47, NO_MG_BD)
    sess = ScriptedSession([bad] * 5)
    res = ds.dual_verify_cbe_multi("S1", IONS_MG, config=CFG, session=sess)
    assert res["ok"] is False
    assert "清单缺 Mg" in res["error"]
    assert len(res["invalid_runs"]) == 5


def test_model_options_include_flash_and_pro():
    page = (HERE.parent / "app" / "interface" / "pages"
            / "9_DeepSeek_AI助手.py").read_text(encoding="utf-8")
    line = next(l for l in page.splitlines() if "model_options =" in l)
    for name in ("deepseek-chat", "deepseek-reasoner",
                 "deepseek-flash", "deepseek-v4-pro"):
        assert name in line
    assert ds.DEFAULT_MODEL == "deepseek-chat"  # 默认模型不变
