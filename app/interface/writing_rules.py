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

import math
from typing import Any

#: 建议的思考模式模型（双重验证页同口径提示）。
THINKING_MODELS = ("deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro")

WRITING_RULES = """【写作规矩（地下水化学，必须遵守）】
1. 只用给定数字：只能使用下方「数据摘要」与「数字清单」中出现的数字；缺失的信息一律写占位符 [TODO: …] 并在文末集中列出，绝不编造浓度、百分比、标准值、引用或采样细节。
2. 先 QA/QC 再解读：结果部分先报告 CBE 分布（范围、平均 |CBE|、合格率）与最大偏差样品及其处理口径，然后才谈水化学特征；合格/警告判级阈值引用下方数字清单中程序给出的本批阈值，不得自行假定阈值；CBE 未报清之前不下任何过程结论。
3. 单位即主张：浓度 mg/L、电荷 meq/L、Piper 类图件用 % meq/L，不混用、不静默换算；EC 统一 µS/cm 并注明原报单位；TDS/EC 必须注明实测、公式派生、模拟、外部未核实还是估算，公式派生/模拟不算实测覆盖率。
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


def _finite_values(profiles, key):
    """只取有限数值；NaN/Inf/非数值不进数字清单与判级统计。"""
    out = []
    for p in profiles:
        v = p.get(key)
        if v is None or isinstance(v, bool):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            out.append(f)
    return out


def _range_text(values: list[float], unit: str = "", fmt: str = ".2f") -> str:
    if not values:
        return "无数据"
    lo, hi = min(values), max(values)
    if lo == hi:
        return f"{lo:{fmt}}{unit}"
    return f"{lo:{fmt}} – {hi:{fmt}}{unit}"


def _resolve_thresholds(profiles, pass_limit, warn_limit):
    """R07：显式参数 > profiles 携带 cbe_thresholds > 默认 5/10。

    与 hydrochem_insights.resolve_cbe_thresholds 同口径独立实现
    （本模块纯函数、不依赖 insights），冲突/非法阈值抛 ValueError。
    """
    if (pass_limit is None or warn_limit is None) and profiles:
        carried = []
        for p in profiles:
            raw = p.get("cbe_thresholds") if isinstance(p, dict) else None
            if isinstance(raw, dict) and raw:
                pair = (raw.get("pass_limit", raw.get("pass_limit_pct")),
                        raw.get("warn_limit", raw.get("warn_limit_pct")))
                if pair not in carried:
                    carried.append(pair)
        if len(carried) > 1:
            raise ValueError(f"profiles 携带互相冲突的 CBE 阈值：{carried}")
        if carried:
            if pass_limit is None:
                pass_limit = carried[0][0]
            if warn_limit is None:
                warn_limit = carried[0][1]
    if pass_limit is None:
        pass_limit = 5.0
    if warn_limit is None:
        warn_limit = 10.0
    for name, value in (("pass_limit", pass_limit), ("warn_limit", warn_limit)):
        if isinstance(value, bool):
            raise ValueError(f"CBE 阈值 {name} 须为有限数值，收到 {value!r}")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"CBE 阈值 {name} 须为有限数值，收到 {value!r}") from exc
        if not math.isfinite(numeric):
            raise ValueError(f"CBE 阈值 {name} 须为有限数值，收到 {value!r}")
    pass_limit, warn_limit = float(pass_limit), float(warn_limit)
    if not 0.0 <= pass_limit <= warn_limit:
        raise ValueError(
            f"CBE 阈值须满足 0 ≤ pass_limit ≤ warn_limit，"
            f"收到 {pass_limit}/{warn_limit}")
    return pass_limit, warn_limit


def build_number_inventory(profiles: list[dict[str, Any]],
                           si_result: dict[str, Any] | None = None,
                           pass_limit=None, warn_limit=None) -> list[dict[str, str]]:
    """程序侧数字清单：全部数字由本函数从已核验 profiles 直接算出，
    每项标注来源。si_result 为 phreeqc_si_ext 的运行结果 dict（含
    rows/provenance）时追加 SI 条目。不读模型文本。"""
    pass_limit, warn_limit = _resolve_thresholds(
        profiles, pass_limit, warn_limit)
    inv: list[dict[str, str]] = []
    src_cbe = "工作台已核验 CBE 结果（extract_sample_profiles）"
    total = len(profiles)
    inv.append({"项目": "样品数", "数值": str(total), "来源": src_cbe})
    if total:
        # 批 B（R07）：与报告 KPI/评估同一双分母口径——按用户阈值
        # 数值判级（默认 |CBE|≤5 合格），有限值才进可算分母，
        # 状态文本与数值不一致时不采信状态，合格率永不 >100%。
        _vals = [_finite_values([p], "cbe_pct") for p in profiles]
        _comp = [v[0] for v in _vals if v]
        passed = sum(1 for v in _comp if abs(v) <= pass_limit + 1e-9)
        warned = sum(1 for v in _comp
                     if pass_limit + 1e-9 < abs(v) <= warn_limit + 1e-9)
        failed = sum(1 for v in _comp if abs(v) > warn_limit + 1e-9)
        _uncomp = total - len(_comp)
        if _comp:
            _rate_text = (
                f"{passed / total * 100:.1f}%（全体 {passed}/{total}）；"
                f"可算 {passed / len(_comp) * 100:.1f}%"
                f"（{passed}/{len(_comp)}）")
        else:
            _rate_text = (f"全体 {passed}/{total}；"
                          f"可算分母不可用（0/{total} 可算）")
        inv.append({"项目": "CBE 合格率",
                    "数值": _rate_text + f"；合格 {passed} / 警告 {warned} / "
                            f"不合格 {failed} / 不可计算 {_uncomp}，共 {total}"
                            f"（判级 |CBE|≤{pass_limit:g}% 合格、"
                            f"≤{warn_limit:g}% 警告）",
                    "来源": src_cbe + "；双分母（可算/全体）与报告 KPI 同口径"})
        cbes = _finite_values(profiles, "cbe_pct")
        if cbes:
            mean_abs = sum(abs(v) for v in cbes) / len(cbes)
            inv.append({"项目": "CBE 分布", "数值": _range_text(cbes, "%", "+.2f"),
                        "来源": src_cbe})
            inv.append({"项目": "平均 |CBE|", "数值": f"{mean_abs:.2f}%",
                        "来源": src_cbe})
            worst = max((p for p in profiles
                         if _finite_values([p], "cbe_pct")),
                        key=lambda p: abs(float(p["cbe_pct"])))
            inv.append({"项目": "最大 |CBE| 样品",
                        "数值": f"{worst.get('sample_id', '')}：{float(worst['cbe_pct']):+.2f}%",
                        "来源": src_cbe})
        cats = _finite_values(profiles, "sum_cation")
        anis = _finite_values(profiles, "sum_anion")
        if cats:
            inv.append({"项目": "ΣC 范围", "数值": _range_text(cats, " meq/L"), "来源": src_cbe})
        if anis:
            inv.append({"项目": "ΣA 范围", "数值": _range_text(anis, " meq/L"), "来源": src_cbe})
        tds = _finite_values(profiles, "tds")
        if tds:
            kinds = {p.get("tds_source") or ("估算" if p.get("tds_estimated") else "实测")
                     for p in profiles if _finite_values([p], "tds")}
            inv.append({"项目": "TDS 范围",
                        "数值": _range_text(tds, " mg/L", ".1f") + f"（{'/'.join(sorted(kinds))}）",
                        "来源": src_cbe})
        phs = _finite_values(profiles, "pH")
        if phs:
            inv.append({"项目": "pH 范围", "数值": _range_text(phs), "来源": src_cbe})
        ecs = _finite_values(profiles, "EC")
        if ecs:
            ekinds = {p.get("ec_source") or "实测" for p in profiles if _finite_values([p], "EC")}
            eorig = sorted({f"{p['ec_original_unit']}→µS/cm" for p in profiles
                            if p.get("ec_original_unit") not in (None, "µS/cm")})
            inv.append({"项目": "EC 范围",
                        "数值": _range_text(ecs, " µS/cm", ".1f") + f"（{'/'.join(sorted(ekinds))}"
                                + (f"；原报 {'；'.join(eorig)} 已换算" if eorig else "") + "）",
                        "来源": src_cbe})
        all_labels = sorted({lab for p in profiles for lab in (p.get("provenance_labels") or [])})
        if all_labels:
            inv.append({"项目": "来源状态标签", "数值": "；".join(all_labels),
                        "来源": "声明性质+核实状态+使用授权分离推导；公式派生/模拟/外部不计入实测覆盖率"})
        # B2: 数字清单声明规范化身份与非离子报告基准，论文不得把派生碱度
        # 或以 N 计原始值写成离子实测。
        basis_notes = sorted({
            f"{ion}={basis}" for p in profiles
            for ion, basis in (p.get("reporting_bases") or {}).items()
            if basis and basis != "ion"})
        if basis_notes:
            inv.append({"项目": "报告基准（已规范化为离子 mg/L）",
                        "数值": "；".join(basis_notes),
                        "来源": "核对步骤基准声明 + 单位阶段换算审计；"
                                "CaCO3/滴定碱度为派生 HCO3 当量，非实测"})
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
            vals = _finite_values(si_result["rows"], mineral)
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
    """组装发给思考模型的用户提示：规矩 + 任务 + 数字清单 + 数据摘要。

    R07：判级阈值从数字清单「CBE 合格率」项提取并显式点名引用，
    提示词不写死任何合格阈值。"""
    import re as _re
    _threshold_line = "【本批 CBE 判级阈值】以数字清单「CBE 合格率」项为准。"
    for _item in inventory or []:
        _m = _re.search(r"判级\s*\|CBE\|≤([0-9.]+)%\s*合格、≤([0-9.]+)%\s*警告",
                        str(_item.get("数值", "")))
        if _m:
            _threshold_line = (
                f"【本批 CBE 判级阈值】合格 |CBE|≤{_m.group(1)}%、"
                f"警告 ≤{_m.group(2)}%（引自数字清单，写作须按此引用）。")
            break
    return (WRITING_RULES + "\n\n" + _threshold_line + "\n\n"
            + DRAFT_TASK + "\n\n"
            "【数字清单（程序从已核验结果算出，写作只能引用这些数字）】\n"
            + inventory_to_markdown(inventory) + "\n\n"
            "【数据摘要】\n" + (summary_text or "（无）"))
