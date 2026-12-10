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
    error_kind: str = ""      # no_key / auth / timeout / network / server / bad_response


def _clean(text) -> str:
    return str(text or "").strip()


def resolve_config(secrets=None, overrides=None):
    """按 会话覆盖 → 环境变量 → secrets 的顺序解析配置。返回 dict，绝不返回 Key 片段以外的信息。

    调用方只应把 key 用于发请求，不得写日志。
    """
    ov = overrides or {}
    ov_key = _clean(ov.get("api_key"))
    ov_base = _clean(ov.get("base_url"))
    ov_model = _clean(ov.get("model"))

    env_key = _clean(os.environ.get(ENV_KEY))
    env_base = _clean(os.environ.get(ENV_BASE))
    env_model = _clean(os.environ.get("DEEPSEEK_MODEL"))

    sec_key = sec_base = sec_model = sec_runs = ""
    if secrets is not None:
        try:
            sec = secrets
            sec_key = _clean(sec.get("DEEPSEEK_API_KEY") or sec.get("deepseek_api_key"))
            sec_base = _clean(sec.get("DEEPSEEK_BASE_URL") or sec.get("deepseek_base_url"))
            sec_model = _clean(sec.get("DEEPSEEK_MODEL") or sec.get("deepseek_model"))
            sec_runs = _clean(sec.get("DEEPSEEK_DUAL_VERIFY_RUNS") or sec.get("deepseek_dual_verify_runs"))
        except Exception:
            pass  # secrets 不可用时不阻断环境变量路径

    key = ov_key or env_key or sec_key
    base = ov_base or env_base or sec_base
    model = ov_model or env_model or sec_model
    ov_runs = ov.get("dual_verify_runs")
    runs_raw = ov_runs if ov_runs not in (None, "") else (
        _clean(os.environ.get(ENV_RUNS)) or sec_runs)
    source = "session" if ov_key else ("env" if env_key else ("secrets" if sec_key else "none"))

    return {
        "api_key": key,
        "base_url": base or DEFAULT_BASE,
        "model": model or DEFAULT_MODEL,
        "dual_verify_runs": normalize_dual_verify_runs(runs_raw),
        "configured": bool(key),
        "key_source": source,
        "key_hint": (key[:3] + "…" + key[-2:]) if len(key) >= 8 else ("已设置" if key else "未设置"),
    }


def mask_secret(message: str, api_key: str) -> str:
    """把可能出现在第三方消息里的 Key 抹掉。"""
    if api_key and api_key in message:
        return message.replace(api_key, "***REDACTED***")
    return message


def build_messages(question, *, history=None, summary=None, max_history=8):
    """构造消息数组。summary 是用户主动粘贴的摘要文本，不是自动读盘。"""
    if not _clean(question):
        raise ValueError("问题不能为空")
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for turn in (history or [])[-max_history:]:
        role = turn.get("role")
        content = _clean(turn.get("content"))
        if role in ("user", "assistant") and content:
            msgs.append({"role": role, "content": content[:MAX_SUMMARY_CHARS]})
    if summary is not None and _clean(summary):
        msgs.append({"role": "user", "content": "以下是我主动提供的摘要（可能不完整）：\n\n"
                     + _clean(summary)[:MAX_SUMMARY_CHARS]})
    msgs.append({"role": "user", "content": _clean(question)})
    return msgs


