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


def resolve_water_bodies(sample_ids, rules, overrides=None, default: str = "地下水") -> dict[str, dict[str, str]]:
    """返回 {sample_id: {water_body, standard, source}}。

    source 记录来源（默认 / 规则 #n / 手动覆盖），界面据此解释每个样品的归属。
    """
    rules = normalize_rules(rules)
    overrides = normalize_overrides(overrides)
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
