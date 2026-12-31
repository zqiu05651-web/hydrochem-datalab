"""批 11 验收：保护本机文件、密钥与外发授权。

全部合成数据 + 本地假服务，绝不使用真实 API key/真实数据。
期望独立判定：未授权四入口请求数=0；授权后载荷与预览一致；
端点变更未确认不发送；删密钥双址齐清且状态真实；坏配置不静默
回退；同名文件不覆盖。
"""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "app" / "interface"
BACKEND = ROOT / "app" / "hydrochem_datalab"
sys.path[:0] = [str(UI), str(BACKEND)]

import deepseek_service as ds  # noqa: E402
import workspace_runtime as wr  # noqa: E402
import workspace_ui  # noqa: E402
from application.errors import ValidationError  # noqa: E402

CFG = {"api_key": "sk-fake-b11", "base_url": ds.DEFAULT_BASE,
       "model": "deepseek-chat", "configured": True,
       "key_source": "session", "endpoint_confirmed": True}
IONS = [
    {"ion": "Na", "raw_value": 100, "raw_unit": "mg/L",
     "source_label": "原始实测（实验室自测）"},
    {"ion": "Cl", "raw_value": 90, "raw_unit": "mg/L",
     "reporting_basis": "ion"},
]
DUAL_OK = json.dumps({"sum_cation_meq": 4.35, "sum_anion_meq": 2.54,
                      "cbe_pct": 26.27, "steps": "fake"})


class FakeResp:
    def __init__(self, content="ok"):
        self.status_code = 200
        self.content = json.dumps(
            {"model": "deepseek-chat",
             "choices": [{"message": {"content": content}}]}).encode()


class FakeSession:
    def __init__(self, content="ok"):
        self.content = content
        self.calls = []

    def post(self, url, headers=None, data=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}),
                           "payload": json.loads(data.decode("utf-8"))})
        return FakeResp(self.content)


# ---------------------------------------------------------- 1 本机文件

def test_probe_never_overwrites_same_name_or_history(tmp_path, monkeypatch):
    parent = tmp_path / "chosen"
    for sub in ("项目", "导出"):
        folder = parent / "HydroChem数据" / sub
        folder.mkdir(parents=True)
        (folder / ".hydrochem_write_test").write_text("SENTINEL", encoding="utf-8")
    history = parent / "HydroChem数据" / "项目" / "旧项目" / "project.json"
    history.parent.mkdir(parents=True)
    history.write_text('{"keep": true}', encoding="utf-8")
    monkeypatch.setattr(workspace_ui, "PREFERENCES", tmp_path / "prefs.json")
    monkeypatch.setattr(workspace_ui, "PROJECTS", workspace_ui.PROJECTS)
    monkeypatch.setattr(workspace_ui, "EXPORTS", workspace_ui.EXPORTS)
    workspace_ui.set_data_root(parent)
    for sub in ("项目", "导出"):
        probe = parent / "HydroChem数据" / sub / ".hydrochem_write_test"
        assert probe.read_text(encoding="utf-8") == "SENTINEL"
    assert history.read_text(encoding="utf-8") == '{"keep": true}'


def test_corrupt_preferences_refused_before_touching_dirs(tmp_path, monkeypatch):
    prefs = tmp_path / "prefs.json"
    prefs.write_text("{corrupt", encoding="utf-8")
    monkeypatch.setattr(workspace_ui, "PREFERENCES", prefs)
    with pytest.raises(ValidationError):
        workspace_ui.set_data_root(tmp_path / "chosen")
    assert not (tmp_path / "chosen").exists()          # 未建夹
    assert prefs.read_text(encoding="utf-8") == "{corrupt"  # 原文件保留
    with pytest.raises(ValidationError):
        wr.write_local_preferences(prefs, {"data_root": "/x"})
    assert prefs.read_text(encoding="utf-8") == "{corrupt"


def test_demo_file_exclusive_and_symlink_not_followed(tmp_path):
    existing = tmp_path / "demo.xlsx"
    existing.write_bytes(b"ORIGINAL")
    with pytest.raises(ValidationError):
        wr.create_demo_file(existing)
    assert existing.read_bytes() == b"ORIGINAL"
    victim = tmp_path / "victim.xlsx"
    link = tmp_path / "link.xlsx"
    link.symlink_to(victim)
    with pytest.raises(ValidationError):
        wr.create_demo_file(link)
    assert not victim.exists()


def test_stage_uploaded_file_exclusive_basename_only(tmp_path):
    staged = wr.stage_uploaded_file("../../etc/水样.xlsx", b"DATA", tmp_path / "inputs")
    assert staged.name == "水样.xlsx"
    assert staged.read_bytes() == b"DATA"
    assert staged.parent.parent == tmp_path / "inputs"
    with pytest.raises(ValidationError):
        wr.stage_uploaded_file("..", b"x", tmp_path / "inputs")
    again = wr.stage_uploaded_file("水样.xlsx", b"DATA2", tmp_path / "inputs")
    assert again != staged and staged.read_bytes() == b"DATA"  # 同名不覆盖


