"""r3 契约测试：双重验证每样品次数可由用户设置（成本控制）。

背景：次数原硬编码 5。deepseek-chat 全批 25 样品约 ¥0.3，但思考模型
（deepseek-flash / deepseek-reasoner）单次 token 消耗大得多、总费用
不可预测，用户要求能自己设次数。要点：
- 次数经 DeepSeek 配置同一条链解析（会话覆盖 → 环境变量 → secrets），
  与模型/Key 存同一处（本机配置文件的 DEEPSEEK_DUAL_VERIFY_RUNS）；
- 退化口径：有效 0 → all_runs_invalid；有效 1 → 只过差异闸、
  adopt_reason="single_run"、stability="single"；有效 2 → 均值中位数
  + 同套稳定性判据、无异常值排除；有效 ≥ 4 才尝试异常值排除。
全部离线假 session，复用 v4.1 脚手架。

最终版更新（2026-12-08，用户定版）：可选次数由 (1,3,5,7,9) 改为
(1,2,3)、默认由 5 改为 3（成本上限 = 样品数 × 3）；此前存过的 5/7/9
经 normalize 收敛到 3。聚合函数的 V≥4 排除等语义保留（界面不可达），
相关退化口径测试（显式传 runs=4 等）不变。本文件中钉默认/选项的
断言已按新口径更新，属预期连带修改，交付报告中披露。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))
sys.path.insert(0, str(HERE))

from test_dual_verify_v41 import CFG, IONS, ScriptedSession, _json  # noqa: E402
from test_dual_verify_breakdown import FULL_BD_MG, IONS_MG, NO_MG_BD, _json_bd  # noqa: E402

import deepseek_service as ds  # noqa: E402

GOOD = _json(8.1, 9.2, -6.55)  # 与 software_cbe=-6.57 的 Δ=0.02


# ---------- 次数设置：解析与持久化 ----------

def test_normalize_runs_options():
    for ok in (1, 2, 3):
        assert ds.normalize_dual_verify_runs(ok) == ok
        assert ds.normalize_dual_verify_runs(str(ok)) == ok
    # 旧档位 5/7/9 与一切非法值一律收敛到默认 3（最终版口径）
    for bad in (0, 4, 5, 6, 7, 8, 9, 10, -3, "x", "", None):
        assert ds.normalize_dual_verify_runs(bad) == 3
    assert ds.DUAL_VERIFY_RUNS_DEFAULT == 3
    assert ds.DUAL_VERIFY_RUNS_OPTIONS == (1, 2, 3)


def test_resolve_config_runs_chain(monkeypatch):
    for var in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
                "DEEPSEEK_DUAL_VERIFY_RUNS"):
        monkeypatch.delenv(var, raising=False)
    # 缺省 → 3
    assert ds.resolve_config(secrets=None)["dual_verify_runs"] == 3
    # secrets（本机配置文件）→ 2
    assert ds.resolve_config(
        secrets={"DEEPSEEK_DUAL_VERIFY_RUNS": "2"})["dual_verify_runs"] == 2
    # secrets 里的旧值 7 → 收敛到 3（升级兼容，不报错）
    assert ds.resolve_config(
        secrets={"DEEPSEEK_DUAL_VERIFY_RUNS": "7"})["dual_verify_runs"] == 3
    # secrets 非法值 → 回退 3
    assert ds.resolve_config(
        secrets={"DEEPSEEK_DUAL_VERIFY_RUNS": "4"})["dual_verify_runs"] == 3
    # 环境变量优先于 secrets
    monkeypatch.setenv("DEEPSEEK_DUAL_VERIFY_RUNS", "1")
    assert ds.resolve_config(
        secrets={"DEEPSEEK_DUAL_VERIFY_RUNS": "2"})["dual_verify_runs"] == 1
    # 会话覆盖优先于环境变量
    cfg = ds.resolve_config(secrets=None, overrides={"dual_verify_runs": 3})
    assert cfg["dual_verify_runs"] == 3


def test_runs_setting_lives_with_deepseek_config_store(tmp_path):
    # 与 Key 同一个 secrets.toml：删除已保存的 DeepSeek 配置时次数一并清除，
    # 其他服务的条目保留（remove_deepseek_secrets 是该存储的清理入口）。
    target = tmp_path / "secrets.toml"
    target.write_text(
        'DEEPSEEK_API_KEY = "sk-x"\n'
        'DEEPSEEK_DUAL_VERIFY_RUNS = "3"\n'
        'OTHER_SERVICE_KEY = "keep-me"\n', encoding="utf-8")
    assert ds.remove_deepseek_secrets(target) is True
    text = target.read_text(encoding="utf-8")
    assert "DEEPSEEK_DUAL_VERIFY_RUNS" not in text
    assert "OTHER_SERVICE_KEY" in text


def test_ui_and_config_page_wiring():
    ui = (HERE.parent / "app" / "interface" / "workspace_ui.py").read_text(encoding="utf-8")
    assert "每样品验证次数" in ui
    assert "本次将调用 API" in ui                      # 单样品成本提示
    assert "个样品 × 每样品" in ui and "次 API 调用" in ui  # 批量成本提示
    assert ui.count("runs=_dv_runs") == 2               # 单样品与批量都传次数
    page = (HERE.parent / "app" / "interface" / "pages"
            / "9_DeepSeek_AI助手.py").read_text(encoding="utf-8")
    assert "双重验证每样品次数" in page
    # 最终版：页 9 的保存/删除改为委托 deepseek_service 的本机配置存储
    # （数据主目录），DEEPSEEK_DUAL_VERIFY_RUNS 的落盘在服务层同一处。
    assert "save_local_config" in page and "delete_local_config" in page
    service = (HERE.parent / "app" / "interface"
               / "deepseek_service.py").read_text(encoding="utf-8")
    assert "DEEPSEEK_DUAL_VERIFY_RUNS" in service       # 与 Key 存同一文件


# ---------- 退化口径 ----------

def test_config_default_drives_three_runs():
    # 用户可见默认 = 配置链默认（DUAL_VERIFY_RUNS_DEFAULT = 3）；应用层
    # 总是显式把配置值传给聚合函数。聚合函数自身的默认参数 5 是其既有
    # 契约（v4.1/v4.3/breakdown 测试钉住），不在本次改档范围。
    sess = ScriptedSession([GOOD] * 3)
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=ds.DUAL_VERIFY_RUNS_DEFAULT,
                                   software_cbe=-6.57)
    assert len(sess.payloads) == 3
    assert res["n_runs"] == 3 and res["adopted"] is True
    assert res["adopt_reason"] == "" and res["stability"] == "stable"


def test_single_run_adopts_via_delta_gate_with_label():
    sess = ScriptedSession([GOOD])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=1, software_cbe=-6.57)
    assert len(sess.payloads) == 1
    assert res["ok"] is True and res["n_runs"] == 1
    assert res["adopted"] is True and res["adopt_reason"] == "single_run"
    assert res["stability"] == "single"  # 未做稳定性判定，不得报 stable
    assert res["exclusion_attempted"] is False


def test_single_run_delta_gate_rejects():
    sess = ScriptedSession([_json(8.1, 9.2, 3.0)])  # 与软件 Δ=9.57 > 1.0
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=1, software_cbe=-6.57)
    assert res["adopted"] is False and res["adopt_reason"] == "delta_too_large"
    assert res["stability"] == "single"


def test_two_runs_mean_median_and_stability():
    sess = ScriptedSession([_json(8.1, 9.2, -6.55), _json(8.1, 9.2, -6.45)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=2, software_cbe=-6.57)
    assert res["n_runs"] == 2 and res["adopted"] is True
    assert abs(res["median"]["cbe_pct"] - (-6.50)) < 1e-9  # 两次均值
    assert res["stability"] == "stable" and res["adopt_reason"] == ""
    # 不稳的一对：同套分层判据判不稳，且不做异常值排除
    sess = ScriptedSession([_json(8.1, 9.2, -6.55), _json(12.0, 9.2, 12.9)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=2, software_cbe=-6.57)
    assert res["adopted"] is False and res["adopt_reason"] == "spread_too_large"
    assert res["exclusion_attempted"] is False and res["excluded_run"] is None


def test_three_runs_stability_path_no_exclusion():
    sess = ScriptedSession([GOOD, _json(8.1, 9.2, -6.60), _json(8.1, 9.2, -6.50)])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=3, software_cbe=-6.57)
    assert res["n_runs"] == 3 and res["adopted"] is True
    assert res["stability"] == "stable" and res["exclusion_attempted"] is False


def test_four_valid_runs_exclusion_applies():
    # 3 次正常 + 1 次离群：有效 4 次整体不稳 → 排除离群后其余 3 次判稳
    sess = ScriptedSession([GOOD, _json(12.0, 9.2, 12.9), GOOD, GOOD])
    res = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess,
                                   runs=4, software_cbe=-6.57)
    assert res["n_runs"] == 4 and res["exclusion_attempted"] is True
    assert res["adopted"] is True and res["adopt_reason"] == "outlier_excluded"
    assert res["excluded_run"]["cbe_pct"] == 12.9
    assert "采用其余 3 次中位数" in res["exclusion_note"]


def test_invalid_runs_reduce_to_single_run_semantics():
    good = _json_bd(12.0847, 4.9986, 41.47, FULL_BD_MG)
    bad = _json_bd(12.0847, 4.9986, 41.47, NO_MG_BD)  # 清单缺 Mg → 无效
    sess = ScriptedSession([bad, good, bad])
    res = ds.dual_verify_cbe_multi("S1", IONS_MG, config=CFG, session=sess,
                                   runs=3, software_cbe=41.47)
    assert res["ok"] is True and res["n_runs"] == 1
    assert len(res["invalid_runs"]) == 2
    # 只剩 1 次有效 → 单次口径：只过差异闸，采用带 single_run 标注
    assert res["adopted"] is True and res["adopt_reason"] == "single_run"
    assert res["stability"] == "single"


def test_all_runs_invalid_not_adopted():
    bad = _json_bd(12.0847, 4.9986, 41.47, NO_MG_BD)
    sess = ScriptedSession([bad] * 3)
    res = ds.dual_verify_cbe_multi("S1", IONS_MG, config=CFG, session=sess, runs=3)
    assert res["ok"] is False
    assert res["adopted"] is False and res["adopt_reason"] == "all_runs_invalid"
    assert res["n_runs"] == 0 and len(res["invalid_runs"]) == 3
