"""论文初稿扩展：写作规矩提示包 + 程序侧数字清单。

规矩蒸馏自本项目配套的地下水化学论文写作技能
（hydrogeochemistry-paper-writing：SKILL.md 硬规则、methods-results
骨架、routing 证据标准），压缩为一份可随源码分发的提示包。本模块只含
纯函数与常量：不调用网络、不读盘、不依赖 Streamlit，可独立单测。

分工（与技能原版一致，不在本页假装全量审计）：
- 本模块 + 论文初稿页：按规矩让思考模型出「方法 / 结果」初稿；
- 数字清单由**程序**从已核验结果直接算出（每项带来源），不从模型
  文本里摘——模型写错数字时，清单就是对账底稿；
- 主张—证据对照、逐句数字溯源等深度审计仍在软件外完成。
"""
from __future__ import annotations

from typing import Any

#: 建议的思考模式模型（双重验证页同口径提示）。
THINKING_MODELS = ("deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro")

WRITING_RULES = """【写作规矩（地下水化学，必须遵守）】
1. 只用给定数字：只能使用下方「数据摘要」与「数字清单」中出现的数字；缺失的信息一律写占位符 [TODO: …] 并在文末集中列出，绝不编造浓度、百分比、标准值、引用或采样细节。
2. 先 QA/QC 再解读：结果部分先报告 CBE 分布（范围、平均 |CBE|、±5% 合格率）与最大偏差样品及其处理口径，然后才谈水化学特征；CBE 未报清之前不下任何过程结论。
3. 单位即主张：浓度 mg/L、电荷 meq/L、Piper 类图件用 % meq/L，不混用、不静默换算；TDS 必须注明实测还是估算。
4. 范围随数字走：每条结果都带适用范围（水体类型构成、样品数）；单期采样不支持年际/季节变化结论，一类水体不支持区域性结论。
5. 图件不是证据本身：Piper/Gibbs 只能分类与提示；过程性表述（风化、蒸发、阳离子交换等）必须降格为与证据相称的措辞（如「与……一致」「提示可能」），并点名还缺哪类证据（离子比值、饱和指数、同位素、空间格局）才能坐实。
6. 标准点名：涉及国标参考时写全名与版本（地下水 GB/T 14848-2017 III 类、地表水 GB 3838-2002 III 类、饮用水 GB 5749-2022），只作筛查参考、不替代正式评价。
7. 水化学类型命名按舒卡列夫惯例（meq % ≥ 25% 的离子入名），全文同一名称。
8. 不确定性如实写：CBE 误差、SI 对 pH/温度的敏感性、单期采样的局限，写进讨论要点，不删、不粉饰。"""

DRAFT_TASK = """【任务】基于下方数据，为地下水化学论文起草两节初稿（中文）：
一、方法（要点式）：采样与样品构成、主要离子分析口径、CBE 质控口径（含合格判据与超限样品处理）、水化学分类方法；缺失的实验细节（仪器、检出限、保存方式等）用 [TODO: …] 占位，不许编造。
二、结果（先述后议）：先报 CBE 分布与合格率 → 一般水化学特征（pH/TDS 范围）→ 主要离子组成与水化学类型构成（计数与占比）→ （如有 SI）饱和指数格局；结果句只带数字、格局与比较，不写过程结论；最后单列「讨论要点（提纲）」3–5 条，每条注明支撑证据与还缺的证据。
文末附「[TODO] 清单」汇总全部占位符。"""


def writing_status_label(configured: bool, verified: bool) -> str:
    """论文初稿扩展的侧边栏状态：与 DeepSeek 连通状态绑定。"""
    if verified:
        return "🟢 已就绪（DeepSeek 已连通）"
    if configured:
        return "🟡 未就绪（DeepSeek 已配置，待验证）"
    return "⚪ 未就绪（未配置 DeepSeek API Key）"


def _range_text(values: list[float], unit: str = "", fmt: str = ".2f") -> str:
    if not values:
        return "无数据"
    lo, hi = min(values), max(values)
    if lo == hi:
        return f"{lo:{fmt}}{unit}"
    return f"{lo:{fmt}} – {hi:{fmt}}{unit}"