def test_create_project_refuses_nonempty_history_dir(tmp_path):
    from application.service import ProjectService
    from uuid import uuid4
    root = tmp_path / "old_project"
    root.mkdir()
    (root / "project.json").write_text('{"keep": 1}', encoding="utf-8")
    with pytest.raises(ValidationError):
        ProjectService.create_project(root, actor="tester", command_id=str(uuid4()))
    assert (root / "project.json").read_text(encoding="utf-8") == '{"keep": 1}'


# ---------------------------------------------------------- 2 密钥

def test_save_preserves_other_services_and_binds_endpoint(tmp_path):
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path)}
    target = tmp_path / "deepseek_secrets.toml"
    target.write_text(
        'OTHER_SERVICE_KEY = "keep-me"\n\n[other]\n'
        'DEEPSEEK_API_KEY = "other-service-value"\napi_key = "x"\n',
        encoding="utf-8")
    ds.save_local_config("sk-fake-new", "https://proxy.example.com",
                         "deepseek-flash", 2, env=env)
    text = target.read_text(encoding="utf-8")
    assert 'OTHER_SERVICE_KEY = "keep-me"' in text
    assert 'DEEPSEEK_API_KEY = "other-service-value"' in text  # 他节同名保留
    cfg = ds.resolve_config(ds.effective_secrets(
        None, env=env, legacy_path=tmp_path / "none.toml"))
    assert cfg["api_key"] == "sk-fake-new"
    assert cfg["base_url"] == "https://proxy.example.com"
    assert cfg["endpoint_confirmed"] is True       # 保存即同批绑定
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_save_refuses_corrupt_existing_file(tmp_path):
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path)}
    target = tmp_path / "deepseek_secrets.toml"
    target.write_text("DEEPSEEK_API_KEY = [broken\nOTHER = 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ds.save_local_config("sk-fake", "", "", None, env=env)
    assert "OTHER = 1" in target.read_text(encoding="utf-8")  # 未覆盖


def test_session_only_config_never_persisted(tmp_path, monkeypatch):
    monkeypatch.delenv(ds.ENV_KEY, raising=False)
    cfg = ds.resolve_config(None, overrides={"api_key": "sk-session-fake"})
    sess = FakeSession()
    assert ds.chat("q", config=cfg, session=sess).ok
    assert not (tmp_path / "deepseek_secrets.toml").exists()
    assert list(tmp_path.iterdir()) == []          # 不点保存不落盘


def test_delete_both_locations_real_status_and_others_kept(tmp_path):
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path / "home")}
    legacy = tmp_path / "legacy.toml"
    legacy.write_text('"DEEPSEEK_API_KEY" = "sk-legacy-fake"\nOTHER = "keep"\n'
                      '[other]\nDEEPSEEK_API_KEY = "other-value"\n',
                      encoding="utf-8")
    ds.save_local_config("sk-fake-new", "", "", None, env=env)
    result = ds.delete_local_config_detailed(env=env, legacy_path=legacy)
    assert result["ok"] is True and result["removed_any"] is True
    assert [e["status"] for e in result["locations"]] == ["removed", "removed"]
    new_text = (tmp_path / "home" / "deepseek_secrets.toml").read_text(encoding="utf-8")
    assert "DEEPSEEK" not in new_text
    legacy_text = legacy.read_text(encoding="utf-8")
    assert "sk-legacy-fake" not in legacy_text      # 引号键真删掉
    assert 'OTHER = "keep"' in legacy_text
    assert "other-value" in legacy_text             # 他节同名保留
    cfg = ds.resolve_config(ds.effective_secrets(None, env=env, legacy_path=legacy))
    assert cfg["configured"] is False


def test_delete_partial_failure_reports_each_location(tmp_path):
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path / "home")}
    ds.save_local_config("sk-fake", "", "", None, env=env)
    legacy = tmp_path / "legacy.toml"
    legacy.mkdir()                                  # 旧位置是文件夹，必失败
    result = ds.delete_local_config_detailed(env=env, legacy_path=legacy)
    assert result["ok"] is False                    # 不假报成功
    assert result["locations"][0]["status"] == "removed"
    assert result["locations"][1]["status"] == "failed"
    assert result["locations"][1]["error"]
    with pytest.raises(RuntimeError):
        ds.delete_local_config(env=env, legacy_path=legacy)


