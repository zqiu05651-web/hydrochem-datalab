"""DeepSeek 辅助服务的离线单元测试。

全部使用假 session / 假响应，不联网、不需要真实 Key。
覆盖：无 Key 降级、错误 Key、超时、网络异常、正常返回、边界不外溢、Key 不外泄。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app" / "interface"))

import deepseek_service as ds  # noqa: E402


class FakeResp:
    def __init__(self, status=200, payload=None, body=None):
        self.status_code = status
        self._payload = payload
        self.content = body if body is not None else json.dumps(payload or {}).encode("utf-8")


class FakeSession:
    def __init__(self, resp=None, exc=None):
        self.resp = resp
        self.exc = exc
        self.calls = []

    def post(self, url, headers=None, data=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}),
                           "data": data, "timeout": timeout})
        if self.exc is not None:
            raise self.exc
        return self.resp


CFG = {"api_key": "sk-test-abcdefgh12345678", "base_url": "https://api.deepseek.com",
       "model": "deepseek-chat", "configured": True}


# ---------- A. 无 Key 降级 ----------

def test_no_key_returns_structured_failure_without_network():
    sess = FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "x"}}]}))
    r = ds.chat("问题", config={"api_key": "", "base_url": "", "model": ""}, session=sess)
    assert r.ok is False
    assert r.error_kind == "no_key"
    assert "DEEPSEEK_API_KEY" in r.error
    assert sess.calls == [], "无 Key 时不得发起任何网络请求"


def test_resolve_config_reports_unconfigured(monkeypatch):
    monkeypatch.delenv(ds.ENV_KEY, raising=False)
    monkeypatch.delenv(ds.ENV_BASE, raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    cfg = ds.resolve_config(secrets=None)
    assert cfg["configured"] is False
    assert cfg["key_source"] == "none"
    assert cfg["key_hint"] == "未设置"
    assert cfg["base_url"] == ds.DEFAULT_BASE
    assert cfg["model"] == ds.DEFAULT_MODEL


def test_resolve_config_reads_env(monkeypatch):
    monkeypatch.setenv(ds.ENV_KEY, "sk-env-1234567890")
    cfg = ds.resolve_config(secrets=None)
    assert cfg["configured"] is True
    assert cfg["key_source"] == "env"
    assert "sk-env-1234567890" not in json.dumps({k: v for k, v in cfg.items() if k != "api_key"})


def test_config_hint_does_not_leak_full_key(monkeypatch):
    monkeypatch.setenv(ds.ENV_KEY, "sk-verysecretvalue9988")
    cfg = ds.resolve_config(secrets=None)
    assert cfg["key_hint"] != "sk-verysecretvalue9988"
    assert "verysecret" not in cfg["key_hint"]


# ---------- B. 错误 Key ----------

@pytest.mark.parametrize("status", [401, 403])
def test_bad_key_gives_readable_error(status):
    r = ds.chat("问题", config=CFG, session=FakeSession(resp=FakeResp(status, {"error": {"message": "bad"}})))
    assert r.ok is False
    assert r.error_kind == "auth"
    assert "无效或无权限" in r.error


def test_auth_error_does_not_echo_key():
    r = ds.chat("问题", config=CFG, session=FakeSession(resp=FakeResp(401, {})))
    assert CFG["api_key"] not in r.error


# ---------- C. 超时 / 网络 ----------

def test_timeout_returns_structured_error_not_exception():
    import requests
    r = ds.chat("问题", config=CFG, timeout=5,
                session=FakeSession(exc=requests.exceptions.Timeout("boom")))
    assert r.ok is False
    assert r.error_kind == "timeout"
    assert "超时" in r.error


def test_connection_error_returns_structured_error():
    import requests
    r = ds.chat("问题", config=CFG,
                session=FakeSession(exc=requests.exceptions.ConnectionError("down")))
    assert r.ok is False
    assert r.error_kind == "network"


def test_unexpected_exception_is_swallowed():
    r = ds.chat("问题", config=CFG, session=FakeSession(exc=RuntimeError("weird")))
    assert r.ok is False
    assert r.error_kind == "network"
    assert "weird" in r.error


def test_timeout_value_is_clamped():
    sess = FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "ok"}}]}))
    ds.chat("问题", config=CFG, timeout=10_000, session=sess)
    assert sess.calls[0]["timeout"][1] <= ds.MAX_TIMEOUT


# ---------- D. 正常返回 ----------

def test_successful_call_returns_text_and_usage():
    body = {"model": "deepseek-chat", "choices": [{"message": {"content": "电荷平衡良好。"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    r = ds.chat("D1 的 CBE 是 -1.42%，正常吗？", config=CFG, session=FakeSession(resp=FakeResp(200, body)))
    assert r.ok is True
    assert "电荷平衡良好" in r.text
    assert r.model == "deepseek-chat"
    assert r.usage["prompt_tokens"] == 10


def test_request_contains_auth_header_and_system_prompt():
    sess = FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "ok"}}]}))
    ds.chat("问题", config=CFG, session=sess)
    call = sess.calls[0]
    assert call["headers"]["Authorization"].startswith("Bearer sk-test")
    sent = json.loads(call["data"].decode("utf-8"))
    assert sent["messages"][0]["role"] == "system"
    assert "辅助意见" in sent["messages"][0]["content"]
    assert sent["model"] == "deepseek-chat"


def test_empty_content_is_bad_response():
    r = ds.chat("问题", config=CFG,
                session=FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "  "}}]})))
    assert r.ok is False
    assert r.error_kind == "bad_response"


def test_malformed_json_is_bad_response():
    r = ds.chat("问题", config=CFG, session=FakeSession(resp=FakeResp(200, body=b"not json")))
    assert r.ok is False
    assert r.error_kind == "bad_response"


def test_server_error_does_not_crash():
    r = ds.chat("问题", config=CFG, session=FakeSession(resp=FakeResp(500, {})))
    assert r.ok is False
    assert r.error_kind == "server"


# ---------- E. 不自动修改数据 ----------

def test_result_has_no_side_effect_channel():
    """返回值只有一个 dataclass 字段集；不存在写盘/写状态的路径。"""
    r = ds.chat("问题", config=CFG,
                session=FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "改吧"}}]})))
    assert r.ok is True
    assert set(r.__dataclass_fields__) == {"ok", "text", "model", "usage", "elapsed_ms",
                                           "error", "error_kind"}


def test_service_does_not_import_core_or_application():
    src = Path(ds.__file__).read_text(encoding="utf-8")
    for forbidden in ("from core", "import core", "from application", "import application",
                      "from quality_service", "from batch5"):
        assert forbidden not in src, f"AI 服务不得依赖计算核心：{forbidden}"


def test_history_is_truncated():
    hist = [{"role": "user", "content": "x" * 50} for _ in range(30)]
    msgs = ds.build_messages("q", history=hist, max_history=8)
    assert len(msgs) == 1 + 8 + 1


def test_empty_question_rejected():
    r = ds.chat("   ", config=CFG, session=FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "ok"}}]})))
    assert r.ok is False
    assert r.error_kind == "bad_request"


def test_summary_is_labeled_as_user_supplied():
    out = ds.redact_summary("D1: CBE=-1.42%")
    assert "用户主动提供" in out
    assert "D1: CBE=-1.42%" in out


def test_mask_secret_redacts_known_key():
    assert "sk-secret" not in ds.mask_secret("error with sk-secret inside", "sk-secret")


# ---------- 连接测试 ----------

def test_connection_test_success():
    r = ds.test_connection(config=CFG,
                           session=FakeSession(resp=FakeResp(200, {"choices": [{"message": {"content": "正常"}}]})))
    assert r.ok is True


def test_connection_test_without_key_is_no_key():
    r = ds.test_connection(config={"api_key": ""}, session=FakeSession())
    assert r.ok is False
    assert r.error_kind == "no_key"


def test_resolve_config_overrides_take_precedence(monkeypatch):
    monkeypatch.setenv(ds.ENV_KEY, "sk-env-12345678")
    cfg = ds.resolve_config(
        secrets={"DEEPSEEK_API_KEY": "sk-sec-12345678"},
        overrides={"api_key": "sk-ui-abcdefgh", "model": "deepseek-reasoner"},
    )
    assert cfg["configured"] is True
    assert cfg["key_source"] == "session"
    assert cfg["api_key"] == "sk-ui-abcdefgh"
    assert cfg["model"] == "deepseek-reasoner"


def test_format_analysis_summary_formats_cbe_and_qc():
    summary = ds.format_analysis_summary(
        "测试项目",
        "demo.xlsx",
        cbe_rows=[{"sample_id": "S1", "cbe_pct": -1.25, "sum_cation": 10.0, "sum_anion": 10.25, "status": "合格"}],
        qc_findings=[{"rule_id": "QC-01", "sample_id": "S1", "status": "warning", "message": "TDS 偏高"}],
    )
    assert "项目：测试项目" in summary
    assert "样品 S1: CBE=-1.25%" in summary
    assert "[warning] 规则 QC-01" in summary