def build_number_inventory(profiles: list[dict[str, Any]],
                           si_result: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """程序侧数字清单：全部数字由本函数从已核验 profiles 直接算出，
    每项标注来源。si_result 为 phreeqc_si_ext 的运行结果 dict（含
    rows/provenance）时追加 SI 条目。不读模型文本。"""
    inv: list[dict[str, str]] = []
    src_cbe = "工作台已核验 CBE 结果（extract_sample_profiles）"
    total = len(profiles)
    inv.append({"项目": "样品数", "数值": str(total), "来源": src_cbe})
    if total:
        passed = sum(1 for p in profiles if p.get("status") == "合格")
        warned = sum(1 for p in profiles if p.get("status") == "警告")
        failed = sum(1 for p in profiles if p.get("status") == "不合格")
        inv.append({"项目": "CBE 合格率",
                    "数值": f"{passed / total * 100:.1f}%（合格 {passed} / 警告 {warned} / 不合格 {failed}，共 {total}）",
                    "来源": src_cbe})
        cbes = [float(p["cbe_pct"]) for p in profiles if p.get("cbe_pct") is not None]
        if cbes:
            mean_abs = sum(abs(v) for v in cbes) / len(cbes)
            inv.append({"项目": "CBE 分布", "数值": _range_text(cbes, "%", "+.2f"),
                        "来源": src_cbe})
            inv.append({"项目": "平均 |CBE|", "数值": f"{mean_abs:.2f}%",
                        "来源": src_cbe})
            worst = max((p for p in profiles if p.get("cbe_pct") is not None),
                        key=lambda p: abs(float(p["cbe_pct"])))
            inv.append({"项目": "最大 |CBE| 样品",
                        "数值": f"{worst.get('sample_id', '')}：{float(worst['cbe_pct']):+.2f}%",
                        "来源": src_cbe})
        cats = [float(p["sum_cation"]) for p in profiles if p.get("sum_cation") is not None]
        anis = [float(p["sum_anion"]) for p in profiles if p.get("sum_anion") is not None]
        if cats:
            inv.append({"项目": "ΣC 范围", "数值": _range_text(cats, " meq/L"), "来源": src_cbe})
        if anis:
            inv.append({"项目": "ΣA 范围", "数值": _range_text(anis, " meq/L"), "来源": src_cbe})
        tds = [float(p["tds"]) for p in profiles if p.get("tds") is not None]
        if tds:
            kinds = {p.get("tds_source") or ("估算" if p.get("tds_estimated") else "实测")
                     for p in profiles if p.get("tds") is not None}
            inv.append({"项目": "TDS 范围",
                        "数值": _range_text(tds, " mg/L", ".1f") + f"（{'/'.join(sorted(kinds))}）",
                        "来源": src_cbe})
        phs = [float(p["pH"]) for p in profiles if p.get("pH") is not None]
        if phs:
            inv.append({"项目": "pH 范围", "数值": _range_text(phs), "来源": src_cbe})
        types: dict[str, int] = {}
        for p in profiles:
            t = p.get("water_type") or "未知"
            types[t] = types.get(t, 0) + 1
        if types:
            top = max(types.items(), key=lambda kv: kv[1])
            inv.append({"项目": "主导水化学类型",
                        "数值": f"{top[0]}（{top[1]} 个，占 {top[1] / total * 100:.1f}%）",
                        "来源": "舒卡列夫分类（meq % ≥ 25%），工作台已核验结果"})
            inv.append({"项目": "水化学类型构成",
                        "数值": "；".join(f"{k} {v} 个" for k, v in
                                          sorted(types.items(), key=lambda kv: -kv[1])),
                        "来源": "舒卡列夫分类（meq % ≥ 25%），工作台已核验结果"})
    if si_result and si_result.get("rows"):
        prov = si_result.get("provenance") or {}
        src_si = (f"PHREEQC 扩展计算（{prov.get('version', '')} · "
                  f"{prov.get('database', 'phreeqc.dat')} · 温度 {prov.get('temperature_c', '')} °C）")
        for mineral, label in (("Calcite", "方解石"), ("Dolomite", "白云石"),
                               ("Gypsum", "石膏"), ("Halite", "岩盐")):
            vals = [float(r[mineral]) for r in si_result["rows"]
                    if r.get(mineral) is not None]
            if vals:
                inv.append({"项目": f"{label} SI 范围",
                            "数值": _range_text(vals, "", ".4f"), "来源": src_si})
    return inv


def inventory_to_markdown(inventory: list[dict[str, str]]) -> str:
    lines = ["| 项目 | 数值 | 来源 |", "|---|---|---|"]
    for item in inventory:
        lines.append(f"| {item.get('项目', '')} | {item.get('数值', '')} | {item.get('来源', '')} |")
    return "\n".join(lines)


def build_writing_prompt(summary_text: str, inventory: list[dict[str, str]]) -> str:
    """组装发给思考模型的用户提示：规矩 + 任务 + 数字清单 + 数据摘要。"""
    return (WRITING_RULES + "\n\n" + DRAFT_TASK + "\n\n"
            "【数字清单（程序从已核验结果算出，写作只能引用这些数字）】\n"
            + inventory_to_markdown(inventory) + "\n\n"
            "【数据摘要】\n" + (summary_text or "（无）"))
