"""多水体类型批量规则（前端呈现层，纯函数，不触碰科学计算后端）。

规则定义器语义（与界面文案一致）：
- 匹配方式：前缀 / 关键词（包含）/ 正则 / 区间（样品编号中首个整数落在 [起, 止]）。
- 优先级：手动覆盖 > 后定义的规则 > 先定义的规则 > 默认水体类型。
  实现上按列表顺序依次赋值、后者覆盖前者，最后统一施加手动覆盖。
- 每种水体类型自动匹配国标：地下水 → GB/T 14848-2017 III类；
  地表水 → GB 3838-2002 III类；饮用水 → GB 5749-2022。
"""
from __future__ import annotations

import re
from typing import Any

WATER_BODY_TYPES = ("地下水", "地表水", "饮用水")
MATCH_TYPES = ("前缀", "关键词", "正则", "区间")

STANDARD_BY_WATER_BODY = {
    "地下水": "GB/T 14848-2017 III类",
    "地表水": "GB 3838-2002 III类",
    "饮用水": "GB 5749-2022",
}

# 交接文档给出的示例规则，开箱即用地作为默认规则集。
DEFAULT_RULES: list[dict[str, str]] = [
    {"match_type": "前缀", "pattern": "GW", "water_body": "地下水"},
    {"match_type": "前缀", "pattern": "ZK", "water_body": "地下水"},
    {"match_type": "前缀", "pattern": "SW", "water_body": "地表水"},
    {"match_type": "前缀", "pattern": "R", "water_body": "地表水"},
    {"match_type": "前缀", "pattern": "DW", "water_body": "饮用水"},
]


def normalize_rules(raw: Any) -> list[dict[str, str]]:
    """把持久化/表单得到的任意结构收敛为合法规则列表（非法条目丢弃）。"""
    rules: list[dict[str, str]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        match_type = str(item.get("match_type") or "前缀")
        pattern = str(item.get("pattern") or "").strip()
        water_body = str(item.get("water_body") or "")
        if match_type not in MATCH_TYPES or not pattern or water_body not in WATER_BODY_TYPES:
            continue
        rules.append({"match_type": match_type, "pattern": pattern, "water_body": water_body})
    return rules


def normalize_overrides(raw: Any, valid_bodies: tuple[str, ...] = WATER_BODY_TYPES) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if str(v) in valid_bodies}


# --- 批 07：规则表达式校验（提交前定位拒绝，不再静默丢弃/交换） ---

def validate_rules(raw: Any) -> list[dict[str, Any]]:
    """逐条校验规则表达式，返回带位置的错误清单（空 = 全部合法）。

    normalize_rules 仍保留作历史偏好读取的容错层；新增/保存路径必须
    先过本校验，非法表达式不得静默丢弃、区间不得静默交换端点。
    """
    errors: list[dict[str, Any]] = []
    if raw is None:
        return errors
    if not isinstance(raw, (list, tuple)):
        return [{"index": None, "field": "rules", "message": "规则集必须是列表"}]
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            errors.append({"index": idx, "field": "rule", "message": f"规则 #{idx} 不是对象"})
            continue
        match_type = str(item.get("match_type") or "")
        pattern = str(item.get("pattern") or "").strip()
        water_body = str(item.get("water_body") or "")
        if match_type not in MATCH_TYPES:
            errors.append({"index": idx, "field": "match_type",
                           "message": f"规则 #{idx} 匹配方式非法：{match_type or '（空）'}，可选 {'/'.join(MATCH_TYPES)}"})
            continue
        if water_body not in WATER_BODY_TYPES:
            errors.append({"index": idx, "field": "water_body",
                           "message": f"规则 #{idx} 水体类型非法：{water_body or '（空）'}"})
        if not pattern:
            errors.append({"index": idx, "field": "pattern",
                           "message": f"规则 #{idx} 匹配模式为空"})
            continue
        if len(pattern) > 200:
            errors.append({"index": idx, "field": "pattern",
                           "message": f"规则 #{idx} 匹配模式过长（>200 字符）"})
            continue
        if match_type == "正则":
            try:
                re.compile(pattern)
            except re.error as exc:
                errors.append({"index": idx, "field": "pattern",
                               "message": f"规则 #{idx} 正则表达式非法：{pattern}（{exc}）"})
        elif match_type == "区间":
            m = re.fullmatch(r"\s*(\d+)\s*[-~至]\s*(\d+)\s*", pattern)
            if not m:
                errors.append({"index": idx, "field": "pattern",
                               "message": f"规则 #{idx} 区间表达式非法：{pattern}，应为如 1-50"})
            elif int(m.group(1)) > int(m.group(2)):
                errors.append({"index": idx, "field": "pattern",
                               "message": f"规则 #{idx} 区间起止颠倒：{pattern}，请写成 {m.group(2)}-{m.group(1)}"})
    return errors


# --- 批 07：手动覆盖按批次作用域（同号样品跨批不串用） ---
# 作用域键格式 "batch:<batch_id>|<sample_id>"；无作用域的历史键在
# 指定 batch_id 解析时不生效，须经 inherit_overrides 显式继承并留痕。