def test_corrupt_new_config_no_silent_legacy_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv(ds.ENV_KEY, raising=False)
    monkeypatch.delenv(ds.ENV_BASE, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    (home / "deepseek_secrets.toml").write_text("DEEPSEEK_API_KEY = [broken\n",
                                               encoding="utf-8")
    legacy = tmp_path / "legacy.toml"
    legacy.write_text('DEEPSEEK_API_KEY = "sk-legacy-fake"\n', encoding="utf-8")
    env = {"HYDROCHEM_DATA_HOME": str(home)}
    merged, errors = ds.read_local_config_status(env, legacy_path=legacy)
    assert merged == {} and errors                  # 不回退旧 key
    cfg = ds.resolve_config(ds.effective_secrets(None, env=env, legacy_path=legacy))
    assert cfg["configured"] is False and cfg["config_error"]
    sess = FakeSession()
    r = ds.chat("q", config=cfg, session=sess)
    assert r.ok is False and r.error_kind == "config_error"
    assert sess.calls == []                         # 请求数为零
    # 环境变量密钥不受坏文件影响
    monkeypatch.setenv(ds.ENV_KEY, "sk-env-fake")
    cfg_env = ds.resolve_config(ds.effective_secrets(None, env=env, legacy_path=legacy))
    assert cfg_env["key_source"] == "env"
    assert ds.chat("q", config=cfg_env, session=FakeSession()).ok


def test_endpoint_change_requires_reconfirmation(tmp_path, monkeypatch):
    monkeypatch.delenv(ds.ENV_KEY, raising=False)
    monkeypatch.delenv(ds.ENV_BASE, raising=False)
    # 保存的 key + 会话覆盖陌生端点：未确认零请求
    cfg = ds.resolve_config({"DEEPSEEK_API_KEY": "sk-saved-fake"},
                            overrides={"base_url": "https://evil.example.com"})
    sess = FakeSession()
    r = ds.chat("q", config=cfg, session=sess)
    assert r.ok is False and r.error_kind == "endpoint_unconfirmed"
    assert sess.calls == []
    # 勾选确认后（endpoint_confirmed_for）才发送，且发往确认地址
    cfg2 = ds.resolve_config(
        {"DEEPSEEK_API_KEY": "sk-saved-fake"},
        overrides={"base_url": "https://proxy.example.com",
                   "endpoint_confirmed_for": "https://proxy.example.com"})
    sess2 = FakeSession()
    assert ds.chat("q", config=cfg2, session=sess2).ok
    assert sess2.calls[0]["url"] == "https://proxy.example.com/chat/completions"
    # 手改已保存文件的端点（确认标记不匹配）：未确认零请求
    env = {"HYDROCHEM_DATA_HOME": str(tmp_path)}
    target = ds.save_local_config("sk-fake", "https://proxy.example.com",
                                  "", None, env=env)
    target.write_text(target.read_text(encoding="utf-8").replace(
        'DEEPSEEK_BASE_URL = "https://proxy.example.com"',
        'DEEPSEEK_BASE_URL = "https://evil.example.com"'), encoding="utf-8")
    cfg3 = ds.resolve_config(ds.effective_secrets(
        None, env=env, legacy_path=tmp_path / "none.toml"))
    assert cfg3["endpoint_confirmation_required"] is True
    sess3 = FakeSession()
    assert ds.chat("q", config=cfg3, session=sess3).ok is False
    assert sess3.calls == []
    # 环境变量成对设置视为用户本机确认
    monkeypatch.setenv(ds.ENV_KEY, "sk-env-fake")
    monkeypatch.setenv(ds.ENV_BASE, "https://proxy.example.com")
    cfg4 = ds.resolve_config(None)
    assert cfg4["endpoint_confirmed"] is True


# ---------------------------------------------------------- 3 外发授权

def test_dual_verify_unauthorized_zero_authorized_matches_preview():
    preview = ds.dual_verify_preview("S1", IONS, config=CFG, runs=2)
    assert preview["fields"][0]["ions"][0]["source_label"]
    sess = FakeSession(DUAL_OK)
    r = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, runs=2,
                                 preview=preview, authorization=None,
                                 require_authorization=True)
    assert r["ok"] is False and r["error_kind"] == "unauthorized_send"
    assert sess.calls == []                         # 未授权请求数=0
    r2 = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess, runs=2,
                                  preview=preview,
                                  authorization=preview["digest"],
                                  require_authorization=True)
    assert r2["ok"] is True and len(sess.calls) == 2
    for call in sess.calls:                         # 载荷与预览一致
        assert call["payload"]["messages"] == preview["messages"]
        assert call["payload"]["model"] == preview["model"]
        assert call["url"].startswith(preview["endpoint"])
    # 次数与预览不一致同样零请求
    sess3 = FakeSession(DUAL_OK)
    r3 = ds.dual_verify_cbe_multi("S1", IONS, config=CFG, session=sess3, runs=3,
                                  preview=preview,
                                  authorization=preview["digest"],
                                  require_authorization=True)
    assert r3["ok"] is False and sess3.calls == []


