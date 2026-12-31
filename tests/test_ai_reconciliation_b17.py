"""批 17（任务 17 AI 机械对账及采纳判据，验收 K9）契约测试。

四层：格式 / 内部自洽 / 与程序参考值机械对账 / 跨轮稳定性。
全部合成数据 + 离线假响应，不真实 API、不真实数据。期望独立判定：
参考 ΣC=6.0031、ΣA=4.9986、CBE=+9.13%（Ca 80.2/Na 46/HCO3 305 mg/L
手算 meq 见 test_dual_verify_breakdown）。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))
sys.path.insert(0, str(HERE))

from test_dual_verify_v41 import CFG, IONS, ScriptedSession, _json  # noqa: E402
from test_dual_verify_breakdown import FULL_BD, _json_bd  # noqa: E402

import deepseek_service as ds  # noqa: E402
import writing_rules as wr  # noqa: E402

REF = {"sample_id": "S1", "sum_cation_meq": 6.0031, "sum_anion_meq": 4.9986,
       "cbe_pct": 9.13,
       "ions": [{"ion": "Ca", "meq_per_l": 4.0022},
                {"ion": "Na", "meq_per_l": 2.0009},
                {"ion": "HCO3", "meq_per_l": 4.9986}]}
GOOD = _json_bd(6.0031, 4.9986, 9.13, FULL_BD)


def _scaled_bd(factor):
    return [{**e, "mg_per_l": e["mg_per_l"] * factor,
             "meq_per_l": e["meq_per_l"] * factor} for e in FULL_BD]


# ---------- K9-1 算术不自洽：ΣC=10/ΣA=5/CBE=0% 不得通过 ----------
def test_k9_arithmetic_inconsistent_rejected():
    bad = _json(10, 5, 0)  # 重算应为 +33.33%
    r = ds.dual_verify_cbe("S1", IONS, config=CFG,
                           session=ScriptedSession([bad]),
                           software_reference={**REF, "cbe_pct": 0})
    assert r["ok"] is False and r["error_kind"] == "arithmetic_invalid"
    assert "算术不自洽" in r["error"]
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=ScriptedSession([bad] * 3),
        runs=3, software_cbe=0, software_reference={**REF, "cbe_pct": 0})
    assert res["ok"] is False and res["adopted"] is False
    assert len(res["runs"]) == 3 and len(res["invalid_runs"]) == 3  # 失败轮保留
    assert res["planned_runs"] == 3 and res["actual_requests"] == 3


# ---------- K9-2 两侧同乘 2 保留比值，单次与连续三次均不得通过 ----------
def test_k9_both_sides_doubled_rejected_single_and_triple():
    doubled = _json_bd(12.0062, 9.9972, 9.13, _scaled_bd(2))
    doubled_no_bd = _json(12.0062, 9.9972, 9.13)
    for reply in (doubled, doubled_no_bd):
        for runs in (1, 3):
            res = ds.dual_verify_cbe_multi(
                "S1", IONS, config=CFG,
                session=ScriptedSession([reply] * runs), runs=runs,
                software_cbe=9.13, software_reference=REF)
            assert res["ok"] is False and res["adopted"] is False
            assert res["error_kind"] == "reconciliation_invalid"
            assert "同比例扩大" in res["error"]


def test_task_example_totals_doubled():
    # 任务给定数：9.1175→18.2350、9.3350→18.6700、CBE 均 −1.1786%
    ref = {"sample_id": "SYN", "sum_cation_meq": 9.1175,
           "sum_anion_meq": 9.3350, "cbe_pct": -1.1786, "ions": []}
    reply = _json(18.2350, 18.6700, -1.1786)
    for runs in (1, 3):
        res = ds.dual_verify_cbe_multi(
            "SYN", IONS, config=CFG, session=ScriptedSession([reply] * runs),
            runs=runs, software_cbe=-1.1786, software_reference=ref)
        assert res["adopted"] is False and res["ok"] is False


# ---------- 总量对但逐离子错 / 当量错 / 单位错 / 样品错 ----------
def test_total_right_per_ion_wrong_rejected():
    bd = copy.deepcopy(FULL_BD)
    # Ca/Na meq 互换，mg 同步改到与 meq×当量自洽，总量不变
    bd[0].update(meq_per_l=2.0009, mg_per_l=2.0009 * 20.039)
    bd[1].update(meq_per_l=4.0022, mg_per_l=4.0022 * 22.99)
    r = ds.dual_verify_cbe("S1", IONS, config=CFG,
                           session=ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, bd)]),
                           software_reference=REF)
    assert r["ok"] is False and "逐离子" in r["error"]


def test_eq_weight_unit_and_sample_mismatch_rejected():
    bd = copy.deepcopy(FULL_BD)
    bd[0]["eq_weight"] = 40.078  # 忘了除价态
    bd[0]["mg_per_l"] = bd[0]["meq_per_l"] * 40.078
    r = ds.dual_verify_cbe("S1", IONS, config=CFG,
                           session=ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, bd)]),
                           software_reference=REF)
    assert r["ok"] is False and "等效权重" in r["error"]
    bd2 = copy.deepcopy(FULL_BD)
    bd2[0]["unit"] = "mmol/L"
    r2 = ds.dual_verify_cbe("S1", IONS, config=CFG,
                            session=ScriptedSession([_json_bd(6.0031, 4.9986, 9.13, bd2)]),
                            software_reference=REF)
    assert r2["ok"] is False and "单位" in r2["error"]
    r3 = ds.dual_verify_cbe("S1", IONS, config=CFG,
                            session=ScriptedSession([GOOD]),
                            software_reference={**REF, "sample_id": "OTHER"})
    assert r3["ok"] is False and "样品" in r3["error"]


# ---------- K9-3 缺逐离子清单：标未完成复核，不算已核对 ----------
def test_k9_missing_breakdown_incomplete_not_adopted():
    reply = _json(6.0031, 4.9986, 9.13)  # 数值全对但无清单（旧格式）
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=ScriptedSession([reply] * 3),
        runs=3, software_cbe=9.13, software_reference=REF)
    assert res["ok"] is True  # 旧格式可查看
    assert res["data"]["sum_cation_meq"] == 6.0031
    assert res["verification_status"] == "incomplete"
    assert res["reconciled"] is False
    assert res["adopted"] is False
    assert res["adopt_reason"] == "incomplete_reconciliation"
    assert any("缺逐离子清单" in x for x in res["incomplete_reasons"])


def test_reconciled_adopted_and_single_run_label_kept():
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=ScriptedSession([GOOD] * 3),
        runs=3, software_cbe=9.13, software_reference=REF)
    assert res["adopted"] is True and res["verification_status"] == "reconciled"
    assert res["planned_runs"] == 3 and res["actual_requests"] == 3
    one = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=ScriptedSession([GOOD]),
        runs=1, software_cbe=9.13, software_reference=REF)
    assert one["adopted"] is True and one["adopt_reason"] == "single_run"
    assert one["stability"] == "single"  # V=1 口径不变


def test_stable_but_reference_mismatch_rejected_explicitly():
    # 三轮完全一致（稳定）但整体放大 5%：稳定性≠正确性
    reply = _json_bd(6.3033, 5.2485, 9.13, _scaled_bd(1.05))
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=ScriptedSession([reply] * 3),
        runs=3, software_cbe=9.13, software_reference=REF)
    assert res["adopted"] is False
    assert "与程序参考值不符" in res["error"]


def test_one_mismatch_run_invalid_others_adopted():
    bad = _json_bd(12.0062, 9.9972, 9.13, _scaled_bd(2))
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG,
        session=ScriptedSession([GOOD, bad, GOOD]), runs=3,
        software_cbe=9.13, software_reference=REF)
    assert res["adopted"] is True and res["n_runs"] == 2
    assert len(res["invalid_runs"]) == 1 and res["invalid_runs"][0]["run"] == 2
    assert res["runs"][1]["ok"] is False  # 失败轮保留


# ---------- NaN/Inf 不进摘要与判级 ----------
def test_nan_inf_rejected_and_excluded():
    for bad_val in (float("nan"), float("inf")):
        r = ds.dual_verify_cbe(
            "S1", IONS, config=CFG,
            session=ScriptedSession([_json(bad_val, 4.9986, 9.13)]),
            software_reference=REF)
        assert r["ok"] is False
    assert ds.dual_grade(float("nan")) is None
    assert ds.dual_grade(float("inf")) is None
    summary = ds.format_analysis_summary(
        "P", "B", cbe_rows=[{"sample_id": "S", "cbe_pct": float("nan"),
                             "sum_cation": float("inf"), "sum_anion": 1.0,
                             "status": "合格", "tds": float("nan"),
                             "EC_us_cm": float("inf")}])
    assert "nan" not in summary.lower() and "inf" not in summary.lower()
    inv = wr.build_number_inventory(
        [{"sample_id": "S", "cbe_pct": float("nan"), "sum_cation": float("inf"),
          "sum_anion": 1.0, "status": "合格", "tds": float("nan"),
          "pH": float("inf"), "EC": 100.0, "water_type": "HCO3-Ca"}])
    text = wr.inventory_to_markdown(inv)
    assert "nan" not in text.lower() and "inf" not in text.lower()


# ---------- K9-4 拒绝/超时/限流分类，计划≠实际，不影响本地结果 ----------
class _Resp:
    def __init__(self, status, body=b"{}", headers=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}


class _StatusSession:
    def __init__(self, resp):
        self.resp = resp
        self.calls = 0

    def post(self, *a, **k):
        self.calls += 1
        return self.resp


def test_error_classification_and_redaction():
    key = CFG["api_key"]
    r = ds.chat("hi", config=CFG, session=_StatusSession(
        _Resp(429, json.dumps({"error": {"message": f"slow {key}"}}).encode(),
              {"Retry-After": "7"})))
    assert r.error_kind == "rate_limit" and r.retry_after_s == 7.0
    assert r.request_count == 1 and key not in r.error
    r = ds.chat("hi", config=CFG, session=_StatusSession(_Resp(401)))
    assert r.error_kind == "auth"
    r = ds.chat("hi", config=CFG, session=_StatusSession(_Resp(402)))
    assert r.error_kind == "billing"
    r = ds.chat("hi", config=CFG, session=_StatusSession(
        _Resp(400, json.dumps({"error": {"message": key}}).encode())))
    assert r.error_kind == "bad_request" and key not in r.error


def test_auth_and_rate_limit_stop_remaining_planned_vs_actual():
    for status, kind in ((401, "auth"), (429, "rate_limit")):
        sess = _StatusSession(_Resp(status, headers={"Retry-After": "3"}))
        ref_before = copy.deepcopy(REF)
        res = ds.dual_verify_cbe_multi(
            "S1", IONS, config=CFG, session=sess, runs=3,
            software_cbe=9.13, software_reference=REF)
        assert res["ok"] is False and res["adopted"] is False
        assert res["error_kind"] == kind
        assert res["planned_runs"] == 3 and res["actual_requests"] == 1
        assert sess.calls == 1  # 不继续 hammer
        assert REF == ref_before  # 本地正式结果/项目数据不变


class _FlakySession:
    """第 1 次超时，其后返回好回复。"""

    def __init__(self):
        self.calls = 0
        self.good = ScriptedSession([GOOD] * 2)

    def post(self, *a, **k):
        self.calls += 1
        if self.calls == 1:
            raise requests.exceptions.Timeout("t")
        return self.good.post(*a, **k)


def test_timeout_run_retained_others_reconcile():
    sess = _FlakySession()
    res = ds.dual_verify_cbe_multi(
        "S1", IONS, config=CFG, session=sess, runs=3,
        software_cbe=9.13, software_reference=REF)
    assert res["planned_runs"] == 3 and res["actual_requests"] == 3
    assert res["runs"][0]["ok"] is False
    assert res["runs"][0]["error_kind"] == "timeout"
    assert res["n_runs"] == 2 and res["adopted"] is True
    assert res["verification_status"] == "reconciled"


def test_ui_wiring_passes_reference_and_incomplete_wording():
    ui = (HERE.parent / "app" / "interface" / "workspace_ui.py").read_text(
        encoding="utf-8")
    assert ui.count("software_reference=_software_reference(") == 2
    assert "未完成复核" in ui and "不算已核对" in ui
    report = (HERE.parent / "app" / "interface"
              / "report_generator.py").read_text(encoding="utf-8")
    assert "未完成复核（缺逐离子清单或旧格式，不算已核对）" in report