_SCOPE_PREFIX = "batch:"


def override_key(batch_id: str, sample_id: str) -> str:
    return f"{_SCOPE_PREFIX}{batch_id}|{sample_id}"


def scoped_overrides(overrides: Any, batch_id: str | None) -> dict[str, str]:
    """取某批次生效的手动覆盖 {sample_id: water_body}。

    batch_id 为 None 时保持历史口径（全部键按样品号生效，供旧调用）；
    指定批次时只认该批次作用域键，无作用域/他批键一律不串用。
    """
    clean = normalize_overrides(overrides)
    if batch_id is None:
        return {k: v for k, v in clean.items() if not k.startswith(_SCOPE_PREFIX)}
    prefix = f"{_SCOPE_PREFIX}{batch_id}|"
    return {k[len(prefix):]: v for k, v in clean.items() if k.startswith(prefix)}


def merge_scoped_overrides(overrides: Any, batch_id: str,
                           current: dict[str, str]) -> dict[str, str]:
    """把本批编辑结果写回覆盖集，保留他批与历史无作用域条目原样。"""
    merged = {k: v for k, v in normalize_overrides(overrides).items()
              if not k.startswith(f"{_SCOPE_PREFIX}{batch_id}|")}
    for sid, body in (current or {}).items():
        if body in WATER_BODY_TYPES:
            merged[override_key(batch_id, str(sid))] = body
    return merged


def inherit_overrides(overrides: Any, *, from_batch_id: str | None,
                      to_batch_id: str, sample_ids) -> tuple[dict[str, str], list[dict[str, str]]]:
    """显式继承覆盖到目标批次，返回 (新覆盖集, 继承记录)。

    from_batch_id 为 None 表示继承历史无作用域条目；只继承目标批次
    实际存在的样品号，记录逐条可查（样品/来源批次/水体类型）。
    """
    source = scoped_overrides(overrides, from_batch_id)
    wanted = {str(s) for s in sample_ids}
    records = [{"sample_id": sid, "from_batch_id": from_batch_id or "（历史无作用域）",
                "to_batch_id": to_batch_id, "water_body": source[sid]}
               for sid in sorted(wanted & set(source))]
    current = scoped_overrides(overrides, to_batch_id)
    for record in records:
        current[record["sample_id"]] = record["water_body"]
    return merge_scoped_overrides(overrides, to_batch_id, current), records


def _first_int(text: str) -> int | None:
    m = re.search(r"\d+", text or "")
    return int(m.group()) if m else None


def match_rule(sample_id: str, rule: dict[str, str]) -> bool:
    sid = str(sample_id or "")
    pattern = str(rule.get("pattern") or "")
    match_type = rule.get("match_type") or "前缀"
    if not pattern:
        return False
    if match_type == "前缀":
        return sid.upper().startswith(pattern.upper())
    if match_type == "关键词":
        return pattern.upper() in sid.upper()
    if match_type == "正则":
        try:
            return re.search(pattern, sid) is not None
        except re.error:
            return False
    if match_type == "区间":
        m = re.fullmatch(r"\s*(\d+)\s*[-~至]\s*(\d+)\s*", pattern)
        num = _first_int(sid)
        if not m or num is None:
            return False
        lo, hi = int(m.group(1)), int(m.group(2))
        return min(lo, hi) <= num <= max(lo, hi)
    return False


def resolve_water_bodies(sample_ids, rules, overrides=None, default: str = "地下水",
                         batch_id: str | None = None) -> dict[str, dict[str, str]]:
    """返回 {sample_id: {water_body, standard, source}}。

    source 记录来源（默认 / 规则 #n / 手动覆盖），界面据此解释每个样品的归属。
    优先级不变：手动覆盖 > 后定义规则 > 先定义规则 > 默认。
    指定 batch_id 时手动覆盖只认本批作用域键，同号跨批不串用。
    """
    rules = normalize_rules(rules)
    overrides = scoped_overrides(overrides, batch_id)
    if default not in WATER_BODY_TYPES:
        default = "地下水"
    resolved: dict[str, dict[str, str]] = {}
    for sid in sample_ids:
        sid = str(sid)
        body, source = default, "默认水体类型"
        for idx, rule in enumerate(rules, start=1):
            if match_rule(sid, rule):
                body = rule["water_body"]
                source = f"规则 #{idx}（{rule['match_type']} {rule['pattern']}）"
        if sid in overrides:
            body, source = overrides[sid], "手动覆盖"
        resolved[sid] = {
            "water_body": body,
            "standard": STANDARD_BY_WATER_BODY[body],
            "source": source,
        }
    return resolved


def summarize_water_bodies(resolved: dict[str, dict[str, str]]) -> str:
    """状态栏/报告用的一行摘要，如「地下水 3 · 地表水 1（GB 3838-2002 III类）」。"""
    counts: dict[str, int] = {}
    for info in (resolved or {}).values():
        counts[info["water_body"]] = counts.get(info["water_body"], 0) + 1
    if not counts:
        return "未设置"
    parts = []
    for body in WATER_BODY_TYPES:
        if body in counts:
            parts.append(f"{body} {counts[body]}")
    return " · ".join(parts)
