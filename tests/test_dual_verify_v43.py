"""v4.3 双重验证契约测试：稳定性闸放宽——排除 1 次异常值后以其余 4 次
按同一分层判据重判。全部离线假 session，复用 v4.1 测试的脚手架。"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))
sys.path.insert(0, str(HERE))

from test_dual_verify_v41 import CFG, IONS, ScriptedSession, _json  # noqa: E402

import deepseek_service as ds  # noqa: E402


def test_outlier_excluded_and_adopted_with_fields():
    # 4 次正常 + 1 次离群（第 3 次）：5 次整体不稳，排除离群后其余 4 次判稳
    sess = ScriptedSession([_json(8.1, 9.2, -6.55), _json(8.1, 9.25, -6.6),
                            _json(12.0, 9.2, 12.9),
                            _json(8.05, 9.2, -6.5), _json(8.1, 9.2, -6.58)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["ok"] is True
    assert res["adopted"] is True and res["adopt_reason"] == "outlier_excluded"
    assert res["exclusion_attempted"] is True
    assert res["excluded_index"] == 2
    assert res["excluded_run"] == {"sum_cation_meq": 12.0, "sum_anion_meq": 9.2, "cbe_pct": 12.9}
    # 采用口径 = 其余 4 次中位数
    assert abs(res["median"]["cbe_pct"] - (-6.565)) < 1e-9
    assert abs(res["data"]["cbe_pct"] - (-6.565)) < 1e-9
    assert res["stability"] == "stable"
    # 原始 5 次口径另存备查，且离散度大于采用口径
    assert res["spread_cbe_full"] > res["spread_cbe"]
    assert res["stability_triggers_full"]
    assert "已排除 1 次异常值" in res["exclusion_note"]
    assert "第 3 次" in res["exclusion_note"] and "+12.90%" in res["exclusion_note"]


def test_two_outliers_cannot_be_excluded_stays_unadopted():
    # 两次离群方向相反：排除任意一次，其余 4 次仍含另一次离群 → 不稳
    sess = ScriptedSession([_json(8.1, 9.2, -6.55), _json(12.0, 9.2, 12.9),
                            _json(8.1, 9.2, -6.6), _json(5.0, 9.2, -22.0),
                            _json(8.1, 9.2, -6.5)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["adopted"] is False and res["adopt_reason"] == "spread_too_large"
    assert res["stability"] == "unstable"
    assert res["exclusion_attempted"] is True
    assert res["excluded_run"] is None and res["excluded_index"] is None
    assert "仍不稳定" in res["exclusion_note"]


def test_exclusion_does_not_bypass_delta_gate():
    # 4 次稳定但系统性偏离软件 + 1 次离群：排除离群后判稳，
    # 但中位数与软件 |ΔCBE| = 2.02 > 1.0 → 差异闸仍不采用
    sess = ScriptedSession([_json(8.6, 9.0, -4.55)] * 4 + [_json(12.0, 9.0, 14.0)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["excluded_run"] is not None
    assert res["adopted"] is False and res["adopt_reason"] == "delta_too_large"


def test_stable_five_runs_no_exclusion_attempted():
    sess = ScriptedSession([_json(8.0, 9.2, -6.9), _json(8.1, 9.3, -6.5),
                            _json(8.1, 9.2, -6.6), _json(8.2, 9.3, -6.4),
                            _json(8.1, 9.25, -6.55)])
    res = ds.dual_verify_cbe_multi("GW-01", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["adopted"] is True and res["adopt_reason"] == ""
    assert res["exclusion_attempted"] is False
    assert res["excluded_run"] is None and res["excluded_index"] is None
    assert res["exclusion_note"] == ""


def test_exclusion_picks_candidate_farthest_from_full_median():
    # CBE 五次：-6.55×3、-6.05、-7.00；全集极差 0.95 > 0.5 触发。
    # 排除 -6.05（其余极差 0.45）或排除 -7.00（其余极差 0.50）都能通过；
    # 两者与全集中位数 -6.55 的偏离分别为 0.50、0.45 → 应选偏离最大的 -6.05（第 4 次）。
    sess = ScriptedSession([_json(8.1, 9.2, -6.55), _json(8.1, 9.2, -6.55),
                            _json(8.1, 9.2, -6.55), _json(8.1, 9.2, -6.05),
                            _json(8.1, 9.2, -7.00)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, software_cbe=-6.57)
    assert res["adopted"] is True and res["adopt_reason"] == "outlier_excluded"
    assert res["excluded_index"] == 3
    assert res["excluded_run"]["cbe_pct"] == -6.05
    assert abs(res["median"]["cbe_pct"] - (-6.55)) < 1e-9