def chat(question, *, config=None, history=None, summary=None, timeout=DEFAULT_TIMEOUT,
         session=None, retries=0, temperature=None):
    """发起一次对话请求。任何异常都转成 ChatResult(ok=False)，不向外抛。

    retries 默认 0：不静默重试，避免重复计费与不可复现的行为。
    temperature 默认 None → 沿用历史默认 0.3；需要可复现结果的调用方
    （如双重验证单次模式）显式传 0，不得借此改动其他调用的温度。
    """
    cfg = config or resolve_config()
    key = cfg.get("api_key") or ""
    if not key:
        return ChatResult(ok=False, error="未配置 DeepSeek API Key。请设置环境变量 "
                          f"{ENV_KEY} 或 Streamlit secrets。", error_kind="no_key")
    try:
        messages = build_messages(question, history=history, summary=summary)
    except ValueError as exc:
        return ChatResult(ok=False, error=str(exc), error_kind="bad_request")

    tmo = max(1.0, min(float(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    url = cfg.get("base_url", DEFAULT_BASE).rstrip("/") + "/chat/completions"
    payload = {"model": cfg.get("model", DEFAULT_MODEL), "messages": messages,
               "stream": False, "temperature": 0.3 if temperature is None else float(temperature)}
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

    caller = session or requests
    started = time.perf_counter()
    attempts = max(0, int(retries)) + 1
    last = ChatResult(ok=False, error="未发起", error_kind="network")
    for attempt in range(attempts):
        try:
            resp = caller.post(url, headers=headers, data=json.dumps(payload).encode("utf-8"),
                               timeout=(min(10.0, tmo), tmo))
        except requests.exceptions.Timeout:
            last = ChatResult(ok=False, error=f"请求超时（>{tmo:.0f} 秒）。可稍后重试或缩短问题。",
                              error_kind="timeout")
            continue
        except requests.exceptions.RequestException as exc:
            last = ChatResult(ok=False,
                              error="网络连接失败：" + mask_secret(str(exc), key)[:300],
                              error_kind="network")
            continue
        except Exception as exc:  # 兜底：绝不让异常冒泡打断页面
            last = ChatResult(ok=False,
                              error="请求异常：" + mask_secret(f"{type(exc).__name__}: {exc}", key)[:300],
                              error_kind="network")
            continue

        elapsed = int((time.perf_counter() - started) * 1000)
        status = getattr(resp, "status_code", 0)
        body = getattr(resp, "content", b"") or b""
        if status == 401 or status == 403:
            return ChatResult(ok=False, error="API Key 无效或无权限（HTTP %d）。请检查 Key 是否正确、是否已过期。" % status,
                              error_kind="auth", elapsed_ms=elapsed)
        if status == 429:
            last = ChatResult(ok=False, error="请求过于频繁（HTTP 429）。请稍后再试。",
                              error_kind="server", elapsed_ms=elapsed)
            continue
        if status >= 500:
            last = ChatResult(ok=False, error="服务端错误（HTTP %d）。请稍后重试。" % status,
                              error_kind="server", elapsed_ms=elapsed)
            continue
        if status != 200:
            detail = ""
            try:
                detail = str(json.loads(body.decode("utf-8", "replace")).get("error", {}).get("message", ""))
            except Exception:
                detail = body.decode("utf-8", "replace")
            return ChatResult(ok=False,
                              error=f"请求失败（HTTP {status}）。" + mask_secret(detail, key)[:200],
                              error_kind="server", elapsed_ms=elapsed)
        try:
            data = json.loads(body.decode("utf-8", "replace"))
            choice = (data.get("choices") or [{}])[0]
            text = _clean((choice.get("message") or {}).get("content"))
            if not text:
                return ChatResult(ok=False, error="服务返回了空内容。", error_kind="bad_response",
                                  elapsed_ms=elapsed)
            return ChatResult(ok=True, text=text, model=str(data.get("model") or cfg.get("model")),
                              usage=data.get("usage") or {}, elapsed_ms=elapsed)
        except Exception as exc:
            return ChatResult(ok=False, error="响应解析失败：" + mask_secret(f"{type(exc).__name__}"[:120], key),
                              error_kind="bad_response", elapsed_ms=elapsed)
    return last


DEEPSEEK_SECRET_KEYS = (
    "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL",
    "DEEPSEEK_DUAL_VERIFY_RUNS",
    "deepseek_api_key", "deepseek_base_url", "deepseek_model",
    "deepseek_dual_verify_runs",
)


def remove_deepseek_secrets(path) -> bool:
    """从 secrets.toml 文本中只删除 DeepSeek 的密钥条目，保留其他服务的密钥。

    处理顶层 DEEPSEEK_* 键与 [deepseek] 表，不整文件清空。
    文件不存在时返回 False；删除了条目返回 True。
    本函数只做文本处理，不读取/返回任何密钥值。
    """
    from pathlib import Path

    target = Path(path)
    if not target.exists():
        return False
    out_lines: list[str] = []
    in_ds_table = False
    removed = False
    for line in target.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_ds_table = stripped.lower() == "[deepseek]"
            if in_ds_table:
                removed = True
                continue
        if in_ds_table:
            removed = True
            continue
        key = stripped.split("=", 1)[0].strip() if "=" in stripped and not stripped.startswith("#") else ""
        if key in DEEPSEEK_SECRET_KEYS:
            removed = True
            continue
        out_lines.append(line)
    if removed:
        text = "\n".join(out_lines).strip("\n")
        target.write_text((text + "\n") if text else "", encoding="utf-8")
    return removed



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


def _read_toml_top_values(path) -> dict:
    """读取一个 TOML 文件的顶层标量值；文件缺失/损坏一律返回 {}，不抛。"""
    import tomllib
    from pathlib import Path

    target = Path(path)
    if not target.is_file():
        return {}
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, (str, int, float))}


def read_local_config(env=None, legacy_path=None) -> dict:
    """合并读取本机配置：旧位置打底、新位置覆盖（只取 DeepSeek 条目）。"""
    from pathlib import Path

    merged: dict = {}
    legacy = Path(legacy_path) if legacy_path is not None else legacy_local_config_path()
    for source in (_read_toml_top_values(legacy),
                   _read_toml_top_values(local_config_path(env))):
        for key in DEEPSEEK_SECRET_KEYS:
            if key in source:
                merged[key] = source[key]
    return merged


def effective_secrets(streamlit_secrets=None, env=None, legacy_path=None) -> dict:
    """供 resolve_config 使用的 secrets 视图：Streamlit secrets 打底，
    本机配置文件（旧位置回退 → 新位置优先）覆盖其中的 DeepSeek 条目。"""
    base: dict = {}
    if streamlit_secrets is not None:
        try:
            base = dict(streamlit_secrets.to_dict())  # Streamlit Secrets 对象
        except Exception:
            try:
                base = dict(streamlit_secrets)
            except Exception:
                base = {}
    base.update(read_local_config(env, legacy_path))
    return base


def save_local_config(api_key, base_url, model, runs=None, env=None) -> "Path":
    """把 DeepSeek 配置显式保存到新位置（数据主目录）。只写这一个文件，
    只写 DeepSeek 的四个条目；调用方（界面保存按钮）是唯一的写入入口——
    不点保存就不会落盘（会话内填写仅在会话内有效）。"""
    target = local_config_path(env)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f'DEEPSEEK_API_KEY = "{str(api_key).replace(chr(34), "")}"',
        f'DEEPSEEK_BASE_URL = "{str(base_url or DEFAULT_BASE).replace(chr(34), "")}"',
        f'DEEPSEEK_MODEL = "{str(model or DEFAULT_MODEL).replace(chr(34), "")}"',
        f'DEEPSEEK_DUAL_VERIFY_RUNS = "{normalize_dual_verify_runs(runs)}"',
    ]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def delete_local_config(env=None, legacy_path=None) -> tuple:
    """删除已保存的 DeepSeek 配置：新旧两个位置一并清除 DeepSeek 条目
    （其他服务的条目保留）。返回 (是否删掉了条目, 新位置路径)。"""
    from pathlib import Path

    new_path = local_config_path(env)
    legacy = Path(legacy_path) if legacy_path is not None else legacy_local_config_path()
    removed = remove_deepseek_secrets(new_path)
    removed = remove_deepseek_secrets(legacy) or removed
    return removed, new_path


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
            cbe_str = f"{float(cbe):+.2f}%" if cbe is not None else "N/A"
            cat_str = f"{float(cat):.2f}" if cat is not None else "N/A"
            ani_str = f"{float(ani):.2f}" if ani is not None else "N/A"
            lines.append(f"- 样品 {sid}: CBE={cbe_str}, 阳离子={cat_str} meq/L, 阴离子={ani_str} meq/L, 判定={st_name}")
        if len(rows) > max_samples:
            lines.append(f"（仅展示前 {max_samples} 个样品，共 {len(rows)} 个）")

    findings = list(qc_findings or [])
    if findings:
        f_counts = {}
        for f in findings:
            st_name = str(f.get("status") or "未知")
            f_counts[st_name] = f_counts.get(st_name, 0) + 1
        f_stat = "，".join(f"{k} {v} 项" for k, v in f_counts.items())
        lines.append(f"QC 检查（共 {len(findings)} 项）：{f_stat}")
        non_pass = [f for f in findings if str(f.get("status") or "").lower() not in ("pass", "ok", "通过")]
        shown = (non_pass or findings)[:max_findings]
        for f in shown:
            lines.append(f"- [{f.get('status', '')}] 规则 {f.get('rule_id', '')} / 样品 {f.get('sample_id', '')}: {f.get('message', '')}")
        if len(non_pass) > max_findings:
            lines.append(f"（仅展示前 {max_findings} 项异常/提醒记录）")

    return "\n".join(lines)[:MAX_SUMMARY_CHARS]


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