@pytest.mark.parametrize("kind", ["ai_diagnosis", "paper_draft"])
def test_summary_and_draft_entries_unauthorized_zero(kind):
    summary = ds.format_analysis_summary(
        "合成项目", "demo.xlsx",
        cbe_rows=[{"sample_id": "S1", "cbe_pct": -1.0, "sum_cation": 10.0,
                   "sum_anion": 10.2, "status": "合格"}])
    preview = ds.chat_preview(kind, "请解读", config=CFG,
                              summary=ds.redact_summary(summary),
                              fields=[{"sample_ids": ["S1"]}])
    sess = FakeSession()
    r = ds.chat("请解读", config=CFG, summary=ds.redact_summary(summary),
                session=sess, preview=preview, authorization=None,
                require_authorization=True)
    assert r.ok is False and r.error_kind == "unauthorized_send"
    assert sess.calls == []
    r2 = ds.chat("请解读", config=CFG, summary=ds.redact_summary(summary),
                 session=sess, preview=preview,
                 authorization=preview["digest"], require_authorization=True)
    assert r2.ok is True
    assert sess.calls[0]["payload"]["messages"] == preview["messages"]
    # 确认后改摘要：与预览不一致，零请求
    sess3 = FakeSession()
    r3 = ds.chat("请解读", config=CFG, summary="被改过的摘要", session=sess3,
                 preview=preview, authorization=preview["digest"],
                 require_authorization=True)
    assert r3.ok is False and sess3.calls == []


def test_assistant_entry_context_preview_and_isolation_wiring():
    history = [{"role": "user", "content": "旧问题"},
               {"role": "assistant", "content": "旧回答"}]
    preview = ds.context_preview("assistant_chat", config=CFG, history=history,
                                 summary="合成摘要",
                                 fields=[{"history_turns": 2}])
    sess = FakeSession()
    r = ds.chat("新问题", config=CFG, history=history, summary="合成摘要",
                session=sess, preview=preview, authorization=None,
                require_authorization=True)
    assert r.ok is False and sess.calls == []
    r2 = ds.chat("新问题", config=CFG, history=history, summary="合成摘要",
                 session=sess, preview=preview,
                 authorization=preview["digest"], require_authorization=True)
    assert r2.ok is True
    sent = sess.calls[0]["payload"]["messages"]
    assert sent[:-1] == preview["context_messages"]   # 上下文与预览一致
    assert sent[-1] == {"role": "user", "content": "新问题"}
    page9 = (UI / "pages" / "9_DeepSeek_AI助手.py").read_text(encoding="utf-8-sig")
    assert "ds_context_key" in page9                  # 切换项目隔离上下文
    assert "上一项目的对话历史与导入摘要已清空" in page9


def test_all_ui_send_sites_require_authorization():
    ui = (UI / "workspace_ui.py").read_text(encoding="utf-8")
    page9 = (UI / "pages" / "9_DeepSeek_AI助手.py").read_text(encoding="utf-8-sig")
    page12 = (UI / "pages" / "12_论文初稿.py").read_text(encoding="utf-8")
    for src in (ui, page9, page12):
        assert "require_authorization=True" in src
        assert "外发预览" in src
        assert "我已核对以上实际发送字段" in src
    assert ui.count("require_authorization=True") == 3   # 诊断+单+批量
    assert "端点变更须重新确认" in page9
    assert "delete_local_config_detailed" in page9
    assert "ds_verified_endpoint" in page9


def test_summary_truncation_coverage_always_shown():
    rows = [{"sample_id": "S%03d-%s" % (i, "x" * 200), "cbe_pct": 1.0,
             "sum_cation": 10.0, "sum_anion": 10.0, "status": "合格"}
            for i in range(100)]
    findings = [{"rule_id": "R%d" % i, "sample_id": "S1", "status": "warning",
                 "message": "m" * 50} for i in range(80)]
    summary = ds.format_analysis_summary("P", "B", cbe_rows=rows,
                                         qc_findings=findings)
    assert len(summary) <= ds.MAX_SUMMARY_CHARS
    assert "样品展示 40/100 个" in summary
    assert "QC 展示 25/80 项" in summary
    assert "截断" in summary and "未发送" in summary
    msgs = ds.build_messages("q", summary="y" * 30000)
    assert "截断说明" in msgs[1]["content"] and "30000" in msgs[1]["content"]
    hist = [{"role": "user", "content": "x"} for _ in range(30)]
    msgs2 = ds.build_messages("q", history=hist, max_history=8)
    assert "历史截断说明" in msgs2[1]["content"] and "30 轮" in msgs2[1]["content"]
