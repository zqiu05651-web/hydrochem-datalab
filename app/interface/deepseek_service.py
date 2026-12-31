"""DeepSeek 辅助分析服务（可选组件）。

设计边界（必须保持）：
- 本模块**不导入**任何计算核心（core.cbe / core.consistency / application.calculation_*），
  也**不写**任何项目状态、审计记录、确认状态或数值。
- 它的唯一副作用是发起一次 HTTP 请求并返回文本。
- 返回内容只是"建议"，不构成计算结果、验证证据或验收结论。

API Key 只从环境变量或 Streamlit secrets 读取；任何日志、异常消息、返回值
都不得包含 Key 原文。
"""
from __future__ import annotations

import json
import math
import os
import statistics
import time
from dataclasses import dataclass, field

import requests

ENV_KEY = "DEEPSEEK_API_KEY"
ENV_BASE = "DEEPSEEK_BASE_URL"
DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

#: 双重验证每样品演算次数：可选值与默认值。最终版起只提供 1/2/3 三档
#: （用户定版：成本上限锁死——全批样品数 × 3 即最大调用量）；默认 3。
#: 此前存过的 5/7/9 经 normalize 自动收敛到 3，不报错。配置经
#: resolve_config 解析：会话覆盖 → 环境变量 → secrets，非法/缺失回退 3。
ENV_RUNS = "DEEPSEEK_DUAL_VERIFY_RUNS"
DUAL_VERIFY_RUNS_OPTIONS = (1, 2, 3)
DUAL_VERIFY_RUNS_DEFAULT = 3


def normalize_dual_verify_runs(value) -> int:
    """把任意来源的次数设置收敛到 DUAL_VERIFY_RUNS_OPTIONS；无效回退 3。"""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return DUAL_VERIFY_RUNS_DEFAULT
    return n if n in DUAL_VERIFY_RUNS_OPTIONS else DUAL_VERIFY_RUNS_DEFAULT

MAX_TIMEOUT = 120.0
DEFAULT_TIMEOUT = 45.0
MAX_SUMMARY_CHARS = 12000

# 系统提示词：把边界写进模型输入，而不是只写在文档里。
SYSTEM_PROMPT = """你是 HydroChem DataLab 的辅助分析助手，服务于水化学数据分析。

必须遵守：
1. 你的回答是**辅助意见**，不是正式计算结果，不能替代软件的 CBE、QC、诊断或审计结论。
2. 只讨论用户提供给你的摘要数据。不要假装看到了文件、数据库或完整项目。
3. 不确定时明确说明不确定，并指出需要用户进一步核实什么。
4. 涉及标准限值、法规、水质达标判定时，说明依据来源；没有依据就说没有。
5. 不要给出"可以直接改数值/改单位/改确认状态"之类的操作指令；数值修改必须由用户在软件内完成并留痕。
6. 用中文回答，结构清晰，简洁务实。"""


class AIConfigError(RuntimeError):
    """未配置或配置不可用。"""


class AIRequestError(RuntimeError):
    """请求失败（网络、超时、鉴权、服务端）。消息中不含 Key。"""


@dataclass
class ChatResult:
    ok: bool
    text: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)
    elapsed_ms: int = 0
    error: str = ""
    error_kind: str = ""      # no_key/auth/billing/rate_limit/timeout/network/server/bad_response/...
    status_code: int = 0      # HTTP 状态码（未发送/网络失败为 0）
    retry_after_s: float | None = None  # 429 的 Retry-After（秒），无则 None
    request_count: int = 0    # 实际发出的 HTTP 请求数（计划数由调用方另行记录）


def _clean(text) -> str:
    return str(text or "").strip()


def credential_version(api_key, source) -> str:
    """Non-secret credential version: hash of source label and key material.

    The return value is a digest only; callers must not log the key.
    """
    import hashlib
    material = f"{_clean(source)}\n{api_key or ''}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def resolve_config(secrets=None, overrides=None):
    """按 会话覆盖 → 环境变量 → secrets 的顺序解析配置。返回 dict，绝不返回 Key 片段以外的信息。

    调用方只应把 key 用于发请求，不得写日志。

    批 11 / A-01 端点绑定：非默认端点只有在确认同时绑定当前地址、
    凭据来源和非秘密凭据版本时才允许发送。保存到本机配置时写入
    DEEPSEEK_ENDPOINT_CONFIRMED、DEEPSEEK_CREDENTIAL_SOURCE 与
    DEEPSEEK_CREDENTIAL_VERSION；会话覆盖须同时带
    endpoint_confirmed_for、endpoint_confirmed_source 与
    endpoint_confirmed_version。密钥与端点都来自环境变量时视为
    本机成对设置。只确认地址、或换 Key / 换来源 / 换地址后，
    endpoint_confirmed=False，chat() 拒绝发送、请求数为零。
    """
    ov = overrides or {}
    ov_key = _clean(ov.get("api_key"))
    ov_base = _clean(ov.get("base_url"))
    ov_model = _clean(ov.get("model"))

    env_key = _clean(os.environ.get(ENV_KEY))
    env_base = _clean(os.environ.get(ENV_BASE))
    env_model = _clean(os.environ.get("DEEPSEEK_MODEL"))

    sec_key = sec_base = sec_model = sec_runs = ""
    sec_endpoint_confirmed = ""
    sec_credential_source = ""
    sec_credential_version = ""
    config_error = ""
    if secrets is not None:
        try:
            sec = secrets
            sec_key = _clean(sec.get("DEEPSEEK_API_KEY") or sec.get("deepseek_api_key"))
            sec_base = _clean(sec.get("DEEPSEEK_BASE_URL") or sec.get("deepseek_base_url"))
            sec_model = _clean(sec.get("DEEPSEEK_MODEL") or sec.get("deepseek_model"))
            sec_runs = _clean(sec.get("DEEPSEEK_DUAL_VERIFY_RUNS") or sec.get("deepseek_dual_verify_runs"))
            sec_endpoint_confirmed = _clean(sec.get("DEEPSEEK_ENDPOINT_CONFIRMED"))
            sec_credential_source = _clean(sec.get("DEEPSEEK_CREDENTIAL_SOURCE"))
            sec_credential_version = _clean(sec.get("DEEPSEEK_CREDENTIAL_VERSION"))
            config_error = _clean(sec.get("_hydrochem_config_error"))
        except Exception:
            pass  # secrets 不可用时不阻断环境变量路径

    key = ov_key or env_key or sec_key
    base = ov_base or env_base or sec_base
    model = ov_model or env_model or sec_model
    ov_runs = ov.get("dual_verify_runs")
    runs_raw = ov_runs if ov_runs not in (None, "") else (
        _clean(os.environ.get(ENV_RUNS)) or sec_runs)
    source = "session" if ov_key else ("env" if env_key else ("secrets" if sec_key else "none"))
    base_source = ("session" if ov_base else
                   ("env" if env_base else ("secrets" if sec_base else "default")))
    effective_base = base or DEFAULT_BASE
    current_version = credential_version(key, source) if key else ""
    confirmed_for = _clean(ov.get("endpoint_confirmed_for"))
    confirmed_source = _clean(ov.get("endpoint_confirmed_source"))
    confirmed_version = _clean(ov.get("endpoint_confirmed_version"))
    if not confirmed_for and base_source == "secrets":
        confirmed_for = sec_endpoint_confirmed
        confirmed_source = sec_credential_source
        confirmed_version = sec_credential_version
    bound = (confirmed_for == effective_base
             and confirmed_source == source
             and confirmed_version == current_version
             and bool(current_version))
    if effective_base == DEFAULT_BASE:
        endpoint_confirmed = True
    elif source == "env" and base_source == "env":
        endpoint_confirmed = True
    elif bound:
        endpoint_confirmed = True
    else:
        endpoint_confirmed = False

    confirmation_id = _clean(ov.get("endpoint_confirmation_id")) if bound else ""
    return {
        "api_key": key,
        "base_url": effective_base,
        "model": model or DEFAULT_MODEL,
        "dual_verify_runs": normalize_dual_verify_runs(runs_raw),
        "configured": bool(key),
        "key_source": source,
        "base_url_source": base_source,
        "credential_version": current_version,
        "endpoint_confirmed": endpoint_confirmed,
        "endpoint_confirmation_id": confirmation_id,
        # A resolved configuration is mutable. Keep the originally confirmed tuple
        # separate from the editable endpoint and recompute it on dispatch.
        "_confirmed_target": (effective_base, source, current_version, confirmation_id)
                             if endpoint_confirmed else None,
        "endpoint_confirmation_required": bool(
            effective_base != DEFAULT_BASE and not endpoint_confirmed),
        "config_error": config_error,
        "key_hint": (key[:3] + "…" + key[-2:]) if len(key) >= 8 else ("已设置" if key else "未设置"),
    }


def mask_secret(message: str, api_key: str) -> str:
    """把可能出现在第三方消息里的 Key 抹掉。"""
    if api_key and api_key in message:
        return message.replace(api_key, "***REDACTED***")
    return message


def _truncate_with_notice(text, limit=MAX_SUMMARY_CHARS):
    """超限截断必须在发送文本内明示原文长度与实际发送长度（A06），
    不得静默截断让模型（和用户）误以为看到了全文。"""
    body = _clean(text)
    if len(body) <= limit:
        return body
    marker = (f"\n【截断说明：原文共 {len(body)} 字符，本次仅发送前 "
              f"{limit} 字符以内的内容，其余未发送，不得据此推断未发送部分】")
    return body[:max(0, limit - len(marker))] + marker


def _context_messages(history=None, summary=None, max_history=8):
    """system + 历史 + 摘要（不含本次问题），与 build_messages 同口径。"""
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    turns = [t for t in (history or [])
             if t.get("role") in ("user", "assistant") and _clean(t.get("content"))]
    kept = turns[-max_history:] if max_history else []
    dropped = len(turns) - len(kept)
    for index, turn in enumerate(kept):
        content = _truncate_with_notice(turn.get("content"))
        if index == 0 and dropped > 0:
            content = (f"【历史截断说明：对话共 {len(turns)} 轮，本次仅发送最近 "
                       f"{len(kept)} 轮，更早的 {dropped} 轮未发送】\n" + content)
        msgs.append({"role": turn.get("role"), "content": content})
    if summary is not None and _clean(summary):
        msgs.append({"role": "user", "content": "以下是我主动提供的摘要（可能不完整）：\n\n"
                     + _truncate_with_notice(summary)})
    return msgs


def build_messages(question, *, history=None, summary=None, max_history=8):
    """构造消息数组。summary 是用户主动粘贴的摘要文本，不是自动读盘。"""
    if not _clean(question):
        raise ValueError("问题不能为空")
    msgs = _context_messages(history=history, summary=summary, max_history=max_history)
    msgs.append({"role": "user", "content": _clean(question)})
    return msgs


# ---------------------------------------------------------------------------
# 外发预览与授权（批 11）：预览即实际载荷，授权绑定预览摘要
#
# 四类外发入口（双重验证 / AI 一键诊断摘要 / 论文初稿 / 助手对话）
# 在界面上先展示 build_*_preview 生成的实际发送字段与完整消息文本，
# 用户勾选确认后界面才把 authorization=preview["digest"] 传给发送
# 函数；发送前逐项复算（端点/模型/消息/次数），与预览不一致或未
# 授权一律拒绝且请求数为零。助手对话的问题由用户当场输入，预览
# 绑定 system+历史+摘要上下文（context_messages），问题本身即用户
# 在输入框看到的原文。
# ---------------------------------------------------------------------------