def dual_grade(diff_cbe) -> str | None:
    """双重验证一致判定分级：|ΔCBE| ≤ 0.2「一致」；0.2–1.0「近似一致」；> 1.0「差异」。

    数值与既有的一致率公式均不变，这里只给差值贴分级标签：真实 LLM 的
    算术精度很难稳定压进 0.2，分级让“近似一致”与真正的“差异”分开可见。
    """
    if diff_cbe is None:
        return None
    d = abs(float(diff_cbe))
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
        scale = max(abs(reported), abs(listed_sum), 1e-9)
        if abs(listed_sum - reported) / scale > BREAKDOWN_REL_TOL:
            return (f"逐项和与自报 {label} 不符"
                    f"（清单逐项和 {listed_sum:.4f} vs 自报 {reported:.4f}）")
    return None


def dual_verify_cbe(sample_id: str, raw_ions: list[dict], *, config=None, timeout=DEFAULT_TIMEOUT, session=None, temperature=0.0) -> dict:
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

    lines = [f"样品编号：{sample_id}", "实测离子浓度（请按下方换算规则换算为 meq/L 后计算）："]
    for item in usable:
        unit = item.get("raw_unit") or item.get("unit")
        lines.append(f"- {item.get('ion')}: {item.get('raw_value')} {unit}")

    res = chat(_dual_verify_question(), config=config, summary="\n".join(lines),
               timeout=timeout, session=session, temperature=temperature)
    if not res.ok:
        return {"ok": False, "error": res.error, "error_kind": res.error_kind, "elapsed_ms": res.elapsed_ms}
    parsed = _extract_json_block(res.text)
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "AI 返回格式非有效 JSON，无法自动比对。", "raw_text": res.text, "elapsed_ms": res.elapsed_ms}
    problem = breakdown_problem(parsed, raw_ions)
    if problem:
        return {"ok": False,
                "error": f"AI 逐离子清单未通过内部一致性校验：{problem}，该次演算无效。",
                "error_kind": "breakdown_invalid", "breakdown_problem": problem,
                "raw_text": res.text, "elapsed_ms": res.elapsed_ms}
    return {"ok": True, "data": parsed, "raw_text": res.text, "model": res.model, "elapsed_ms": res.elapsed_ms}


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
                          software_cbe=None) -> dict:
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
    attempts: list[dict] = []
    values: list[dict] = []
    total_ms = 0
    last_error, last_kind, model = "", "", ""
    for _ in range(max(1, int(runs))):
        r = dual_verify_cbe(sample_id, raw_ions, config=config, timeout=timeout,
                            session=session, temperature=temperature)
        total_ms += int(r.get("elapsed_ms") or 0)
        if not r.get("ok"):
            attempts.append({"ok": False, "error": r.get("error", ""), "error_kind": r.get("error_kind", "")})
            last_error, last_kind = r.get("error", ""), r.get("error_kind", "")
            if r.get("error_kind") == "missing_unit":
                # 单位缺失等前置拦截与温度无关，重试无意义，立即原样返回
                r["runs"] = attempts
                return r
            continue
        d = r.get("data") or {}
        try:
            entry = {"ok": True,
                     "sum_cation_meq": float(d.get("sum_cation_meq")),
                     "sum_anion_meq": float(d.get("sum_anion_meq")),
                     "cbe_pct": float(d.get("cbe_pct")),
                     "steps": d.get("steps", "")}
        except (TypeError, ValueError):
            attempts.append({"ok": False, "error": "AI 返回数值不完整", "error_kind": "bad_response"})
            last_error, last_kind = "AI 返回数值不完整", "bad_response"
            continue
        attempts.append(entry)
        values.append(entry)
        model = r.get("model", model)
    invalid_runs = [{"run": i + 1, "reason": a.get("error", "")}
                    for i, a in enumerate(attempts)
                    if not a.get("ok") and a.get("error_kind") == "breakdown_invalid"]
    if not values:
        return {"ok": False, "error": last_error or "多次演算全部失败。",
                "error_kind": last_kind or "bad_response", "elapsed_ms": total_ms, "runs": attempts,
                "n_runs": 0, "adopted": False, "adopt_reason": "all_runs_invalid",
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
    return {"ok": True, "data": data, "model": model, "elapsed_ms": total_ms,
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
