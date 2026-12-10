"""最终版契约测试（2026-12-08）：六项收口改动的离线契约。

覆盖：
1. 侧边栏收起空白修复的 CSS（零槽位规则 + 1240 放宽保留）；
2. 左侧「扩展功能」区：入口注册三页、侧边栏分组与状态文案；
3. 论文初稿：数字清单（程序算、带来源）、提示组装、页三态
   （无结果指引 / 无 Key 禁用 / 假服务生成初稿+下载）；
4. API 配置搬家：保存→新位置、旧位置回退读、删除两处皆净、
   effective_secrets 合并优先级、页 9 委托契约；
5. 报告批量汇总文字按实际次数参数化（r3 遗留修复）。

次数 (1,2,3) 的服务层契约在 test_dual_verify_runs_r3.py（已更新）；
扩展调用点 PROGRAM_HOME 契约在 test_extension_program_home_r41.py
（已更新）。全部离线，不发真实请求。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # src/
UI = ROOT / "app" / "interface"
BACKEND = ROOT / "app" / "hydrochem_datalab"
sys.path[:0] = [str(UI), str(BACKEND)]

import deepseek_service as ds  # noqa: E402
import writing_rules as wr  # noqa: E402
import academic_charts_ext as ace  # noqa: E402
import phreeqc_si_ext as pse  # noqa: E402
import report_generator as rg  # noqa: E402
import workspace_theme  # noqa: E402


# ---------------------------------------------------------------- 1) CSS

def test_sidebar_collapse_zero_slot_rule():
    css = workspace_theme.CSS
    # 收起状态（1.58 前端在侧边栏 section 上给 aria-expanded="false"）
    # 必须有 !important 的零槽位规则，压过主题自身的 265/285 宽度规则
    assert 'section[data-testid="stSidebar"][aria-expanded="false"]' in css
    # 取独立规则块（行首的 section 选择器），不是 :has() 里的引用
    collapsed = css.split('\nsection[data-testid="stSidebar"][aria-expanded="false"] {', 1)[1]
    collapsed = collapsed.split('}', 1)[0]
    assert 'min-width:0!important' in collapsed
    assert 'max-width:0!important' in collapsed
    # 第二层保留：收起时正文放宽到 1240px；展开基准 980px 不变
    assert 'max-width:1240px' in css
    assert '[data-testid="stMainBlockContainer"] {max-width:980px' in css


# ------------------------------------------------------- 2) 侧边栏扩展功能区

def test_app_workspace_registers_three_extension_pages():
    src = (UI / "app_workspace.py").read_text(encoding="utf-8")
    assert "'🧩 扩展功能'" in src or '"🧩 扩展功能"' in src or "🧩 扩展功能" in src
    for fname, title in (("10_学术图件.py", "学术图件（论文用）"),
                         ("11_饱和指数SI.py", "饱和指数 SI"),
                         ("12_论文初稿.py", "论文初稿")):
        assert f"pages/{fname}" in src
        assert title in src
        assert (UI / "pages" / fname).is_file()
    # 三项状态文案都出现在侧边栏代码中
    assert "_extension_status_captions" in src
    assert "PROGRAM_HOME" in src  # 状态检测走程序根目录，不走 APP_HOME


def test_extension_status_labels():
    assert ace.status_label("ready").startswith("🟢")
    assert ace.status_label("venv_missing").startswith("🟡")
    assert ace.status_label("absent").startswith("⚪")
    assert pse.status_label("ready").startswith("🟢")
    assert pse.status_label("exe_missing").startswith("🟡")
    assert pse.status_label("absent").startswith("⚪")
    assert wr.writing_status_label(True, True).startswith("🟢")
    assert wr.writing_status_label(True, False).startswith("🟡")
    assert wr.writing_status_label(False, False).startswith("⚪")


def test_workspace_results_keeps_slim_extension_hint():
    src = (UI / "workspace_ui.py").read_text(encoding="utf-8")
    assert "扩展功能" in src and "workspace_current_batch" in src
    # SI 报告集成键不变：报告仍从 phreeqc_si_runs 按 diag_key 取数
    assert "st.session_state.get('phreeqc_si_runs', {}).get(diag_key)" in src
    assert "dual_verify_batch_runs=dual_store.get(diag_key + ':batch_runs')" in src


# ------------------------------------------------------------- 3) 论文初稿

PROFILES = [
    {"sample_id": "D1", "cbe_pct": -1.42, "sum_cation": 21.60, "sum_anion": 22.23,
     "status": "合格", "water_type": "HCO3-Na", "tds": 1500.0,
     "tds_estimated": False, "tds_source": "实测", "pH": 7.8},
    {"sample_id": "D11", "cbe_pct": -5.19, "sum_cation": 6.74, "sum_anion": 7.49,
     "status": "警告", "water_type": "HCO3-Ca", "tds": 420.0,
     "tds_estimated": False, "tds_source": "实测", "pH": 7.5},
    {"sample_id": "D24", "cbe_pct": 0.85, "sum_cation": 3.10, "sum_anion": 3.05,
     "status": "合格", "water_type": "HCO3-Na", "tds": 210.0,
     "tds_estimated": True, "tds_source": "估算", "pH": 7.1},
]

SI_RESULT = {"rows": [{"样品编号": "D1", "Calcite": 0.4321, "Dolomite": 1.2345,
                       "Gypsum": -1.9876, "Halite": -6.5432, "标记": ""}],
             "provenance": {"version": "3.8.6-17100", "database": "phreeqc.dat",
                            "temperature_c": 25.0}}


def _inv_map(inv):
    return {item["项目"]: item["数值"] for item in inv}


def test_number_inventory_is_program_computed():
    inv = wr.build_number_inventory(PROFILES, SI_RESULT)
    m = _inv_map(inv)
    assert m["样品数"] == "3"
    assert m["CBE 合格率"].startswith("66.7%")
    assert m["平均 |CBE|"] == "2.49%"
    assert m["最大 |CBE| 样品"].startswith("D11")
    assert m["主导水化学类型"].startswith("HCO3-Na")
    assert "方解石 SI 范围" in m and m["方解石 SI 范围"] == "0.4321"
    # 每项必须带来源
    assert all(item["来源"] for item in inv)
    # 不给 SI 时不得出现 SI 条目
    m2 = _inv_map(wr.build_number_inventory(PROFILES))
    assert "方解石 SI 范围" not in m2


def test_writing_prompt_carries_rules_and_inventory():
    prompt = wr.build_writing_prompt("摘要文本", wr.build_number_inventory(PROFILES))
    assert "只用给定数字" in prompt and "[TODO:" in prompt
    assert "CBE" in prompt and "数字清单" in prompt
    assert "摘要文本" in prompt
    assert "图件不是证据本身" in prompt


def _apptest_page(fname):
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(UI / "pages" / fname), default_timeout=60)


def test_extension_pages_guidance_without_batch():
    for fname in ("10_学术图件.py", "11_饱和指数SI.py", "12_论文初稿.py"):
        at = _apptest_page(fname).run()
        assert not at.exception, fname
        assert at.info and "尚未有已核验的批次结果" in at.info[0].value, fname


def _seed_batch(at):
    at.session_state["workspace_current_batch"] = {
        "state_key": "proj:batch:obj", "profiles": PROFILES,
        "project_name": "演示项目", "batch_name": "demo.xlsx", "region": "皇甫川"}
    return at


def test_writing_page_no_key_disables_generate():
    at = _seed_batch(_apptest_page("12_论文初稿.py")).run()
    assert not at.exception
    buttons = [b for b in at.button if "生成论文初稿" in b.label]
    assert len(buttons) == 1 and buttons[0].disabled is True
    assert any("未配置 DeepSeek API Key" in i.value for i in at.info)


def test_writing_page_generates_draft_with_mocked_service(monkeypatch):
    def fake_chat(question, *, config=None, **kwargs):
        assert "数字清单" in question  # 提示必须带程序数字清单
        return ds.ChatResult(ok=True, text="## 方法\n草稿方法段。\n## 结果\n草稿结果段。",
                             model="deepseek-flash", elapsed_ms=10)
    monkeypatch.setattr(ds, "chat", fake_chat)
    at = _seed_batch(_apptest_page("12_论文初稿.py"))
    at.session_state["ds_overrides"] = {"api_key": "sk-fake-test-key",
                                        "model": "deepseek-flash"}
    at = at.run()
    assert not at.exception
    buttons = [b for b in at.button if "生成论文初稿" in b.label]
    assert len(buttons) == 1 and buttons[0].disabled is False
    at = buttons[0].click().run()
    assert not at.exception
    md = "\n".join(m.value for m in at.markdown)
    assert "草稿结果段" in md
    # AppTest 的 download_button 元素在 Streamlit 1.58 测试 API 中尚不存在
    # （1.68 才有）；有该 API 时断言下载按钮，无则跳过这一条（环境差异）。
    dls = getattr(at, "download_button", None)
    if dls is not None:
        assert len(dls) == 1
        assert "数字清单" in dls[0].label
    # 会话里存下的初稿必须带程序数字清单（不是模型文本）
    draft = at.session_state["writing_drafts"]["proj:batch:obj"]
    assert any(item["项目"] == "CBE 合格率" for item in draft["inventory"])


# ------------------------------------------------------------- 4) 配置搬家

def test_config_save_load_delete_roundtrip(tmp_path):
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path)}
    target = ds.save_local_config("sk-abc123456", "", "deepseek-flash", 2, env=env)
    assert target == tmp_path / "deepseek_secrets.toml" and target.is_file()
    cfg = ds.resolve_config(ds.effective_secrets(None, env=env))
    assert cfg["api_key"] == "sk-abc123456"
    assert cfg["model"] == "deepseek-flash" and cfg["dual_verify_runs"] == 2
    removed, new_path = ds.delete_local_config(env=env, legacy_path=tmp_path / "none.toml")
    assert removed is True and new_path == target
    assert "DEEPSEEK" not in target.read_text(encoding="utf-8")
    cfg2 = ds.resolve_config(ds.effective_secrets(None, env=env))
    assert cfg2["configured"] is False


def test_config_legacy_fallback_and_delete_both(tmp_path):
    legacy = tmp_path / "legacy_secrets.toml"
    legacy.write_text('DEEPSEEK_API_KEY = "sk-legacy999"\nOTHER_KEY = "keep"\n',
                      encoding="utf-8")
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path / "home")}
    # 只有旧位置有配置 → 读得到（升级兼容）
    got = ds.read_local_config(env, legacy_path=legacy)
    assert got.get("DEEPSEEK_API_KEY") == "sk-legacy999"
    # 新位置保存后优先于旧位置
    ds.save_local_config("sk-new111222", "", "", None, env=env)
    got2 = ds.read_local_config(env, legacy_path=legacy)
    assert got2.get("DEEPSEEK_API_KEY") == "sk-new111222"
    # 删除 → 两处皆净，其他服务条目保留
    removed, _ = ds.delete_local_config(env, legacy_path=legacy)
    assert removed is True
    assert "DEEPSEEK" not in legacy.read_text(encoding="utf-8")
    assert "OTHER_KEY" in legacy.read_text(encoding="utf-8")
    assert "DEEPSEEK" not in (tmp_path / "home" / "deepseek_secrets.toml").read_text(encoding="utf-8")


def test_effective_secrets_precedence():
    base = {"DEEPSEEK_API_KEY": "sk-from-streamlit", "OTHER": "x"}
    merged = ds.effective_secrets(base, env={"HYDROCHEM_DATA_HOME": "/nonexistent-hc-dir"},
                                  legacy_path=Path("/nonexistent-legacy.toml"))
    assert merged["DEEPSEEK_API_KEY"] == "sk-from-streamlit"  # 无本机文件时原样
    assert merged["OTHER"] == "x"


def test_page9_delegates_to_service_store():
    page = (UI / "pages" / "9_DeepSeek_AI助手.py").read_text(encoding="utf-8-sig")
    assert "ds.save_local_config" in page
    assert "ds.delete_local_config" in page
    assert "ds.effective_secrets" in page
    assert "'.streamlit' / 'secrets.toml'" not in page.replace(
        "程序目录 .streamlit/secrets.toml", "")  # 旧写入路径已移除（注释提及除外）


# ------------------------------------------------- 5) 报告次数文字参数化

BATCH_ROWS = [{"样品编号": "D1", "软件 ΣC": 21.6, "AI ΣC": 21.5, "ΔΣC": 0.1,
               "软件 ΣA": 22.2, "AI ΣA": 22.1, "ΔΣA": 0.1, "软件 CBE%": -1.42,
               "AI CBE%": -1.50, "ΔCBE": 0.08, "分级": "一致", "CBE极差": 0.2,
               "一致率%": 98.4, "采用": "采用", "异常值排除": "", "结论": "一致"}]

REPORT_PROFILES = [{
    "sample_id": "D1", "cbe_pct": -1.42, "sum_cation": 21.6, "sum_anion": 22.23,
    "status": "合格", "water_type": "HCO3-Na", "tds": 1500.0,
    "tds_estimated": False, "pH": 7.8,
    "cation_pct": {"Ca": 20.0, "Mg": 15.0, "Na+K": 65.0},
    "anion_pct": {"HCO3+CO3": 70.0, "SO4": 20.0, "Cl": 10.0},
    "gb14848": {},
}]


def _report(runs):
    return rg.build_html_report(
        project_name="演示项目", batch_name="demo.xlsx", actor="tester",
        profiles=REPORT_PROFILES, dual_verify_batch=BATCH_ROWS,
        dual_verify_batch_runs=runs)


def test_report_batch_text_follows_runs():
    html2 = _report(2)
    assert "独立演算 2 次" in html2
    assert "独立演算 5 次" not in html2
    html5 = _report(5)
    assert "独立演算 5 次" in html5 and "其余 4 次" in html5
    html_none = _report(None)
    assert "独立演算 5 次" not in html_none  # 未知次数不写死数字