def _preview_digest(kind, endpoint, model, runs, messages, context_messages,
                    credential_version="", key_source="", confirmation_id=""):
    import hashlib

    payload = {"kind": kind, "endpoint": endpoint, "model": model,
               "runs": runs, "messages": messages,
               "context_messages": context_messages,
               "credential_version": credential_version,
               "key_source": key_source}
    if confirmation_id:
        payload["endpoint_confirmation_id"] = confirmation_id
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _preview_version(cfg):
    # Older callers may pass a minimal local configuration without a version.
    if not cfg.get("api_key"):
        return ""
    return (_clean(cfg.get("credential_version")) or
            credential_version(cfg["api_key"], cfg.get("key_source")))


def build_send_preview(kind, *, config, messages=None, context_messages=None,
                       fields=None, runs=1):
    """生成外发预览：字段供界面展示，digest 绑定实际载荷。"""
    cfg = config or {}
    endpoint = _clean(cfg.get("base_url")) or DEFAULT_BASE
    model = _clean(cfg.get("model")) or DEFAULT_MODEL
    preview = {
        "kind": kind,
        "endpoint": endpoint,
        "model": model,
        "runs": int(runs),
        "messages": messages,
        "context_messages": context_messages,
        "fields": fields or [],
    }
    preview["digest"] = _preview_digest(
        kind, endpoint, model, preview["runs"], messages, context_messages,
        _preview_version(cfg), _clean(cfg.get("key_source")),
        _clean(cfg.get("endpoint_confirmation_id")))
    preview["credential_version"] = _preview_version(cfg)
    preview["key_source"] = _clean(cfg.get("key_source"))
    return preview


def chat_preview(kind, question, *, config, history=None, summary=None,
                 fields=None, runs=1):
    """与 chat() 完全同口径构造消息的预览（诊断/初稿等整包发送）。"""
    return build_send_preview(
        kind, config=config,
        messages=build_messages(question, history=history, summary=summary),
        fields=fields, runs=runs)


def context_preview(kind, *, config, history=None, summary=None, fields=None):
    """助手对话预览：绑定上下文，问题为用户当场输入的原文。"""
    return build_send_preview(
        kind, config=config,
        context_messages=_context_messages(history=history, summary=summary),
        fields=fields, runs=1)


def _authorization_problem(preview, authorization, *, config, messages,
                           require_authorization):
    """返回拒绝原因或 None。未授权/预览与实际载荷不一致时零请求。"""
    if preview is None:
        if require_authorization:
            return "未取得外发授权（未展示预览并确认），已阻止发送，未发起任何请求。"
        return None
    if not authorization or authorization != preview.get("digest"):
        return "外发授权与预览不一致（未确认或确认后内容已变化），已阻止发送，未发起任何请求。"
    cfg = config or {}
    endpoint = _clean(cfg.get("base_url")) or DEFAULT_BASE
    model = _clean(cfg.get("model")) or DEFAULT_MODEL
    version = _preview_version(cfg)
    source = _clean(cfg.get("key_source"))
    if preview.get("context_messages") is not None:
        actual_context = messages[:-1]
        digest = _preview_digest(preview.get("kind"), endpoint, model,
                                 preview.get("runs", 1), None, actual_context,
                                 version, source, _clean(cfg.get("endpoint_confirmation_id")))
    else:
        digest = _preview_digest(preview.get("kind"), endpoint, model,
                                 preview.get("runs", 1), messages, None,
                                 version, source, _clean(cfg.get("endpoint_confirmation_id")))
    if digest != preview.get("digest"):
        return ("实际发送内容与已确认预览不一致（端点/模型/消息已变化），"
                "已阻止发送，未发起任何请求；请重新核对预览并确认。")
    return None


def chat(question, *, config=None, history=None, summary=None, timeout=DEFAULT_TIMEOUT,
         session=None, retries=0, temperature=None, preview=None,
         authorization=None, require_authorization=False):
    """发起一次对话请求。任何异常都转成 ChatResult(ok=False)，不向外抛。

    retries 默认 0：不静默重试，避免重复计费与不可复现的行为。
    temperature 默认 None → 沿用历史默认 0.3；需要可复现结果的调用方
    （如双重验证单次模式）显式传 0，不得借此改动其他调用的温度。

    批 11 发送前三道门（任一不过请求数为零）：本机配置损坏时不使用
    文件来源密钥；非默认端点未与密钥同批确认时不发送；界面入口传
    require_authorization=True 时必须带与预览摘要一致的授权。
    """
    cfg = dict(config or resolve_config())
    key = cfg.get("api_key") or ""
    if not key:
        if cfg.get("config_error"):
            return ChatResult(
                ok=False, error_kind="config_error",
                error="本机 DeepSeek 配置文件已损坏，未使用其中（或旧位置）的密钥，"
                      "也未静默回退旧配置：" + str(cfg["config_error"])
                      + "。请修复或删除该文件后重新配置；环境变量/会话内填写的密钥不受影响。")
        return ChatResult(ok=False, error="未配置 DeepSeek API Key。请设置环境变量 "
                          f"{ENV_KEY} 或 Streamlit secrets。", error_kind="no_key")
    if cfg.get("key_source") == "secrets" and cfg.get("config_error"):
        return ChatResult(
            ok=False, error_kind="config_error",
            error="本机 DeepSeek 配置文件已损坏，已阻止使用文件来源密钥发送："
                  + str(cfg["config_error"]))
    base_url = _clean(cfg.get("base_url")) or DEFAULT_BASE
    source = _clean(cfg.get("key_source"))
    actual_version = credential_version(key, source)
    target = (base_url, source, actual_version, _clean(cfg.get("endpoint_confirmation_id")))
    if (("credential_version" in cfg and cfg["credential_version"] != actual_version)
            or ("_confirmed_target" in cfg and cfg["_confirmed_target"] != target)
            or (base_url != DEFAULT_BASE and (
                cfg.get("endpoint_confirmed") is not True
                or cfg.get("credential_version") != actual_version
                or cfg.get("_confirmed_target") != target))):
        return ChatResult(
            ok=False, error_kind="endpoint_unconfirmed",
            error="接口地址、凭据版本或来源尚未与当前 API Key 同批确认，"
                  "已阻止发送（未发起任何请求）。请在「AI 辅助分析」页核对该地址"
                  "确为你信任的服务后勾选确认，再应用/保存配置。")
    try:
        messages = build_messages(question, history=history, summary=summary)
    except ValueError as exc:
        return ChatResult(ok=False, error=str(exc), error_kind="bad_request")
    problem = _authorization_problem(
        preview, authorization, config=cfg, messages=messages,
        require_authorization=require_authorization)
    if problem:
        return ChatResult(ok=False, error=problem, error_kind="unauthorized_send")

    tmo = max(1.0, min(float(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {"model": _clean(cfg.get("model")) or DEFAULT_MODEL, "messages": messages,
               "stream": False, "temperature": 0.3 if temperature is None else float(temperature)}
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

    caller = session or requests
    # Requests follows redirects by default. An authorization covers one target.
    transport_options = ({"allow_redirects": False} if caller is requests
                         or isinstance(caller, requests.Session) else {})
    sent = 0
    started = time.perf_counter()
    attempts = max(0, int(retries)) + 1
    last = ChatResult(ok=False, error="未发起", error_kind="network")
    for attempt in range(attempts):
        sent += 1
        try:
            resp = caller.post(url, headers=headers, data=json.dumps(payload).encode("utf-8"),
                               timeout=(min(10.0, tmo), tmo), **transport_options)
        except requests.exceptions.Timeout:
            last = ChatResult(ok=False, error=f"请求超时（>{tmo:.0f} 秒）。可稍后重试或缩短问题。",
                              error_kind="timeout", request_count=sent)
            continue
        except requests.exceptions.RequestException as exc:
            last = ChatResult(ok=False,
                              error="网络连接失败：" + mask_secret(str(exc), key)[:300],
                              error_kind="network", request_count=sent)
            continue
        except Exception as exc:  # 兜底：绝不让异常冒泡打断页面
            last = ChatResult(ok=False,
                              error="请求异常：" + mask_secret(f"{type(exc).__name__}: {exc}", key)[:300],
                              error_kind="network", request_count=sent)
            continue

        elapsed = int((time.perf_counter() - started) * 1000)
        status = getattr(resp, "status_code", 0)
        body = getattr(resp, "content", b"") or b""
        if 300 <= status < 400:
            return ChatResult(ok=False, error_kind="redirect_refused",
                              error="已拒绝接口重定向，请核对实际地址后重新确认。",
                              elapsed_ms=elapsed, status_code=status, request_count=sent)
        if status in (401, 403):
            return ChatResult(ok=False, error="API Key 无效或无权限（HTTP %d）。请检查 Key 是否正确、是否已过期。鉴权失败不自动重试。" % status,
                              error_kind="auth", elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
        if status == 402:
            return ChatResult(ok=False, error="账户余额不足或计费受限（HTTP 402）。请充值或检查计费状态；不自动重试。",
                              error_kind="billing", elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
        if status == 429:
            retry_after = None
            try:
                raw_ra = (getattr(resp, "headers", None) or {}).get("Retry-After")
                retry_after = float(raw_ra) if raw_ra is not None else None
                if retry_after is not None and not math.isfinite(retry_after):
                    retry_after = None
            except Exception:
                retry_after = None
            wait = f"建议等待约 {retry_after:.0f} 秒后" if retry_after else "请稍后"
            last = ChatResult(ok=False,
                              error=f"请求过于频繁/触发限流（HTTP 429）。{wait}再试；限流不改变本地计算结果。",
                              error_kind="rate_limit", elapsed_ms=elapsed,
                              status_code=status, retry_after_s=retry_after,
                              request_count=sent)
            continue
        if status >= 500:
            last = ChatResult(ok=False, error="服务端错误（HTTP %d）。请稍后重试。" % status,
                              error_kind="server", elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
            continue
        if status != 200:
            detail = ""
            try:
                detail = str(json.loads(body.decode("utf-8", "replace")).get("error", {}).get("message", ""))
            except Exception:
                detail = body.decode("utf-8", "replace")
            kind = "bad_request" if status in (400, 404, 422) else "server"
            return ChatResult(ok=False,
                              error=f"请求失败（HTTP {status}）。" + mask_secret(detail, key)[:200],
                              error_kind=kind, elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
        try:
            data = json.loads(body.decode("utf-8", "replace"))
            choice = (data.get("choices") or [{}])[0]
            text = _clean((choice.get("message") or {}).get("content"))
            if not text:
                return ChatResult(ok=False, error="服务返回了空内容。", error_kind="bad_response",
                                  elapsed_ms=elapsed, status_code=status,
                                  request_count=sent)
            return ChatResult(ok=True, text=text, model=str(data.get("model") or cfg.get("model")),
                              usage=data.get("usage") or {}, elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
        except Exception as exc:
            return ChatResult(ok=False, error="响应解析失败：" + mask_secret(f"{type(exc).__name__}"[:120], key),
                              error_kind="bad_response", elapsed_ms=elapsed,
                              status_code=status, request_count=sent)
    return last


DEEPSEEK_SECRET_KEYS = (
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
    "DEEPSEEK_DUAL_VERIFY_RUNS", "DEEPSEEK_ENDPOINT_CONFIRMED",
    "DEEPSEEK_CREDENTIAL_SOURCE", "DEEPSEEK_CREDENTIAL_VERSION",
    "deepseek_api_key", "deepseek_base_url", "deepseek_model",
    "deepseek_dual_verify_runs",
)


def _toml_key_name(raw_key: str) -> str:
    """顶层键名归一：去引号（\"DEEPSEEK_API_KEY\" 与裸键等价）。"""
    key = raw_key.strip()
    if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
        key = key[1:-1]
    return key


def _multiline_delimiter(line: str):
    """该行是否开启/关闭 TOML 多行字符串；返回分隔符或 None。

    只做行级跟踪：分隔符出现奇数次视为状态翻转。重写结果另有
    tomllib 解析 + 非 DeepSeek 内容等值校验兜底，跟踪不准时拒绝
    写入而不是写坏文件。
    """
    for delim in ('"""', "'''"):
        if line.count(delim) % 2 == 1:
            return delim
    return None


def _strip_deepseek_entries(text: str):
    """按 TOML 节剥离 DeepSeek 条目，返回 (新文本, 是否删了条目)。

    只删：顶层 DEEPSEEK_* 键（裸键/引号键）、顶层 deepseek.* 点键、
    [deepseek] 表整节。其他节（含节内同名键）、其他服务顶层键、
    注释与多行字符串原样保留。调用方须先用 tomllib 验证原文可
    解析、并在写入前验证新文本解析后非 DeepSeek 内容不变。
    """
    out_lines: list[str] = []
    removed = False
    in_ds_table = False
    in_other_table = False
    multiline = None        # 当前多行字符串分隔符（保留行）
    skip_multiline = None   # 被删条目的多行字符串分隔符
    for line in text.splitlines():
        stripped = line.strip()
        if skip_multiline is not None:
            if _multiline_delimiter(line) == skip_multiline:
                skip_multiline = None
            removed = True
            continue
        if multiline is not None:
            out_lines.append(line)
            if _multiline_delimiter(line) == multiline:
                multiline = None
            continue
        if stripped.startswith("[") and stripped.endswith("]") and "=" not in stripped:
            header = stripped.strip("[]").strip()
            in_ds_table = _toml_key_name(header).lower() == "deepseek" \
                and not stripped.startswith("[[")
            in_other_table = not in_ds_table
            if in_ds_table:
                removed = True
                continue
            out_lines.append(line)
            continue
        if in_ds_table:
            removed = True
            skip_multiline = _multiline_delimiter(line)
            continue
        if not in_other_table and "=" in stripped and not stripped.startswith("#"):
            raw_key = stripped.split("=", 1)[0]
            key = _toml_key_name(raw_key)
            dotted_root = _toml_key_name(raw_key.split(".", 1)[0])
            if key in DEEPSEEK_SECRET_KEYS or dotted_root.lower() == "deepseek":
                removed = True
                skip_multiline = _multiline_delimiter(line)
                continue
        out_lines.append(line)
        multiline = _multiline_delimiter(line)
    new_text = "\n".join(out_lines).strip("\n")
    return ((new_text + "\n") if new_text else ""), removed


def _parse_toml_or_raise(text: str, path):
    import tomllib

    try:
        return tomllib.loads(text)
    except Exception as exc:
        raise ValueError(
            f"配置文件已损坏，未改动原文件（{path}）：{exc}。"
            "请修复该文件，或手动删除后重新保存/删除配置。") from exc


def _without_deepseek(parsed: dict) -> dict:
    return {k: v for k, v in parsed.items()
            if k not in DEEPSEEK_SECRET_KEYS and k.lower() != "deepseek"}


def _atomic_write_text(path, text: str) -> None:
    """同目录排他临时文件 + fsync + os.replace 原子落盘。

    目标是符号链接时 replace 替换链接本身、不跟随写穿链接目标
    （不覆盖/混入无关文件）；临时文件 0600，密钥文件不留宽权限。
    失败时只清理自己建的临时文件，原文件保持不变。
    """
    import stat as _stat
    from pathlib import Path
    from uuid import uuid4

    target = Path(path)
    if target.is_dir():
        raise IsADirectoryError(f"配置路径是文件夹，不是文件：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + "." + uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as fh:
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        try:
            tmp.chmod(_stat.S_IRUSR | _stat.S_IWUSR)
        except OSError:
            pass  # Windows 等平台权限模型不同，不阻断保存
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def remove_deepseek_secrets(path) -> bool:
    """从 secrets.toml 中只删除 DeepSeek 条目，保留其他服务的配置。

    按 TOML 节处理：顶层 DEEPSEEK_* 键（裸键/引号键）、deepseek.*
    点键与 [deepseek] 表；其他节内同名键属于其他服务，一律保留。
    文件不存在返回 False；删了条目返回 True。文件损坏时抛
    ValueError 且不改动原文件（不假报删除成功）。
    """
    from pathlib import Path

    target = Path(path)
    if not target.exists() and not target.is_symlink():
        return False
    if target.is_dir():
        raise IsADirectoryError(f"配置路径是文件夹，不是文件：{target}")
    text = target.read_text(encoding="utf-8")
    parsed = _parse_toml_or_raise(text, target)
    new_text, removed = _strip_deepseek_entries(text)
    if not removed:
        return False
    reparsed = _parse_toml_or_raise(new_text, target)
    if _without_deepseek(reparsed) != _without_deepseek(parsed):
        raise ValueError(f"删除校验失败，未改动原文件（{target}）："
                         "重写后其他服务的配置发生变化，已拒绝写入。")
    if any(k in reparsed for k in DEEPSEEK_SECRET_KEYS) or \
            any(k.lower() == "deepseek" for k in reparsed):
        raise ValueError(f"删除校验失败，未改动原文件（{target}）：仍有 DeepSeek 条目残留。")
    _atomic_write_text(target, new_text)
    return True



# ---------------------------------------------------------------------------
# 本机配置存储（最终版）：存不存由用户说了算
#
# 保存位置：数据主目录下的 deepseek_secrets.toml —— 与项目/导出同处，
# 覆盖更新程序目录不会冲掉它。数据主目录的解析与 app/launch.py 完全
# 一致：环境变量 HYDROCHEM_DATA_HOME 优先，否则
# %LOCALAPPDATA%\HydroChem\stage_delivery_20261203（LOCALAPPDATA 缺失
# 时以用户主目录为基）。
#
# 读兼容：旧位置（程序目录 interface/.streamlit/secrets.toml，即此前
# save_local_secrets 的写入处）仍可读，优先级低于新位置——用户已保存
# 的 Key 在升级后继续生效；下一次显式保存写入新位置。删除则两个位置
# 一并清除（「删除就净」）。本段函数只搬运 DeepSeek 自己的四个条目，
# 任何文件中的其他服务条目一律不碰。
# ---------------------------------------------------------------------------

LOCAL_CONFIG_FILENAME = "deepseek_secrets.toml"


def data_home_dir(env=None) -> "Path":
    """数据主目录（与 launch.py 的解析口径一致）。env 可注入映射以便测试。"""
    from pathlib import Path

    environ = os.environ if env is None else env
    raw = environ.get("HYDROCHEM_DATA_HOME")
    if raw:
        return Path(raw)
    base = environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "HydroChem" / "stage_delivery_20261203"


def local_config_path(env=None) -> "Path":
    """新位置：数据主目录下的本机配置文件。"""
    return data_home_dir(env) / LOCAL_CONFIG_FILENAME


def legacy_local_config_path() -> "Path":
    """旧位置：程序目录 interface/.streamlit/secrets.toml（仅读兼容/删除）。"""
    from pathlib import Path

    return Path(__file__).resolve().parent / ".streamlit" / "secrets.toml"


def _read_toml_top_values(path):
    """读取一个 TOML 文件的顶层标量值，返回 (values, error)。

    文件缺失 → ({}, None)；存在但不可读/损坏 → ({}, 错误说明)，
    绝不把损坏伪装成「没有配置」。
    """
    import tomllib
    from pathlib import Path

    target = Path(path)
    if not target.exists() and not target.is_symlink():
        return {}, None
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, f"{target}：{type(exc).__name__}: {exc}"
    return {str(k): v for k, v in data.items()
            if isinstance(v, (str, int, float))}, None


def read_local_config_status(env=None, legacy_path=None):
    """合并读取本机配置并报告损坏，返回 (merged, errors)。

    旧位置打底、新位置覆盖（只取 DeepSeek 条目）。批 11：新位置
    文件损坏时**不**静默回退旧位置冒充正常——merged 不含任何
    DeepSeek 条目，errors 点名损坏文件，界面明示、发送被阻断，
    直到用户修复/删除坏文件。旧位置损坏而新位置完好时用新位置
    并在 errors 中警告。
    """
    from pathlib import Path

    legacy = Path(legacy_path) if legacy_path is not None else legacy_local_config_path()
    legacy_values, legacy_error = _read_toml_top_values(legacy)
    new_values, new_error = _read_toml_top_values(local_config_path(env))
    errors = [e for e in (new_error, legacy_error) if e]
    if new_error:
        return {}, errors
    merged: dict = {}
    for source in (legacy_values, new_values):
        for key in DEEPSEEK_SECRET_KEYS:
            if key in source:
                merged[key] = source[key]
    return merged, errors


def read_local_config(env=None, legacy_path=None) -> dict:
    """合并读取本机配置（损坏口径见 read_local_config_status）。"""
    merged, _errors = read_local_config_status(env, legacy_path)
    return merged


def effective_secrets(streamlit_secrets=None, env=None, legacy_path=None) -> dict:
    """供 resolve_config 使用的 secrets 视图：Streamlit secrets 打底，
    本机配置文件（旧位置回退 → 新位置优先）覆盖其中的 DeepSeek 条目。

    本机新配置损坏时剥离视图中全部 DeepSeek 条目并带
    _hydrochem_config_error 标记——不拿旧配置/其他来源的文件密钥
    冒充正常；环境变量与会话内填写不受影响。
    """
    base: dict = {}
    if streamlit_secrets is not None:
        try:
            base = dict(streamlit_secrets.to_dict())  # Streamlit Secrets 对象
        except Exception:
            try:
                base = dict(streamlit_secrets)
            except Exception:
                base = {}
    merged, errors = read_local_config_status(env, legacy_path)
    _new_values, new_error = _read_toml_top_values(local_config_path(env))
    if new_error:
        for key in list(base):
            if key in DEEPSEEK_SECRET_KEYS or str(key).lower() == "deepseek":
                base.pop(key, None)
    base.update(merged)
    if errors:
        base["_hydrochem_config_error"] = "；".join(errors)
    return base


def save_local_config(api_key, base_url, model, runs=None, env=None) -> "Path":
    """把 DeepSeek 配置显式保存到新位置（数据主目录）。

    只写这一个文件、只替换 DeepSeek 自己的条目：文件中其他服务
    的顶层键与各节原样保留（按 TOML 节安全重写 + 解析校验）。
    文件已损坏时拒绝覆盖并抛 ValueError，原文件保持不变。
    保存即把端点与密钥同批绑定（写入 DEEPSEEK_ENDPOINT_CONFIRMED）。
    调用方（界面保存按钮）是唯一的写入入口——不点保存就不会落盘
    （会话内填写仅在会话内有效）。落盘后回读校验，校验不过抛错。
    """
    from pathlib import Path

    target = local_config_path(env)
    effective_base = str(base_url or DEFAULT_BASE)
    lines = [
        f'DEEPSEEK_API_KEY = {json.dumps(str(api_key))}',
        f'DEEPSEEK_BASE_URL = {json.dumps(effective_base)}',
        f'DEEPSEEK_MODEL = {json.dumps(str(model or DEFAULT_MODEL))}',
        f'DEEPSEEK_DUAL_VERIFY_RUNS = "{normalize_dual_verify_runs(runs)}"',
        f'DEEPSEEK_ENDPOINT_CONFIRMED = {json.dumps(effective_base)}',
        'DEEPSEEK_CREDENTIAL_SOURCE = "secrets"',
        f'DEEPSEEK_CREDENTIAL_VERSION = {json.dumps(credential_version(str(api_key), "secrets"))}',
    ]
    existing_text = ""
    existing_parsed: dict = {}
    if target.exists() or target.is_symlink():
        if target.is_dir():
            raise IsADirectoryError(f"配置路径是文件夹，不是文件：{target}")
        existing_text = target.read_text(encoding="utf-8")
        existing_parsed = _parse_toml_or_raise(existing_text, target)
    stripped_text, _removed = _strip_deepseek_entries(existing_text)
    # 新条目是顶层键：必须插在第一个表头之前，否则会被归入末节。
    kept_lines = stripped_text.splitlines()
    insert_at = len(kept_lines)
    multiline = None
    for index, line in enumerate(kept_lines):
        if multiline is not None:
            if _multiline_delimiter(line) == multiline:
                multiline = None
            continue
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and "=" not in stripped:
            insert_at = index
            break
        multiline = _multiline_delimiter(line)
    new_lines = kept_lines[:insert_at] + lines + kept_lines[insert_at:]
    new_text = "\n".join(new_lines).strip("\n") + "\n"
    reparsed = _parse_toml_or_raise(new_text, target)
    if _without_deepseek(reparsed) != _without_deepseek(existing_parsed):
        raise ValueError(f"保存校验失败，未改动原文件（{target}）："
                         "重写后其他服务的配置发生变化，已拒绝写入。")
    if reparsed.get("DEEPSEEK_API_KEY") != str(api_key) or \
            reparsed.get("DEEPSEEK_BASE_URL") != effective_base:
        raise ValueError(f"保存校验失败，未改动原文件（{target}）：新条目回读不一致。")
    _atomic_write_text(target, new_text)
    # 落盘后回读：保存成功必须是真实状态，不是假报。
    values, error = _read_toml_top_values(target)
    if error or values.get("DEEPSEEK_API_KEY") != str(api_key):
        raise IOError(f"保存后回读校验失败（{target}）：{error or '密钥条目不一致'}")
    return target


def delete_local_config_detailed(env=None, legacy_path=None) -> dict:
    """删除已保存配置并逐位置报告真实状态（批 11）。

    新旧两个位置都尝试（一个失败不跳过另一个），删后逐位置回读
    验证 DeepSeek 条目确已消失。返回 dict：ok（两处皆净）、
    removed_any、locations（每处 path/role/status/error，status 为
    removed/absent/no_entries/failed）、message（人话汇总）。
    失败绝不假报成功。
    """
    from pathlib import Path

    locations = []
    for role, path in (("新位置（数据主目录）", local_config_path(env)),
                       ("旧位置（程序目录）",
                        Path(legacy_path) if legacy_path is not None
                        else legacy_local_config_path())):
        entry = {"role": role, "path": str(path), "status": "", "error": ""}
        try:
            if not path.exists() and not path.is_symlink():
                entry["status"] = "absent"
            else:
                removed = remove_deepseek_secrets(path)
                values, error = _read_toml_top_values(path)
                if error:
                    entry["status"] = "failed"
                    entry["error"] = error
                elif any(k in values for k in DEEPSEEK_SECRET_KEYS):
                    entry["status"] = "failed"
                    entry["error"] = "回读仍有 DeepSeek 条目残留"
                else:
                    entry["status"] = "removed" if removed else "no_entries"
        except Exception as exc:
            entry["status"] = "failed"
            entry["error"] = f"{type(exc).__name__}: {exc}"
        locations.append(entry)
    ok = all(e["status"] != "failed" for e in locations)
    removed_any = any(e["status"] == "removed" for e in locations)
    parts = []
    for e in locations:
        label = {"removed": "已清除 DeepSeek 条目", "absent": "文件不存在",
                 "no_entries": "无 DeepSeek 条目",
                 "failed": "删除失败：" + e["error"]}[e["status"]]
        parts.append(f"{e['role']} {e['path']}：{label}")
    return {"ok": ok, "removed_any": removed_any, "locations": locations,
            "message": "；".join(parts)}


def delete_local_config(env=None, legacy_path=None) -> tuple:
    """删除已保存的 DeepSeek 配置：新旧两个位置一并清除 DeepSeek 条目
    （其他服务的条目保留）。返回 (是否删掉了条目, 新位置路径)；
    任一位置失败抛 RuntimeError 并带逐位置真实状态，不假报成功。"""
    result = delete_local_config_detailed(env, legacy_path)
    if not result["ok"]:
        raise RuntimeError("删除未完全成功：" + result["message"])
    return result["removed_any"], local_config_path(env)


def test_connection(*, config=None, timeout=15.0, session=None):
    """用户主动触发的连通性测试。用极短问题，成本最低。"""
    return chat("请只回复两个字：正常", config=config, timeout=timeout, session=session)


def redact_summary(text):
    """对用户粘贴的摘要做一次轻量提醒性处理：不删内容，只标注这是用户主动提供的。

    这里刻意**不做**自动清洗——清洗会给人"系统已脱敏"的错觉。
    """
    body = _clean(text)
    if not body:
        return ""
    return ("【用户主动提供的摘要，未经系统自动脱敏，发送前请自行确认不含敏感信息】\n" + body)


def _finite_float(value):
    """有限数值才返回 float；None/布尔/NaN/Inf/非数值一律 None（不进摘要与判级）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def format_analysis_summary(project_name="", batch_name="", cbe_rows=None, qc_findings=None,
                            *, max_samples=40, max_findings=25):
    """将纯 Python 结构的 CBE/QC 结果格式化为供 AI 参考的文本摘要（不触碰核心模块或磁盘）。"""
    lines = []
    if _clean(project_name):
        lines.append(f"项目：{_clean(project_name)}")
    if _clean(batch_name):
        lines.append(f"批次：{_clean(batch_name)}")

    rows = list(cbe_rows or [])
    if rows:
        counts = {}
        for r in rows:
            st_name = str(r.get("status") or "未知")
            counts[st_name] = counts.get(st_name, 0) + 1
        stat_text = "，".join(f"{k} {v} 个" for k, v in counts.items())
        lines.append(f"CBE 统计（共 {len(rows)} 个样品）：{stat_text}")
        for r in rows[:max_samples]:
            sid = r.get("sample_id", "")
            cbe = r.get("cbe_pct")
            cat = r.get("sum_cation")
            ani = r.get("sum_anion")
            st_name = r.get("status", "")
            cbe_v, cat_v, ani_v = _finite_float(cbe), _finite_float(cat), _finite_float(ani)
            cbe_str = f"{cbe_v:+.2f}%" if cbe_v is not None else "N/A"
            cat_str = f"{cat_v:.2f}" if cat_v is not None else "N/A"
            ani_str = f"{ani_v:.2f}" if ani_v is not None else "N/A"
            _extra = ""
            tds_v, ec_v = _finite_float(r.get("tds")), _finite_float(r.get("EC_us_cm"))
            if tds_v is not None or ec_v is not None:
                _extra = (f", TDS={tds_v if tds_v is not None else 'N/A'} mg/L（{r.get('tds_source') or '来源未标注'}）"
                          f", EC={ec_v if ec_v is not None else 'N/A'} µS/cm（{r.get('ec_source') or '来源未标注'}）")
            _labels = "；".join(r.get("provenance_labels") or [])
            if _labels:
                _extra += f", 来源标签：{_labels}"
            lines.append(f"- 样品 {sid}: CBE={cbe_str}, 阳离子={cat_str} meq/L, 阴离子={ani_str} meq/L, 判定={st_name}{_extra}")
        if len(rows) > max_samples:
            lines.append(f"（仅展示前 {max_samples} 个样品，共 {len(rows)} 个）")

    findings = list(qc_findings or [])
    shown_findings_count = 0
    if findings:
        f_counts = {}
        for f in findings:
            st_name = str(f.get("status") or "未知")
            f_counts[st_name] = f_counts.get(st_name, 0) + 1
        f_stat = "，".join(f"{k} {v} 项" for k, v in f_counts.items())
        lines.append(f"QC 检查（共 {len(findings)} 项）：{f_stat}")
        non_pass = [f for f in findings if str(f.get("status") or "").lower() not in ("pass", "ok", "通过")]
        shown = (non_pass or findings)[:max_findings]
        shown_findings_count = len(shown)
        for f in shown:
            lines.append(f"- [{f.get('status', '')}] 规则 {f.get('rule_id', '')} / 样品 {f.get('sample_id', '')}: {f.get('message', '')}")
        if len(non_pass) > max_findings:
            lines.append(f"（仅展示前 {max_findings} 项异常/提醒记录，"
                         f"异常/提醒共 {len(non_pass)} 项，QC 总计 {len(findings)} 项）")

    # A06/批 11：覆盖数与截断说明做成必存页脚。字符上限截断时按行
    # 截正文并保留页脚，页脚写明样品/QC 实际展示数与总数、原文
    # 字符数；绝不静默切尾让截断说明本身被切掉。
    shown_samples = min(len(rows), max_samples)
    shown_findings = shown_findings_count
    coverage = []
    if rows:
        coverage.append(f"样品展示 {shown_samples}/{len(rows)} 个")
    if findings:
        coverage.append(f"QC 展示 {shown_findings}/{len(findings)} 项")
    body = "\n".join(lines)
    if not coverage:
        return _truncate_with_notice(body)
    footer = "【覆盖与截断说明：" + "；".join(coverage)
    if shown_samples < len(rows) or shown_findings < len(findings):
        footer += "；未展示部分未发送，不得据此推断其内容"
    footer += "】"
    if len(body) + 1 + len(footer) <= MAX_SUMMARY_CHARS:
        return body + "\n" + footer
    char_note = (f"；正文原文共 {len(body)} 字符，受 {MAX_SUMMARY_CHARS} 字符"
                 "上限截断，未发送部分不得推断")
    footer = footer[:-1] + char_note + "】"
    budget = max(0, MAX_SUMMARY_CHARS - len(footer) - 1)
    cut = body[:budget]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return cut + "\n" + footer


def _extract_json_block(text: str) -> dict | None:
    raw = _clean(text)
    if not raw:
        return None
    if "```" in raw:
        for part in raw.split("```"):
            cand = part.strip()
            if cand.startswith("json"):
                cand = cand[4:].strip()
            if cand.startswith("{") and cand.endswith("}"):
                try:
                    return json.loads(cand)
                except Exception:
                    pass
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start : end + 1])
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# 双重验证（dual_verify_cbe）专用：等效权重表、单位拦截、分级、多次中位数
# ---------------------------------------------------------------------------

#: 等效权重表口径与后端 core/constants.py 的 IONS 表一致（M 为摩尔质量 g/mol）；
#: Fe/Mn/H/OH 不在后端默认离子集合内，按通用化学手册值列入，供外部数据出现时参照。
#: 行：(离子键, 带电符号, 摩尔质量, 价态绝对值, 分组 cation/anion)
_EQ_ROWS = (
    ("Na", "Na⁺", 22.990, 1, "cation"),
    ("K", "K⁺", 39.098, 1, "cation"),
    ("Ca", "Ca²⁺", 40.078, 2, "cation"),
    ("Mg", "Mg²⁺", 24.305, 2, "cation"),
    ("NH4", "NH₄⁺", 18.039, 1, "cation"),
    ("Fe", "Fe²⁺", 55.845, 2, "cation"),
    ("Mn", "Mn²⁺", 54.938, 2, "cation"),
    ("H", "H⁺", 1.008, 1, "cation"),
    ("HCO3", "HCO₃⁻", 61.017, 1, "anion"),
    ("CO3", "CO₃²⁻", 60.009, 2, "anion"),
    ("SO4", "SO₄²⁻", 96.06, 2, "anion"),
    ("Cl", "Cl⁻", 35.45, 1, "anion"),
    ("NO3", "NO₃⁻", 62.004, 1, "anion"),
    ("NO2", "NO₂⁻", 46.005, 1, "anion"),
    ("F", "F⁻", 18.998, 1, "anion"),
    ("OH", "OH⁻", 17.007, 1, "anion"),
)


def _eq_table_lines() -> list[str]:
    """把等效权重表渲染成 prompt 文本行（等效权重 = M ÷ 价态，程序现算、不手写）。"""
    out = []
    for _key, sym, molar, z, _side in _EQ_ROWS:
        out.append(f"- {sym}：摩尔质量 {molar:.3f} g/mol，价态 {z}，等效权重 {molar / z:.3f} mg/meq")
    out.append("- Fe 若以 Fe³⁺ 计：摩尔质量 55.845 g/mol，价态 3，等效权重 18.615 mg/meq；无特别说明时按 Fe²⁺ 计。")
    return out


def missing_unit_ions(raw_ions: list[dict]) -> list[str]:
    """返回缺少单位声明（raw_unit 与 unit 都为空）的离子名（保持出现顺序、去重）。

    双重验证发送前的单位齐全性检查与 dual_verify_cbe 内部拦截共用同一口径：
    有原始值、有离子名、但没有任何单位的离子会被列出。这类数据禁止再按
    mg/L 静默假设发送（老 bug 的根因正是单位缺失时默认 mg/L）。
    """
    missing: list[str] = []
    for item in raw_ions or []:
        ion = item.get("ion") or ""
        if item.get("raw_value") is None or not ion:
            continue
        if not (item.get("raw_unit") or item.get("unit")):
            if ion not in missing:
                missing.append(ion)
    return missing


#: 报告基准会影响数值含义的离子（与 core.reporting_basis 同口径）
_BASIS_SENSITIVE = ("NO3", "NO2", "NH4", "HCO3")
_BASIS_TEXT = {
    "ion": "以离子计",
    "element_N": "以元素 N 计",
    "CaCO3": "总碱度以 CaCO3 计（派生 HCO3 当量，非实测）",
    "titration_alkalinity": "滴定碱度以 HCO3 当量计（派生）",
}


def missing_basis_ions(raw_ions: list[dict]) -> list[str]:
    """基准敏感离子带 reporting_basis 键但未解析（None）→ 列出并阻断发送。

    旧调用方完全不带该键时按以离子计的既有身份处理（prompt 明示），
    不与"已进入新身份体系但基准未解析"混同。
    """
    missing = []
    for item in raw_ions or []:
        ion = item.get("ion") or ""
        if item.get("raw_value") is None or ion not in _BASIS_SENSITIVE:
            continue
        if "reporting_basis" in item and not item.get("reporting_basis"):
            if ion not in missing:
                missing.append(ion)
    return missing


def dual_grade(diff_cbe) -> str | None:
    """双重验证一致判定分级：|ΔCBE| ≤ 0.2「一致」；0.2–1.0「近似一致」；> 1.0「差异」。

    数值与既有的一致率公式均不变，这里只给差值贴分级标签：真实 LLM 的
    算术精度很难稳定压进 0.2，分级让“近似一致”与真正的“差异”分开可见。
    """
    v = _finite_float(diff_cbe)
    if v is None:
        return None
    d = abs(v)
    if d <= 0.2:
        return "一致"
    if d <= 1.0:
        return "近似一致"
    return "差异"


def _dual_verify_question() -> str:
    """双重验证专用 prompt：只做 CBE 核算（不再捆绑舒卡列夫判型）。

    附完整等效权重表、阴阳离子分组清单、换算规则与精度要求——实测表明
    不给这些时，真实 LLM 的价态/摩尔质量/分组单点错误即可造成 ΔCBE 3.6–13.9。
    """
    parts = [
        "请仅根据下面给出的原始离子浓度，独立计算该水样的电荷平衡误差 CBE(%)。"
        "本次只做 CBE 核算，不需要判断水化学类型。",
        "",
        "【阴阳离子分组】",
        "阳离子（计入 ΣC）：Na⁺、K⁺、Ca²⁺、Mg²⁺、NH₄⁺、Fe²⁺、Mn²⁺、H⁺",
        "阴离子（计入 ΣA）：HCO₃⁻、CO₃²⁻、SO₄²⁻、Cl⁻、NO₃⁻、NO₂⁻、F⁻、OH⁻",
        "不在以上清单中的项目（如 EC、TDS、pH、TEMP）不参与 CBE 计算，请忽略。",
        "",
        "【等效权重表】（等效权重 = 摩尔质量 ÷ 价态）",
        *_eq_table_lines(),
        "",
        "【换算规则】",
        "0. 报告基准：每行标注基准。mg/L 以元素 N 计（NO3/NO2/NH4）须先乘"
        "该离子摩尔质量/14.0067 换成以离子计 mg/L（N 实验室约定，CONSTANTS_VERSION 1.0.1）；总碱度以 CaCO3 计须乘"
        "61.017/50.0435≈1.2193 换成派生 HCO3 mg/L；滴定碱度以 HCO3 当量计"
        "数值不变；以离子计或未标注基准数值不变。mmol/L、meq/L 不受基准影响。",
        "1. 先把每个离子的原始值统一换算为 mg/L：单位为 mg/L 的直接使用；"
        "mmol/L 的乘以该离子摩尔质量；µg/L 的除以 1000；g/L 的乘以 1000；"
        "单位为 meq/L 的，其数值本身就是 meq/L 结果，跳过第 2 步。",
        "2. meq/L = mg/L 数值 ÷ 等效权重。",
        "3. ΣC = 全部阳离子 meq/L 之和；ΣA = 全部阴离子 meq/L 之和。",
        "4. 公式：CBE(%) = (ΣC − ΣA) / (ΣC + ΣA) × 100。",
        "",
        "【逐离子清单要求】",
        "必须把每一个离子逐项列入 ion_breakdown 清单，不得遗漏、不得合并：",
        "阳离子逐项列出 Na、K、Ca、Mg（以及输入中实际出现的其他阳离子，如 NH4、Fe、Mn、H），",
        "阴离子逐项列出 HCO3、CO3、SO4、Cl、NO3、NO2、F、OH（以及输入中实际出现的其他阴离子）；",
        "输入中没有的离子不要列。每项给出该离子的 mg/L（已按换算规则统一）、所用等效权重与 meq/L。",
        "ΣC 必须由阳离子清单各项 meq/L 逐项相加得到，ΣA 同理；不要脱离清单另行估算或凑数。",
        "",
        "【精度要求】中间每一步保留至少 4 位小数，不要提前取整；"
        "sum_cation_meq 与 sum_anion_meq 保留 4 位小数，cbe_pct 保留 2 位小数。",
        "",
        "请严格只返回一个 JSON 对象，字段如下：",
        '{"ion_breakdown": [{"ion": "Mg", "mg_per_l": 数值, "eq_weight": 数值, "meq_per_l": 数值}, ...其余离子逐项列完], "sum_cation_meq": 数值, "sum_anion_meq": 数值, "cbe_pct": 数值, "steps": "计算步骤说明"}',
    ]
    return "\n".join(parts)


#: 逐离子清单内部一致性容差：清单逐项和与自报 ΣC/ΣA 的相对差超过 0.5% 判无效。
BREAKDOWN_REL_TOL = 0.005

_ION_SIDE = {key: side for key, _sym, _m, _z, side in _EQ_ROWS}
_ION_CHARGE = {key: z for key, _sym, _m, z, _side in _EQ_ROWS}
_SUBSCRIPT_DIGITS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


def _norm_ion_name(name) -> str | None:
    """把 AI 清单里的离子写法（Mg²⁺、SO₄²⁻、NH₄⁺ 等）归一到 _EQ_ROWS 的键；无法识别返回 None。"""
    if not name:
        return None
    s = str(name).strip().translate(_SUBSCRIPT_DIGITS)
    s = "".join(ch for ch in s if ch.isalnum()).upper()
    for key in _ION_SIDE:
        ku = key.upper()
        if s == ku or s == ku + str(_ION_CHARGE[key]):
            return key
    if s == "FE3":
        return "Fe"
    return None


def breakdown_problem(data, raw_ions) -> str | None:
    """AI 回复带 ion_breakdown 逐离子清单时的内部一致性校验。

    返回人话原因字符串 = 该次演算无效；返回 None = 清单自洽，或回复未带
    清单（旧格式回复按既有路径处理，不因缺清单判无效——v4.1/v4.3 契约）。
    校验三件事：① 清单覆盖全部已发送离子（点名缺失，如「清单缺 Mg」）；
    ② 不含未发送/无法识别/重复的离子；③ 阳/阴离子逐项 meq 之和与自报
    ΣC/ΣA 的相对差 ≤ 0.5%（BREAKDOWN_REL_TOL）。背景：2026-12-08 真机
    实测 deepseek-chat 对 25 个样品 ΣC 系统性偏低、缺口与 Mg 当量吻合——
    逐项清单 + 本地对账能在解析端抓住这类整项漏算，而不是任其进入中位数。
    """
    if not isinstance(data, dict):
        return None
    bd = data.get("ion_breakdown")
    if bd is None:
        return None
    if not isinstance(bd, list) or not bd:
        return "逐离子清单为空或格式不对"
    expected: dict[str, str] = {}
    for it in raw_ions or []:
        ion = it.get("ion") or ""
        if it.get("raw_value") is not None and ion in _ION_SIDE and ion not in expected:
            expected[ion] = _ION_SIDE[ion]
    listed: dict[str, float] = {}
    for entry in bd:
        if not isinstance(entry, dict):
            return "逐离子清单条目格式不对"
        key = _norm_ion_name(entry.get("ion"))
        if key is None:
            return f"逐离子清单含无法识别的离子「{entry.get('ion')}」"
        if key not in expected:
            return f"逐离子清单含未发送的离子 {key}"
        if key in listed:
            return f"逐离子清单中 {key} 重复出现"
        meq = entry.get("meq_per_l", entry.get("meq"))
        try:
            meq = float(meq)
        except (TypeError, ValueError):
            return f"逐离子清单中 {key} 的 meq/L 缺失或非数值"
        if not math.isfinite(meq):
            return f"逐离子清单中 {key} 的 meq/L 非有限数值"
        listed[key] = meq
    missing = [ion for ion in expected if ion not in listed]
    if missing:
        return "清单缺 " + "、".join(missing)
    for side, field, label in (("cation", "sum_cation_meq", "ΣC"), ("anion", "sum_anion_meq", "ΣA")):
        listed_sum = sum(v for k, v in listed.items() if expected[k] == side)
        try:
            reported = float(data.get(field))
        except (TypeError, ValueError):
            return None  # 自报数值本身不完整，交既有「数值不完整」路径处理
        if not math.isfinite(reported):
            return f"自报 {label} 非有限数值"
        scale = max(abs(reported), abs(listed_sum), 1e-9)
        if abs(listed_sum - reported) / scale > BREAKDOWN_REL_TOL:
            return (f"逐项和与自报 {label} 不符"
                    f"（清单逐项和 {listed_sum:.4f} vs 自报 {reported:.4f}）")
    return None



#: 批 17 机械对账容差：AI 按 prompt 保留 Σ 4 位、CBE 2 位小数，
#: 合法舍入远小于下列阈值；同比例扩大/逐离子错位/算术不自洽远超之。
RECON_REL_TOL = 0.01        # 逐离子/总量与程序参考值的相对差上限 1%
RECON_ABS_TOL = 0.002       # meq/L 绝对差下限（小离子舍入）
INTERNAL_CBE_TOL_PP = 0.10  # 自报 CBE 与由自报 ΣC/ΣA 重算值的差上限（百分点）
RECON_CBE_TOL_PP = 0.5      # 自报 CBE 与程序参考 CBE 的差上限（百分点）

_EQ_BY_ION = {key: (molar, z, side) for key, _s, molar, z, side in _EQ_ROWS}


def _expected_ion_meq(item):
    """程序侧逐离子参考 meq/L：优先界面内核已算的 meq_per_l，
    否则按发送的原始值/单位/基准用等效权重表换算。无法确定返回 None
    （对账标未完成，绝不猜）。"""
    if not isinstance(item, dict):
        return None
    ion = item.get("ion") or ""
    if ion not in _EQ_BY_ION:
        return None
    given = _finite_float(item.get("meq_per_l"))
    if given is not None:
        return given
    value = _finite_float(item.get("raw_value"))
    unit = str(item.get("raw_unit") or item.get("unit") or "").strip()
    if value is None or not unit:
        return None
    molar, z, _side = _EQ_BY_ION[ion]
    basis = item.get("reporting_basis")
    if unit == "meq/L":
        return value
    if unit == "mmol/L":
        return value * z
    mg = None
    if unit == "mg/L":
        mg = value
        if basis == "element_N":
            mg = value * molar / 14.0067  # N 实验室约定，与 core.constants 同步
        elif basis == "CaCO3":
            mg = value * 61.017 / 50.0435
    elif unit in ("µg/L", "ug/L", "μg/L"):
        mg = value / 1000.0
    elif unit == "g/L":
        mg = value * 1000.0
    if mg is None:
        return None
    return mg / (molar / z)


def _close(a, b, rel=RECON_REL_TOL, abs_tol=RECON_ABS_TOL):
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


def reconcile_dual_verify(data, raw_ions, *, sample_id=None,
                          software_reference=None) -> dict:
    """批 17 四层对账（格式/内部自洽/与程序参考机械对账；跨轮稳定性
    在 dual_verify_cbe_multi 单独判定，稳定性≠正确性）。

    返回 {status, layers, problems, incomplete_reasons}：
    - status="mismatch"：任一层对不上（同比例扩大、总量对但逐离子
      错、算术不自洽等），该轮无效、不得采用；
    - status="incomplete"：缺逐离子清单/缺程序参考/清单缺 mg 与
      当量字段——只标「未完成复核」，不得算已核对（旧格式可查看）；
    - status="reconciled"：逐离子（项目/离子项/单位/当量/meq）、
      总量与 CBE 全部与程序参考值对上。
    software_reference 由界面内核传入 {sample_id, sum_cation_meq,
    sum_anion_meq, cbe_pct, ions:[{ion, meq_per_l}]}；模型永无正式
    写入权，本函数只判定 AI 演算能否算作已核对。
    """
    problems: list[str] = []
    incomplete: list[str] = []
    layers = {"format": "pass", "internal": "pass", "reference": "pass"}
    if not isinstance(data, dict):
        return {"status": "mismatch", "layers": {**layers, "format": "fail"},
                "problems": ["AI 返回不是 JSON 对象"], "incomplete_reasons": []}
    cat = _finite_float(data.get("sum_cation_meq"))
    ani = _finite_float(data.get("sum_anion_meq"))
    cbe = _finite_float(data.get("cbe_pct"))
    if cat is None or ani is None or cbe is None:
        layers["format"] = "fail"
        problems.append("ΣC/ΣA/CBE 缺失或非有限数值（NaN/Inf 不进入判级）")
        return {"status": "mismatch", "layers": layers,
                "problems": problems, "incomplete_reasons": incomplete}
    if cat < 0 or ani < 0 or cat + ani <= 0:
        layers["format"] = "fail"
        problems.append(f"ΣC/ΣA 非物理值（ΣC={cat}、ΣA={ani}）")
    # 内部自洽：CBE 必须能由自报总量重算（B28：10/5 报 0% 在此拦截）
    calc_cbe = (cat - ani) / (cat + ani) * 100.0 if cat + ani > 0 else None
    if calc_cbe is not None and abs(calc_cbe - cbe) > INTERNAL_CBE_TOL_PP:
        layers["internal"] = "fail"
        problems.append(
            f"算术不自洽：由自报 ΣC={cat:.4f}、ΣA={ani:.4f} 重算 CBE="
            f"{calc_cbe:+.2f}%，与自报 {cbe:+.2f}% 差 "
            f"{abs(calc_cbe - cbe):.2f} 个百分点")
    # 逐离子清单：结构/覆盖/逐项和（既有校验）+ 当量/单位/mg 内部核对
    bd = data.get("ion_breakdown")
    listed: dict[str, dict] = {}
    if bd is None:
        incomplete.append("缺逐离子清单，未完成复核（旧格式仅可查看，不算已核对）")
        layers["internal"] = "incomplete" if layers["internal"] == "pass" else layers["internal"]
    else:
        bp = breakdown_problem(data, raw_ions)
        if bp:
            layers["internal"] = "fail"
            problems.append(bp)
        if isinstance(bd, list):
            for entry in bd:
                if not isinstance(entry, dict):
                    continue
                key = _norm_ion_name(entry.get("ion"))
                if key is None or key in listed:
                    continue
                listed[key] = entry
                molar, z, _side = _EQ_BY_ION[key]
                eq = _finite_float(entry.get("eq_weight"))
                mg = _finite_float(entry.get("mg_per_l"))
                meq = _finite_float(entry.get("meq_per_l", entry.get("meq")))
                unit = entry.get("unit")
                if unit is not None and str(unit).strip() not in ("mg/L",):
                    layers["internal"] = "fail"
                    problems.append(f"{key} 清单单位为 {unit}，与要求 mg/L 不符")
                if eq is None or mg is None:
                    incomplete.append(f"{key} 清单缺 mg/L 或等效权重，未完成逐项复核")
                else:
                    if not _close(eq, molar / z, rel=RECON_REL_TOL, abs_tol=0.01):
                        layers["internal"] = "fail"
                        problems.append(
                            f"{key} 等效权重 {eq} 与程序表 {molar / z:.3f} 不符")
                    if meq is not None and eq > 0 and not _close(mg / eq, meq):
                        layers["internal"] = "fail"
                        problems.append(
                            f"{key} 清单 mg/L÷当量={mg / eq:.4f} 与自报 "
                            f"meq/L={meq:.4f} 不符")
    # 与程序参考值机械对账：样品身份、总量、CBE、逐离子 meq
    ref = software_reference if isinstance(software_reference, dict) else None
    if ref is None:
        incomplete.append("未提供程序参考值，未完成机械对账")
        if layers["reference"] == "pass":
            layers["reference"] = "incomplete"
    else:
        if sample_id is not None and ref.get("sample_id") not in (None, sample_id):
            layers["reference"] = "fail"
            problems.append(
                f"参考值样品 {ref.get('sample_id')} 与演算样品 {sample_id} 不符")
        ref_cat = _finite_float(ref.get("sum_cation_meq", ref.get("sum_cation")))
        ref_ani = _finite_float(ref.get("sum_anion_meq", ref.get("sum_anion")))
        ref_cbe = _finite_float(ref.get("cbe_pct"))
        if ref_cat is None or ref_ani is None:
            incomplete.append("程序参考总量不完整，未完成机械对账")
            if layers["reference"] == "pass":
                layers["reference"] = "incomplete"
        else:
            for label, got, want in (("ΣC", cat, ref_cat), ("ΣA", ani, ref_ani)):
                if not _close(got, want):
                    layers["reference"] = "fail"
                    problems.append(
                        f"{label} 与程序参考值不符（AI {got:.4f} vs "
                        f"程序 {want:.4f} meq/L；同比例扩大保留 CBE "
                        f"比值也不能通过）")
            if ref_cbe is not None and abs(cbe - ref_cbe) > RECON_CBE_TOL_PP:
                layers["reference"] = "fail"
                problems.append(
                    f"CBE 与程序参考值不符（AI {cbe:+.2f}% vs 程序 "
                    f"{ref_cbe:+.2f}%）")
    if listed:
        # 逐离子参考：优先参考值自带 ions，否则按发送原始值程序换算
        ref_ions: dict[str, float] = {}
        if ref and isinstance(ref.get("ions"), list):
            for it in ref["ions"]:
                if isinstance(it, dict) and it.get("ion") in _EQ_BY_ION:
                    v = _finite_float(it.get("meq_per_l"))
                    if v is not None:
                        ref_ions[it["ion"]] = ref_ions.get(it["ion"], 0.0) + v
        if not ref_ions:
            for it in raw_ions or []:
                v = _expected_ion_meq(it)
                if v is not None:
                    ref_ions[it["ion"]] = ref_ions.get(it["ion"], 0.0) + v
        for key, entry in listed.items():
            meq = _finite_float(entry.get("meq_per_l", entry.get("meq")))
            want = ref_ions.get(key)
            if want is None:
                incomplete.append(f"{key} 无程序逐离子参考值，未完成逐项复核")
            elif meq is not None and not _close(meq, want):
                layers["reference"] = "fail"
                problems.append(
                    f"{key} 逐离子 meq/L 与程序参考值不符（AI "
                    f"{meq:.4f} vs 程序 {want:.4f}；总量对但逐离子错"
                    f"不算已核对）")
    status = "mismatch" if problems else ("incomplete" if incomplete else "reconciled")
    return {"status": status, "layers": layers, "problems": problems,
            "incomplete_reasons": incomplete}


def _kernel_reference(raw_ions, sample_id, software_cbe=None):
    """界面 raw_ions 自带内核 meq_per_l 时合成程序参考值（总量由逐
    离子内核值求和）；无内核值返回 None，不拿原始值换算冒充内核。"""
    ions = []
    for it in raw_ions or []:
        if isinstance(it, dict) and it.get("ion") in _EQ_BY_ION:
            v = _finite_float(it.get("meq_per_l"))
            if v is not None:
                ions.append({"ion": it["ion"], "meq_per_l": v})
    if not ions:
        return None
    cat = sum(i["meq_per_l"] for i in ions if _ION_SIDE[i["ion"]] == "cation")
    ani = sum(i["meq_per_l"] for i in ions if _ION_SIDE[i["ion"]] == "anion")
    cbe = _finite_float(software_cbe)
    if cbe is None and cat + ani > 0:
        cbe = (cat - ani) / (cat + ani) * 100.0
    return {"sample_id": sample_id, "sum_cation_meq": cat,
            "sum_anion_meq": ani, "cbe_pct": cbe, "ions": ions}


def _dual_verify_summary_lines(sample_id, usable):
    """双重验证实际发送的样品行（预览与发送共用同一构造，批 11）。"""
    lines = [f"样品编号：{sample_id}", "离子采用值（请按下方换算规则换算为 meq/L 后计算；来源标签见每行）："]
    for item in usable:
        unit = item.get("raw_unit") or item.get("unit")
        basis = item.get("reporting_basis")
        basis_text = f"（{_BASIS_TEXT.get(basis, basis)}）" if basis else ""
        label = item.get("source_label")
        label_text = f"【来源：{label}】" if label else ""
        corr = item.get("correction") or {}
        corr_text = (f"【人工更正：原文 {corr.get('original_raw_text')} → 采用 {corr.get('corrected_value')}】"
                     if corr else "")
        lines.append(f"- {item.get('ion')}: {item.get('raw_value')} {unit}{basis_text}{label_text}{corr_text}")
    return lines


def dual_verify_preview(sample_id, raw_ions, *, config, runs=1):
    """双重验证外发预览：实际字段（样品/逐离子值单位基准来源更正）
    + 与发送完全一致的消息文本 + 端点/模型/次数，digest 绑定授权。
    缺单位/缺基准时 preview['blocked'] 点名，发送仍被既有拦截阻断。
    """
    usable = [it for it in (raw_ions or [])
              if it.get("raw_value") is not None and (it.get("ion") or "")]
    fields = [{
        "sample_id": sample_id,
        "ions": [{
            "ion": it.get("ion"), "raw_value": it.get("raw_value"),
            "unit": it.get("raw_unit") or it.get("unit"),
            "reporting_basis": it.get("reporting_basis"),
            "source_label": it.get("source_label"),
            "correction": it.get("correction"),
        } for it in usable],
    }]
    preview = chat_preview(
        "dual_verify", _dual_verify_question(), config=config,
        summary="\n".join(_dual_verify_summary_lines(sample_id, usable)),
        fields=fields, runs=runs)
    blocked = []
    if not usable:
        blocked.append("没有可发送的原始离子数据")
    missing = missing_unit_ions(raw_ions)
    if missing:
        blocked.append("离子 " + "、".join(missing) + " 缺少单位声明，未发送")
    missing_basis = missing_basis_ions(raw_ions)
    if missing_basis:
        blocked.append("离子 " + "、".join(missing_basis) + " 报告基准未解析，未发送")
    preview["blocked"] = blocked
    return preview


def dual_verify_cbe(sample_id: str, raw_ions: list[dict], *, config=None, timeout=DEFAULT_TIMEOUT, session=None, temperature=0.0, preview=None, authorization=None, require_authorization=False, software_reference=None) -> dict:
    """让 DeepSeek 仅根据原始离子浓度与单位独立演算 CBE，用于与软件确定性内核交叉比对。

    v4.1 契约（在 v1 单位回填修复之上）：
    - 发送前单位齐全性拦截：任一离子缺 raw_unit/unit 时直接返回
      error_kind="missing_unit"（附 missing_units 明细），不发请求、
      不按 mg/L 静默假设；无任何可用离子时同样拦截。
    - prompt 附等效权重表、分组清单、换算规则与精度要求，只做 CBE
      核算、不再要求舒卡列夫判型，返回 JSON 不再含 water_type。
    - temperature 默认 0（单次求可复现）；多次模式 dual_verify_cbe_multi
      显式传 0.3。对话/诊断等其他调用的温度不受本函数影响。
    """
    usable = [it for it in (raw_ions or [])
              if it.get("raw_value") is not None and (it.get("ion") or "")]
    if not usable:
        return {"ok": False, "error": "没有可发送的原始离子数据，未发起双重验证。",
                "error_kind": "missing_unit", "missing_units": [], "elapsed_ms": 0}
    missing = missing_unit_ions(raw_ions)
    if missing:
        return {"ok": False,
                "error": (f"样品 {sample_id} 的离子 {'、'.join(missing)} 缺少单位声明（raw_unit），"
                          "已拦截发送、未按 mg/L 假设。请先回核对步骤补齐这些离子的单位声明。"),
                "error_kind": "missing_unit",
                "missing_units": [{"sample_id": sample_id, "ion": ion} for ion in missing],
                "elapsed_ms": 0}

    missing_basis = missing_basis_ions(raw_ions)
    if missing_basis:
        return {"ok": False,
                "error": (f"样品 {sample_id} 的离子 {'、'.join(missing_basis)} 报告基准未解析，"
                          "已拦截发送、未按以离子计假设。请先回核对步骤声明这些列的"
                          "报告基准（以离子计/以元素 N 计/总碱度以 CaCO3 计/滴定碱度）。"),
                "error_kind": "missing_basis",
                "missing_bases": [{"sample_id": sample_id, "ion": ion} for ion in missing_basis],
                "elapsed_ms": 0}

    # 批 06：发送的是采用值，来源标签随行；公式派生/模拟/外部不得
    # 被 prompt 统称实测，更正值注明原文。批 11：行构造与预览共用。
    lines = _dual_verify_summary_lines(sample_id, usable)

    res = chat(_dual_verify_question(), config=config, summary="\n".join(lines),
               timeout=timeout, session=session, temperature=temperature,
               preview=preview, authorization=authorization,
               require_authorization=require_authorization)
    if not res.ok:
        return {"ok": False, "error": res.error, "error_kind": res.error_kind,
                "elapsed_ms": res.elapsed_ms, "request_count": res.request_count,
                "status_code": res.status_code, "retry_after_s": res.retry_after_s}
    parsed = _extract_json_block(res.text)
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "AI 返回格式非有效 JSON，无法自动比对。",
                "error_kind": "bad_response", "raw_text": res.text,
                "elapsed_ms": res.elapsed_ms, "request_count": res.request_count}
    # 批 17 四层对账：格式/内部自洽/机械对账任一 mismatch，该轮无效
    # （记录保留供查看）；缺清单/缺参考只标未完成复核，ok 仍为 True。
    recon = reconcile_dual_verify(
        parsed, raw_ions, sample_id=sample_id,
        software_reference=software_reference or _kernel_reference(raw_ions, sample_id))
    if recon["status"] == "mismatch":
        if recon["layers"]["format"] == "fail":
            kind = "bad_response"
        elif any("清单" in x for x in recon["problems"]):
            kind = "breakdown_invalid"
        elif recon["layers"]["internal"] == "fail":
            kind = "arithmetic_invalid"
        else:
            kind = "reconciliation_invalid"
        return {"ok": False,
                "error": "AI 演算未通过机械对账：" + "；".join(recon["problems"])
                         + "，该次演算无效、不计入中位数与稳定性统计。",
                "error_kind": kind, "breakdown_problem": "；".join(recon["problems"]),
                "reconciliation": recon, "verification_status": "mismatch",
                "data": parsed, "raw_text": res.text,
                "elapsed_ms": res.elapsed_ms, "request_count": res.request_count}
    return {"ok": True, "data": parsed, "raw_text": res.text, "model": res.model,
            "elapsed_ms": res.elapsed_ms, "request_count": res.request_count,
            "reconciliation": recon, "verification_status": recon["status"]}


#: 采用闸第二道（差异闸）：中位数与软件 |ΔCBE| 超过该值判「差异·重点复核」。
#: CBE 本身是已归一化的百分比、对所有样品同尺度，绝对阈值合理，沿用 P1 分级界。
DELTA_GATE = 1.0
#: 采用闸第一道（稳定性闸）刻意不用单一绝对阈值，理由是量纲/尺度随样品变化：
#: - ΣC、ΣA 是 meq/L 绝对量，高矿化度样品数值天然大、5 次的绝对极差也随之变大，
#:   只能看相对极差（极差 ÷ 中位数），任一超过 3% 判不稳定；
#: - CBE 虽是百分比，但稀样品 (ΣC+ΣA) 小、分母小、CBE 天生跳得大，故 CBE
#:   极差阈值按矿化度分档：中位数 (ΣC+ΣA) < 4 meq/L 的稀样品放宽到 1.0
#:   个百分点，其余样品 0.5 个百分点。两条判据任一触发即判不稳定。
REL_SPREAD_GATE = 0.03
CBE_SPREAD_GATE = 0.5
CBE_SPREAD_GATE_DILUTE = 1.0
DILUTE_SUM_THRESHOLD = 4.0


def dual_verify_cbe_multi(sample_id: str, raw_ions: list[dict], *, config=None, timeout=DEFAULT_TIMEOUT,
                          session=None, runs: int = 5, temperature: float = 0.3,
                          software_cbe=None, preview=None, authorization=None,
                          require_authorization=False, software_reference=None) -> dict:
    """同一样品独立演算多次（函数默认 5 次），三项指标各自取中位数，并报告离散度。

    温度取舍（与单次模式刻意不同）：单次 dual_verify_cbe 用 temperature=0
    求可复现；多次模式用 0.3 制造多样性，这是 self-consistency 的前提——
    各次都用 0 会得到几乎相同的答案，中位数与投票没有意义。反过来，
    系统性错误（如价态记错）各次会一起错，中位数救不了，只能靠 prompt
    里的等效权重表从源头避免（见 dual-verify-check.md 与本次蒙特卡洛）。

    注：函数默认 5 次是聚合函数的既有契约；应用层从不裸调用——工作台与
    AI 页一律显式传 resolve_config 的配置值，其默认已按最终版口径改为 3
    （DUAL_VERIFY_RUNS_DEFAULT），可选仅 1/2/3。

    采用闸（中位数不是无条件采用）：第一道稳定性闸用分层判据（见
    REL_SPREAD_GATE 等常量的注释）——ΣC/ΣA 任一相对极差 > 3%，或 CBE
    极差超过按矿化度分档的阈值（稀样品 1.0、其余 0.5 个百分点），即
    adopted=False、adopt_reason="spread_too_large"（AI 不稳定）；稳定但
    传入的 software_cbe 与中位数 |ΔCBE| > 1.0 时 adopted=False、
    adopt_reason="delta_too_large"（差异·重点复核）；都过 → adopted=True。
    未传 software_cbe 时只执行稳定性闸。

    v4.3 放宽（用户定版）：整体不稳时，若有效运行 ≥ 4 次，逐个尝试
    排除其中一次（整次的 ΣC/ΣA/CBE 一起排除），排除后其余各次按同一套
    分层判据重判；能通过的候选里，选被排除项 CBE 与 5 次中位数 CBE 偏离
    最大的一次作为异常值（确定性规则），采用其余 4 次的中位数，
    adopted=True、adopt_reason="outlier_excluded"，并以 excluded_run /
    excluded_index / exclusion_note 明示排除了哪一次、原值是多少，不静默。
    排除任意一次仍不稳 → 照旧 spread_too_large 不采用（exclusion_attempted
    =True、exclusion_note 说明已尝试）。差异闸对采用值（5 次或 4 次中位数
    一视同仁）照常执行，排除异常值不得绕过差异闸。

    返回在单次结构基础上新增字段（既有字段不删不改名）：
    runs（逐次明细，含失败次）、median（三项中位数，指采用口径）、spread_cbe
    （CBE 多次极差 max−min，采用口径）、spread_sum_cation / spread_sum_anion
    （ΣC/ΣA 绝对极差）、rel_spread_cation / rel_spread_anion（相对极差）、
    cbe_spread_gate（本样品实际适用的 CBE 极差阈值）、rel_spread_gate、
    stability_triggers（触发的判据文本列表，采用口径）、stability
    （stable/unstable）、n_runs（成功次数）、adopted、adopt_reason；
    v4.3 再加：spread_cbe_full / rel_spread_cation_full /
    rel_spread_anion_full / stability_triggers_full（排除前的 5 次原始口径，
    仅在发生排除时与采用口径不同）、excluded_run（被排除那次的三项原值，
    未排除为 None）、excluded_index（被排除项在 runs 中的下标，未排除为
    None）、exclusion_attempted、exclusion_note。
    data 即中位数结果，字段与单次一致。

    逐离子清单校验（2026-12-08 真机实测后追加）：单次结果带
    ion_breakdown 时先过 breakdown_problem 对账——缺离子、逐项和与
    自报 ΣC/ΣA 相对差 > 0.5% 等情形，该次以 error_kind=
    "breakdown_invalid" 判无效：只记入 runs（attempts）并汇总到
    invalid_runs（{run, reason}），不进入 values，即不参与中位数、
    稳定性统计与异常值排除。未带清单的旧格式回复按既有路径处理。

    有效运行数由 runs 参数与无效剔除共同决定，退化口径（r3 定版）：
    有效 0 次 → ok=False，另带 adopted=False、n_runs=0、
    adopt_reason="all_runs_invalid"（全部运行无效/失败）；
    有效 1 次 → 不做稳定性判定（stability="single"，极差恒为 0 不等于
    稳定），只过差异闸：|ΔCBE| ≤ 1.0 采用且 adopt_reason="single_run"
    （单次运行，未做稳定性判定），> 1.0 仍判 delta_too_large；
    有效 2 次 → 中位数即两次均值，按同一套分层判据判稳，不做异常值
    排除；有效 ≥ 3 次 → 中位数 + 分层稳定性同今，异常值排除仅在
    有效 ≥ 4 次时尝试（排除后余量 ≥ 3 才有重判意义）。
    """
    # 批 11：授权绑定预览（含次数）；未授权/次数与预览不一致零请求。
    if require_authorization or preview is not None:
        if preview is None or not authorization or \
                authorization != preview.get("digest") or \
                int(preview.get("runs", 1)) != max(1, int(runs)):
            return {"ok": False, "error_kind": "unauthorized_send",
                    "error": "未取得与预览一致的外发授权（或次数已变化），"
                             "已阻止发送，未发起任何请求。",
                    "elapsed_ms": 0, "runs": [], "n_runs": 0,
                    "planned_runs": max(1, int(runs)), "actual_requests": 0,
                    "verification_status": "incomplete", "reconciled": False,
                    "adopted": False, "adopt_reason": "unauthorized_send"}
    if software_reference is None:
        software_reference = _kernel_reference(raw_ions, sample_id, software_cbe)
    attempts: list[dict] = []
    values: list[dict] = []
    total_ms = 0
    actual_requests = 0
    planned_runs = max(1, int(runs))
    last_error, last_kind, model = "", "", ""
    for _ in range(max(1, int(runs))):
        r = dual_verify_cbe(sample_id, raw_ions, config=config, timeout=timeout,
                            session=session, temperature=temperature,
                            preview=preview, authorization=authorization,
                            require_authorization=require_authorization,
                            software_reference=software_reference)
        total_ms += int(r.get("elapsed_ms") or 0)
        actual_requests += int(r.get("request_count") or 0)
        if not r.get("ok"):
            # 失败轮次完整保留（错误分类/对账问题/实际请求数），不静默丢弃
            attempts.append({"ok": False, "error": r.get("error", ""),
                             "error_kind": r.get("error_kind", ""),
                             "verification_status": r.get("verification_status"),
                             "reconciliation": r.get("reconciliation"),
                             "request_count": int(r.get("request_count") or 0),
                             "status_code": r.get("status_code"),
                             "retry_after_s": r.get("retry_after_s")})
            last_error, last_kind = r.get("error", ""), r.get("error_kind", "")
            if r.get("error_kind") in ("missing_unit", "missing_basis",
                                       "unauthorized_send", "endpoint_unconfirmed",
                                       "config_error", "no_key"):
                # 前置拦截与温度无关，重试无意义，立即原样返回
                r["runs"] = attempts
                r["planned_runs"] = planned_runs
                r["actual_requests"] = actual_requests
                r.setdefault("verification_status", "incomplete")
                r.setdefault("reconciled", False)
                r.setdefault("adopted", False)
                return r
            if r.get("error_kind") in ("auth", "billing", "rate_limit"):
                # 鉴权/计费/限流：继续发只会重复失败或加重限流，停发剩余
                # 轮次；计划数与实际请求数分开报告，本地结果不受影响。
                break
            continue
        d = r.get("data") or {}
        try:
            entry = {"ok": True,
                     "sum_cation_meq": float(d.get("sum_cation_meq")),
                     "sum_anion_meq": float(d.get("sum_anion_meq")),
                     "cbe_pct": float(d.get("cbe_pct")),
                     "steps": d.get("steps", ""),
                     "verification_status": r.get("verification_status", "incomplete"),
                     "reconciliation": r.get("reconciliation"),
                     "request_count": int(r.get("request_count") or 0)}
            if not all(math.isfinite(entry[k]) for k in
                       ("sum_cation_meq", "sum_anion_meq", "cbe_pct")):
                raise ValueError("non-finite")
        except (TypeError, ValueError):
            attempts.append({"ok": False, "error": "AI 返回数值不完整", "error_kind": "bad_response"})
            last_error, last_kind = "AI 返回数值不完整", "bad_response"
            continue
        attempts.append(entry)
        values.append(entry)
        model = r.get("model", model)
    invalid_runs = [{"run": i + 1, "reason": a.get("error", ""),
                     "error_kind": a.get("error_kind", "")}
                    for i, a in enumerate(attempts)
                    if not a.get("ok") and a.get("error_kind") in (
                        "breakdown_invalid", "arithmetic_invalid",
                        "reconciliation_invalid", "bad_response")]
    if not values:
        return {"ok": False, "error": last_error or "多次演算全部失败。",
                "error_kind": last_kind or "bad_response", "elapsed_ms": total_ms, "runs": attempts,
                "n_runs": 0, "adopted": False, "adopt_reason": "all_runs_invalid",
                "planned_runs": planned_runs, "actual_requests": actual_requests,
                "verification_status": ("mismatch" if any(
                    a.get("verification_status") == "mismatch" for a in attempts)
                    else "incomplete"),
                "reconciled": False,
                "invalid_runs": invalid_runs}
    def _spread(vals):
        return (max(vals) - min(vals)) if len(vals) > 1 else 0.0

    def _rel(rng, med):
        if med == 0:
            return 0.0 if rng == 0 else float("inf")
        return rng / abs(med)

    def _assess(subset):
        """对一组成功运行算三项中位数与分层稳定性判据（全集与排除后的
        子集共用同一套判据，保证排除前后口径一致）。"""
        med = {
            "sum_cation_meq": statistics.median(v["sum_cation_meq"] for v in subset),
            "sum_anion_meq": statistics.median(v["sum_anion_meq"] for v in subset),
            "cbe_pct": statistics.median(v["cbe_pct"] for v in subset),
        }
        s_sc = _spread([v["sum_cation_meq"] for v in subset])
        s_sa = _spread([v["sum_anion_meq"] for v in subset])
        r_sc = _rel(s_sc, med["sum_cation_meq"])
        r_sa = _rel(s_sa, med["sum_anion_meq"])
        s_cbe = _spread([v["cbe_pct"] for v in subset])
        sum_med = med["sum_cation_meq"] + med["sum_anion_meq"]
        gate = CBE_SPREAD_GATE_DILUTE if sum_med < DILUTE_SUM_THRESHOLD else CBE_SPREAD_GATE
        trig = []
        if r_sc > REL_SPREAD_GATE:
            trig.append(f"ΣC 相对极差 {r_sc * 100:.1f}% > 3%")
        if r_sa > REL_SPREAD_GATE:
            trig.append(f"ΣA 相对极差 {r_sa * 100:.1f}% > 3%")
        if s_cbe > gate:
            trig.append(f"CBE 极差 {s_cbe:.2f} > {gate:.1f} 个百分点")
        return {"median": med, "spread_cbe": s_cbe,
                "spread_sum_cation": s_sc, "spread_sum_anion": s_sa,
                "rel_spread_cation": r_sc, "rel_spread_anion": r_sa,
                "cbe_spread_gate": gate, "triggers": trig}

    full = _assess(values)
    assess = full
    adopted_values = values
    # 成功运行在 runs（attempts）中的下标，供 excluded_index 定位
    ok_positions = [i for i, a in enumerate(attempts) if a.get("ok")]
    excluded_run = None
    excluded_index = None
    exclusion_attempted = False
    exclusion_note = ""
    if full["triggers"] and len(values) >= 4:
        # v4.3 用户定版放宽规则：整体不稳时，逐个尝试排除一次成功运行
        # （整次的 ΣC/ΣA/CBE 一起排除），收集「排除后其余各次能通过同一套
        # 分层判据」的全部候选，再从中选被排除项 CBE 与全集中位数 CBE
        # 偏离最大的一次作为异常值——确定性规则：偏离并列时 max() 取扫描
        # 顺序中先出现者。有效运行不足 4 次时排除后余量过少，不做排除。
        exclusion_attempted = True
        candidates = []
        for j in range(len(values)):
            sub_assess = _assess(values[:j] + values[j + 1:])
            if not sub_assess["triggers"]:
                dev = abs(values[j]["cbe_pct"] - full["median"]["cbe_pct"])
                candidates.append((dev, j, sub_assess))
        if candidates:
            _dev, j, assess = max(candidates, key=lambda c: c[0])
            adopted_values = values[:j] + values[j + 1:]
            excluded_run = {"sum_cation_meq": values[j]["sum_cation_meq"],
                            "sum_anion_meq": values[j]["sum_anion_meq"],
                            "cbe_pct": values[j]["cbe_pct"]}
            excluded_index = ok_positions[j]
            exclusion_note = (f"已排除 1 次异常值：第 {excluded_index + 1} 次演算"
                              f"（CBE {excluded_run['cbe_pct']:+.2f}%），采用其余 {len(adopted_values)} 次中位数")
        else:
            exclusion_note = f"已逐个尝试排除 1 次异常值，剩余 {len(values) - 1} 次仍不稳定"
    median = assess["median"]
    unstable = bool(assess["triggers"])
    med_entry = min(adopted_values, key=lambda v: abs(v["cbe_pct"] - median["cbe_pct"]))
    data = dict(median)
    data["steps"] = med_entry.get("steps", "")
    if len(values) == 1:
        # 有效运行仅 1 次：无从做稳定性判定（极差恒为 0 不等于稳定），
        # 只过差异闸；采用时以 adopt_reason="single_run" 明示口径。
        # 用户设 N=1 与无效运行剔除后只剩 1 次，共用此口径。
        if software_cbe is not None and abs(median["cbe_pct"] - float(software_cbe)) > DELTA_GATE:
            adopted, adopt_reason = False, "delta_too_large"
        else:
            adopted, adopt_reason = True, "single_run"
    elif unstable:
        adopted, adopt_reason = False, "spread_too_large"
    elif software_cbe is not None and abs(median["cbe_pct"] - float(software_cbe)) > DELTA_GATE:
        # 差异闸对中位数与排除后的中位数一视同仁，排除不得绕过
        adopted, adopt_reason = False, "delta_too_large"
    else:
        adopted = True
        adopt_reason = "outlier_excluded" if excluded_run is not None else ""
    # 批 17：稳定性≠正确性。采用口径内任一轮未完成复核（缺逐离子
    # 清单等）时，带程序参考值的正式路径不得算已核对、拒绝采用并
    # 明示；未传参考值的旧调用只标 incomplete，不冒充已核对。
    incomplete_reasons = sorted({
        reason for v in adopted_values
        for reason in ((v.get("reconciliation") or {}).get("incomplete_reasons") or [])})
    verification_status = ("reconciled" if adopted_values and all(
        v.get("verification_status") == "reconciled" for v in adopted_values)
        else "incomplete")
    if adopted and software_reference is not None and verification_status != "reconciled":
        adopted, adopt_reason = False, "incomplete_reconciliation"
    return {"ok": True, "data": data, "model": model, "elapsed_ms": total_ms,
            "planned_runs": planned_runs, "actual_requests": actual_requests,
            "verification_status": verification_status,
            "reconciled": verification_status == "reconciled",
            "incomplete_reasons": incomplete_reasons,
            "runs": attempts, "n_runs": len(values), "median": median,
            "spread_cbe": assess["spread_cbe"],
            "spread_sum_cation": assess["spread_sum_cation"],
            "spread_sum_anion": assess["spread_sum_anion"],
            "rel_spread_cation": assess["rel_spread_cation"],
            "rel_spread_anion": assess["rel_spread_anion"],
            "cbe_spread_gate": assess["cbe_spread_gate"],
            "rel_spread_gate": REL_SPREAD_GATE,
            "stability": ("single" if len(values) == 1 else ("unstable" if unstable else "stable")),
            "stability_triggers": assess["triggers"],
            "spread_cbe_full": full["spread_cbe"],
            "rel_spread_cation_full": full["rel_spread_cation"],
            "rel_spread_anion_full": full["rel_spread_anion"],
            "stability_triggers_full": full["triggers"],
            "invalid_runs": invalid_runs,
            "excluded_run": excluded_run, "excluded_index": excluded_index,
            "exclusion_attempted": exclusion_attempted,
            "exclusion_note": exclusion_note,
            "adopted": adopted, "adopt_reason": adopt_reason}
