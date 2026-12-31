"""水化学扩展分析与高颜值交互式矢量图件模块。

包含：
- 舒卡列夫水化学类型分类
- 地下水 (GB/T 14848-2017) / 地表水 (GB 3838-2002) / 饮用水 (GB 5749-2022) 标准参考对比
- 数据可用性与准确性综合评估
- 自包含交互式 Piper 三线图、Gibbs 图、CBE 偏差与阴阳离子平衡双图（带毛玻璃悬浮提示）

本模块只做只读扩展分析与可视化，不修改任何已注册的科学计算核心或项目状态。
"""
from __future__ import annotations

import html
import math
from typing import Any

from application.preparation_codecs import load_cleaning
from anonymization import share_precheck_text  # noqa: F401  R10 共享判定

WATER_STANDARDS = {
    "地下水": {
        "name": "GB/T 14848-2017 III类",
        "limits": {
            "pH": (6.5, 8.5, "无量纲"),
            "TDS": (None, 1000.0, "mg/L"),
            "Na": (None, 200.0, "mg/L"),
            "Cl": (None, 250.0, "mg/L"),
            "SO4": (None, 250.0, "mg/L"),
            "F": (None, 1.0, "mg/L"),
            "NO3": (None, 88.6, "mg/L (折NO3⁻)"),
        },
    },
    "地表水": {
        "name": "GB 3838-2002 III类",
        "limits": {
            "pH": (6.0, 9.0, "无量纲"),
            "Cl": (None, 250.0, "mg/L"),
            "SO4": (None, 250.0, "mg/L"),
            "F": (None, 1.0, "mg/L"),
            "NO3": (None, 44.3, "mg/L (折NO3⁻)"),
        },
    },
    "饮用水": {
        "name": "GB 5749-2022 参考",
        "limits": {
            "pH": (6.5, 8.5, "无量纲"),
            "TDS": (None, 1000.0, "mg/L"),
            "Na": (None, 200.0, "mg/L"),
            "Cl": (None, 250.0, "mg/L"),
            "SO4": (None, 250.0, "mg/L"),
            "F": (None, 1.0, "mg/L"),
            "NO3": (None, 44.3, "mg/L (折NO3⁻)"),
        },
    },
}

MOLAR_WEIGHT = {
    "Ca": (40.078, 2),
    "Mg": (24.305, 2),
    "Na": (22.990, 1),
    "K": (39.098, 1),
    "HCO3": (61.017, 1),
    "CO3": (60.009, 2),
    "Cl": (35.453, 1),
    "SO4": (96.063, 2),
    "NO3": (62.005, 1),
    "F": (18.998, 1),
    "NH4": (18.039, 1),
    "NO2": (46.005, 1),
}

MAJOR_EIGHT = ("Ca", "Mg", "Na", "K", "HCO3", "SO4", "Cl")


def _safe_float(val: Any) -> float | None:
    try:
        v = float(val)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 修复批 06（任务 06 / B01 / B02）：来源五轴分离模型。
# 声明来源性质、证据核实状态、使用授权、测量独立性、实际采用值是五件
# 不同的事，任何一轴都不得冒充另一轴：
# - 「核实通过」不定义是否实测；声明为实测但无正式核对记录时只能显示
#   「声明为实测·未核实」，不计入实测覆盖率，也不等于放行；
# - 使用授权（外部/模拟批准用于计算）不等于修正依据已核实；
# - 公式派生/模拟/估算不是独立测量，不计入实测覆盖率、不作独立互验。
# ---------------------------------------------------------------------------

EC_UNIT_FACTORS_TO_US_CM = {"µS/cm": 1.0, "μS/cm": 1.0, "uS/cm": 1.0, "mS/cm": 1000.0}


def ec_to_us_cm(value: float | None, unit: str | None) -> tuple[float | None, float | None]:
    """EC 声明单位 → µS/cm（B01：1.1 mS/cm = 1100 µS/cm）。

    单位未声明或不认识时返回 (None, None)，禁止把原值冒充 µS/cm 显示。
    """
    if value is None:
        return None, None
    factor = EC_UNIT_FACTORS_TO_US_CM.get(str(unit or "").strip())
    if factor is None:
        return None, None
    return value * factor, factor


def source_axis_label(*, declared_nature: str | None, verification_state: str | None,
                      authorization: str | None = None, synthetic: bool = False,
                      estimated: bool = False) -> str:
    """五轴 → 展示标签。只有声明实测且经正式核对才标「实测」。"""
    if estimated:
        return "估算"
    if synthetic:
        return "模拟"
    if authorization == "approved_for_calculation":
        return "外部处理·公式派生·未独立核实" if declared_nature == "formula_derived" \
            else "外部处理·未独立核实"
    if declared_nature == "formula_derived":
        return "公式派生"
    if declared_nature == "measured":
        return "实测" if verification_state == "formal_review" else "声明为实测·未核实"
    if declared_nature in ("synthetic", "simulated"):
        return "模拟"
    if declared_nature == "external":
        return "外部处理·未独立核实"
    return "未核实"


def measurement_independence(label: str | None) -> str:
    """标签 → 测量独立性：派生/模拟/估算非独立，外部/未核实为未知。"""
    if label == "实测":
        return "independent"
    if label in ("公式派生", "模拟", "估算", "外部处理·公式派生·未独立核实"):
        return "nonindependent_derived"
    return "unknown"


def _is_measured_profile_value(profile: dict[str, Any], value_key: str, source_key: str) -> bool:
    """实测覆盖率口径（B02）：只有标签恰为「实测」才计入。

    旧剖面（无来源标签键）保留历史口径：TDS 非估算、EC 有值即计入；
    带标签的新剖面中公式派生/模拟/外部/声明未核实一律不计。
    """
    if profile.get(value_key) is None:
        return False
    if source_key in profile:
        return profile.get(source_key) == "实测"
    if value_key == "tds":
        return not profile.get("tds_estimated")
    return True


def classify_shukarev(meq: dict[str, float]) -> dict[str, Any]:
    """根据主要阴阳离子毫克当量百分比（>=25% 规则）计算舒卡列夫水化学类型。

    B2 口径：NH4 参与分类（并入 Na+K 组，舒卡列夫惯例），不进 TDS 估算。
    批 15：Ca/Mg/Na/K/HCO3/SO4/Cl 为 Piper/分类必需项，任一缺测或
    非有限/负值即「数据不足」，不按 0 伪造百分比与水型。CO3/NH4 为
    可选组分（碱度以 HCO3 计时 CO3 可不报），缺失不阻断但不宣称实测 0。
    """
    _required = ("Ca", "Mg", "Na", "K", "HCO3", "SO4", "Cl")
    _vals = {k: _safe_float(meq.get(k)) for k in _required + ("CO3", "NH4")}
    if any(_vals[k] is None or _vals[k] < 0 for k in _required) or \
            any(_vals[k] is not None and _vals[k] < 0 for k in ("CO3", "NH4")):
        return {
            "water_type": "数据不足",
            "cation_pct": {"Ca": 0.0, "Mg": 0.0, "Na+K": 0.0},
            "anion_pct": {"HCO3+CO3": 0.0, "SO4": 0.0, "Cl": 0.0},
        }
    ca = _vals["Ca"]
    mg = _vals["Mg"]
    nak = _vals["Na"] + _vals["K"] + (_vals["NH4"] or 0.0)
    cat_total = ca + mg + nak

    hco3 = _vals["HCO3"] + (_vals["CO3"] or 0.0)
    so4 = _vals["SO4"]
    cl = _vals["Cl"]
    ani_total = hco3 + so4 + cl

    if cat_total <= 0 or ani_total <= 0:
        return {
            "water_type": "数据不足",
            "cation_pct": {"Ca": 0.0, "Mg": 0.0, "Na+K": 0.0},
            "anion_pct": {"HCO3+CO3": 0.0, "SO4": 0.0, "Cl": 0.0},
        }

    cat_pct = {
        "Ca": ca / cat_total * 100.0,
        "Mg": mg / cat_total * 100.0,
        "Na+K": nak / cat_total * 100.0,
    }
    ani_pct = {
        "HCO3+CO3": hco3 / ani_total * 100.0,
        "SO4": so4 / ani_total * 100.0,
        "Cl": cl / ani_total * 100.0,
    }

    cat_labels = [("Ca", cat_pct["Ca"]), ("Mg", cat_pct["Mg"]), ("Na", cat_pct["Na+K"])]
    ani_labels = [("HCO3", ani_pct["HCO3+CO3"]), ("SO4", ani_pct["SO4"]), ("Cl", ani_pct["Cl"])]

    major_cat = [name for name, pct in sorted(cat_labels, key=lambda x: -x[1]) if pct >= 25.0] or [
        max(cat_labels, key=lambda x: x[1])[0]
    ]
    major_ani = [name for name, pct in sorted(ani_labels, key=lambda x: -x[1]) if pct >= 25.0] or [
        max(ani_labels, key=lambda x: x[1])[0]
    ]

    return {
        "water_type": f"{'·'.join(major_ani)}-{'·'.join(major_cat)}",
        "cation_pct": cat_pct,
        "anion_pct": ani_pct,
    }


def evaluate_water_standard(mg_vals: dict[str, float], water_body: str = "地下水") -> dict[str, Any]:
    """根据水体类型（地下水/地表水/饮用水）对照对应国家标准做快速参考比对。"""
    std = WATER_STANDARDS.get(water_body, WATER_STANDARDS["地下水"])
    exceeded = []
    checked = 0
    for key, (low, high, unit) in std["limits"].items():
        val = mg_vals.get(key)
        if val is None:
            continue
        checked += 1
        if low is not None and val < low:
            exceeded.append(f"{key}={val:.2f} (<{low})")
        elif high is not None and val > high:
            exceeded.append(f"{key}={val:.2f} (>{high} {unit})")

    if checked == 0:
        return {"standard": std["name"], "summary": "无可用指标", "exceeded": [], "ok": None}
    if not exceeded:
        return {"standard": std["name"], "summary": f"所测 {checked} 项均符合 {std['name']} 参考", "exceeded": [], "ok": True}
    return {"standard": std["name"], "summary": f"超出 {std['name']}：" + "，".join(exceeded), "exceeded": exceeded, "ok": False}


def evaluate_gb14848(mg_vals: dict[str, float]) -> dict[str, Any]:
    """向后兼容别名：按地下水 GB/T 14848-2017 III 类比对。"""
    return evaluate_water_standard(mg_vals, "地下水")



def resolve_cbe_thresholds(profiles=None, pass_limit=None, warn_limit=None,
                           thresholds=None):
    """解析 CBE 判级阈值（R07）：显式参数 > profiles 携带的结构化
    阈值（extract_sample_profiles 从 CBE artifact request/attrs
    写入的 cbe_thresholds）> 默认 5/10。阈值须有限且
    0 ≤ pass ≤ warn，否则 ValueError，不静默回退默认。"""
    if thresholds is not None:
        if not isinstance(thresholds, dict):
            raise ValueError(f"CBE 阈值须为 dict，收到 {thresholds!r}")
        if pass_limit is None:
            pass_limit = thresholds.get(
                "pass_limit", thresholds.get("pass_limit_pct"))
        if warn_limit is None:
            warn_limit = thresholds.get(
                "warn_limit", thresholds.get("warn_limit_pct"))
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
            raise ValueError(
                f"profiles 携带互相冲突的 CBE 阈值：{carried}，拒绝判级")
        if carried:
            if pass_limit is None:
                pass_limit = carried[0][0]
            if warn_limit is None:
                warn_limit = carried[0][1]
    if pass_limit is None:
        pass_limit = 5.0
    if warn_limit is None:
        warn_limit = 10.0
    for name, value in (("pass_limit", pass_limit),
                        ("warn_limit", warn_limit)):
        if isinstance(value, bool) or _safe_float(value) is None:
            raise ValueError(f"CBE 阈值 {name} 须为有限数值，收到 {value!r}")
    pass_limit, warn_limit = float(pass_limit), float(warn_limit)
    if not 0.0 <= pass_limit <= warn_limit:
        raise ValueError(
            f"CBE 阈值须满足 0 ≤ pass_limit ≤ warn_limit，"
            f"收到 {pass_limit}/{warn_limit}")
    return pass_limit, warn_limit


def cbe_pass_stats(profiles: list[dict[str, Any]], pass_limit=None,
                   warn_limit=None, *, thresholds=None) -> dict[str, Any]:
    """CBE 合格率双分母统一口径（批 B，R07）。

    判级以数值 |CBE| 与阈值为准（默认 ≤5% 合格、≤10% 警告、
    >10% 不合格；用户在 CBE 页设定的阈值经 profiles 携带或显式
    参数贯通），不采信可能与数值不一致的 status 文本；可算分母
    只计有限数值（None/NaN/Inf/非数值不进分母），合格分子恒为
    可算子集，合格率永不 >100%。报告 KPI、评估与论文数字清单
    共用此口径（writing_rules 按同一规则独立实现并由测试对账）。
    状态文本规范名为「不可计算」（核心 STATUS_NOT_COMPUTABLE），
    旧「不可算」兼容识别。
    """
    pass_limit, warn_limit = resolve_cbe_thresholds(
        profiles, pass_limit, warn_limit, thresholds)
    total = len(profiles)
    vals = [None if isinstance(p.get("cbe_pct"), bool)
            else _safe_float(p.get("cbe_pct")) for p in profiles]
    computable_vals = [v for v in vals if v is not None]
    computable = len(computable_vals)
    passed = sum(1 for v in computable_vals if abs(v) <= pass_limit + 1e-9)
    warned = sum(1 for v in computable_vals
                 if pass_limit + 1e-9 < abs(v) <= warn_limit + 1e-9)
    failed = sum(1 for v in computable_vals if abs(v) > warn_limit + 1e-9)
    inconsistent = 0
    for p, v in zip(profiles, vals):
        numeric = ("不可计算" if v is None else
                   "合格" if abs(v) <= pass_limit + 1e-9 else
                   "警告" if abs(v) <= warn_limit + 1e-9 else "不合格")
        status = p.get("status")
        if status == "不可算":
            status = "不可计算"
        if status in ("合格", "警告", "不合格", "不可计算") \
                and status != numeric:
            inconsistent += 1
    rate_total = passed / total * 100.0 if total else 0.0
    rate_comp = passed / computable * 100.0 if computable else None
    if computable:
        label = (f"可算 {passed}/{computable}（{rate_comp:.1f}%）；"
                 f"全体 {passed}/{total}（{rate_total:.1f}%）")
    elif total:
        label = f"可算分母不可用（0/{total} 可算）；全体 {passed}/{total}"
    else:
        label = "可算分母不可用（0/0）；全体 0/0"
    return {"total": total, "computable": computable, "passed": passed,
            "warned": warned, "failed": failed,
            "uncomputable": total - computable,
            "inconsistent": inconsistent,
            "pass_limit": pass_limit, "warn_limit": warn_limit,
            "rate_total": rate_total, "rate_computable": rate_comp,
            "label": label, "values": computable_vals}

def assess_data_quality(profiles: list[dict[str, Any]], qc_findings: list[dict[str, Any]] | None = None,
                        pass_limit=None, warn_limit=None, *, thresholds=None) -> dict[str, Any]:
    """详细评估本批数据的准确性（CBE 误差、系统偏差）与可用性（离子/辅助指标完整率、QC）。

    R07：判级阈值 pass_limit/warn_limit（默认 5/10）或 profiles
    携带的 cbe_thresholds 贯通合格率、整改名单与最大偏差提示。
    """
    pass_limit, warn_limit = resolve_cbe_thresholds(
        profiles, pass_limit, warn_limit, thresholds)
    total = len(profiles)
    if total == 0:
        return {
            "grade": "无数据",
            "accuracy_score": 0.0,
            "usability_score": 0.0,
            "cbe_pass_rate": 0.0,
            "cbe_pass_rate_computable": None,
            "cbe_passed": 0,
            "cbe_computable": 0,
            "cbe_total": 0,
            "cbe_pass_rate_label": "可算分母不可用（0/0）；全体 0/0",
            "cbe_coverage_pct": 0.0,
            "cbe_status_inconsistent": 0,
            "cbe_pass_limit": pass_limit,
            "cbe_warn_limit": warn_limit,
            "mean_abs_cbe": None,
            "max_abs_cbe": None,
            "max_abs_sample": None,
            "bias_direction": "无",
            "ion_coverage_pct": 0.0,
            "measured_tds_pct": 0.0,
            "measured_ec_pct": 0.0,
            "qc_summary": "未运行 QC",
            "notes": ["暂无已核验样品。"],
            "remediation": [{"level": "高", "text": "先完成导入、核对与 CBE 计算，再进行可用性评估。"}],
        }

    # R07 双分母并列（批 B 统一 cbe_pass_stats）：数值判级、有限值
    # 分母，状态与数值不一致不采信状态，合格率永不 >100%。
    _stats = cbe_pass_stats(profiles, pass_limit, warn_limit)
    cbe_vals = _stats["values"]
    passed = _stats["passed"]
    computable = _stats["computable"]
    pass_rate = _stats["rate_total"]
    pass_rate_computable = _stats["rate_computable"]
    pass_rate_label = _stats["label"]
    mean_abs = sum(abs(v) for v in cbe_vals) / len(cbe_vals) if cbe_vals else None
    max_p = max((p for p in profiles
                 if _safe_float(p.get("cbe_pct")) is not None),
                key=lambda x: abs(_safe_float(x["cbe_pct"])), default=None)

    pos_cnt = sum(1 for v in cbe_vals if v > 2.0)
    neg_cnt = sum(1 for v in cbe_vals if v < -2.0)
    if pos_cnt > len(cbe_vals) * 0.6:
        bias_dir = "整体偏正（阳离子偏高，可能存在 HCO₃⁻/SO₄²⁻/NO₃⁻ 漏测或偏低）"
    elif neg_cnt > len(cbe_vals) * 0.6:
        bias_dir = "整体偏负（阴离子偏高，可能存在 Na⁺/Ca²⁺ 漏测或碱度滴定偏高）"
    else:
        bias_dir = "无明显单向系统偏差"

    # 主要离子覆盖率
    cov_list = []
    for p in profiles:
        present = sum(1 for k in MAJOR_EIGHT if k in p.get("meq", {}))
        cov_list.append(present / len(MAJOR_EIGHT) * 100.0)
    ion_cov = sum(cov_list) / len(cov_list)

    # B02：公式派生/模拟/外部/声明未核实不算实测覆盖率。
    measured_tds_cnt = sum(1 for p in profiles if _is_measured_profile_value(p, "tds", "tds_source"))
    measured_tds_pct = measured_tds_cnt / total * 100.0
    measured_ec_cnt = sum(1 for p in profiles if _is_measured_profile_value(p, "EC", "ec_source"))
    measured_ec_pct = measured_ec_cnt / total * 100.0
    tds_source_counts: dict[str, int] = {}
    ec_source_counts: dict[str, int] = {}
    for p in profiles:
        if p.get("tds") is not None:
            lab = p.get("tds_source") or ("估算" if p.get("tds_estimated") else "实测")
            tds_source_counts[lab] = tds_source_counts.get(lab, 0) + 1
        if p.get("EC") is not None:
            lab = p.get("ec_source") or "实测"
            ec_source_counts[lab] = ec_source_counts.get(lab, 0) + 1

    qc_list = list(qc_findings or [])
    if qc_list:
        qc_non_pass = sum(1 for f in qc_list if str(f.get("status") or "").lower() not in ("pass", "ok", "通过"))
        qc_summary = f"共 {len(qc_list)} 项，异常/提示 {qc_non_pass} 项"
    else:
        qc_summary = "尚未运行 QC 检查"

    # R07：真零误差不得当缺失（mean_abs=0 优于 0.01）；无可算样品时
    # 误差项为 0 且合格率项不可用按 0，不给假分。批 B：准确性评分
    # 按可算覆盖率折算（1 合格+9 不可算不得满分），并在 notes 明示
    # 可算口径；全可算时与原公式一致。
    _err_term = max(0.0, 10.0 - mean_abs) * 3.0 if mean_abs is not None else 0.0
    _rate_term = (pass_rate_computable or 0.0) * 0.7
    _coverage = computable / total if total else 0.0
    acc_score = max(0.0, min(100.0, (_rate_term + _err_term) * _coverage))
    use_score = max(0.0, min(100.0, ion_cov * 0.75 + measured_tds_pct * 0.25))

    if pass_rate >= 85.0 and ion_cov >= 85.0:
        grade = "高可用（可直接用于水化学成因与评价）"
    elif pass_rate >= 60.0 and ion_cov >= 70.0:
        grade = "有条件可用（建议复核超标/警告样品）"
    else:
        grade = "需复核后使用（失衡率较高或关键离子缺失）"

    notes = []
    if computable < total:
        notes.append(
            f"准确性评分按可算覆盖率折算：可算 {computable}/{total}"
            f"（覆盖 {_coverage * 100:.1f}%），不可计算样品不进可算分母、"
            "也不按合格计。")
    if _stats["inconsistent"]:
        notes.append(
            f"有 {_stats['inconsistent']} 个样品状态文本与 CBE 数值判级"
            "不一致，合格率已按数值判级统计，请复核状态来源。")
    if mean_abs is not None:
        notes.append(f"平均绝对电荷平衡误差 |CBE| = {mean_abs:.2f}%（CBE 合格率 {pass_rate_label}；"
                     f"判级阈值：合格 |CBE|≤{pass_limit:g}%、警告 ≤{warn_limit:g}%）。")
    if max_p is not None and abs(_safe_float(max_p["cbe_pct"])) > pass_limit:
        notes.append(f"最大偏差样品为 {max_p['sample_id']}（CBE = {_safe_float(max_p['cbe_pct']):+.2f}%），建议优先复核。")
    if measured_tds_pct < 100.0:
        notes.append(f"实测 TDS 覆盖率 {measured_tds_pct:.0f}%（公式派生/模拟/外部/估算不计入实测）；"
                     f"TDS 来源构成 {tds_source_counts}。缺失样品已自动用离子总和近似估算用于 Gibbs 图。")
    if not qc_list:
        notes.append("尚未执行 QC 规则检查，建议展开「质量检查与诊断」运行一次。")
    if measured_ec_pct < 100.0:
        notes.append(f"实测 EC 覆盖率 {measured_ec_pct:.0f}%（公式派生/模拟/外部不计入实测）；"
                     f"EC 来源构成 {ec_source_counts}。非实测 EC 不能做独立 TDS/EC 一致性互验。")

    # 分级整改建议（高=影响结论须先处理；中=影响完整性；低=完善性建议）
    remediation: list[dict[str, str]] = []
    # R07：整改名单按当前阈值数值判级，不采信可能过期的状态文本。
    failed_profiles = [p for p in profiles
                       if _safe_float(p.get("cbe_pct")) is not None
                       and abs(_safe_float(p["cbe_pct"])) > warn_limit + 1e-9]
    warned_profiles = [p for p in profiles
                       if _safe_float(p.get("cbe_pct")) is not None
                       and pass_limit + 1e-9 < abs(_safe_float(p["cbe_pct"]))
                       <= warn_limit + 1e-9]
    if failed_profiles:
        remediation.append({"level": "高", "text": "不合格样品须优先复核原始检测记录与单位换算："
                            + "、".join(p["sample_id"] for p in failed_profiles[:5])
                            + ("…" if len(failed_profiles) > 5 else "")})
    if pos_cnt > len(cbe_vals) * 0.6 or neg_cnt > len(cbe_vals) * 0.6:
        remediation.append({"level": "高", "text": "存在单向系统偏差，优先排查漏测离子与碱度滴定/单位口径（见系统偏差方向）。"})
    if warned_profiles:
        remediation.append({"level": "中", "text": "警告样品建议复测或核对录入："
                            + "、".join(p["sample_id"] for p in warned_profiles[:5])
                            + ("…" if len(warned_profiles) > 5 else "")})
    if ion_cov < 100.0:
        remediation.append({"level": "中", "text": f"八大离子覆盖率 {ion_cov:.1f}%，补齐缺失的主要离子后再做成因判别。"})
    if measured_tds_pct < 100.0:
        remediation.append({"level": "中", "text": "部分样品 TDS 非实测（估算/公式派生/模拟/外部），正式评价前应补测 TDS 实测值。"})
    if measured_ec_pct < 100.0:
        remediation.append({"level": "低", "text": "部分样品缺实测 EC（或 EC 非实测来源），建议补测以便与 TDS 独立互验。"})
    if not qc_list:
        remediation.append({"level": "低", "text": "尚未运行 QC 检查，建议运行一次并处理异常/提示项。"})
    if not remediation:
        remediation.append({"level": "低", "text": "本批数据完整性与平衡质量良好，无强制整改项；按常规流程归档即可。"})

    return {
        "grade": grade,
        "accuracy_score": round(acc_score, 1),
        "usability_score": round(use_score, 1),
        "cbe_pass_rate": round(pass_rate, 1),
        "cbe_pass_rate_computable": (round(pass_rate_computable, 1)
                                     if pass_rate_computable is not None else None),
        "cbe_passed": passed,
        "cbe_computable": computable,
        "cbe_total": total,
        "cbe_pass_rate_label": pass_rate_label,
        "cbe_coverage_pct": round(_coverage * 100.0, 1),
        "cbe_status_inconsistent": _stats["inconsistent"],
        "cbe_pass_limit": pass_limit,
        "cbe_warn_limit": warn_limit,
        "mean_abs_cbe": round(mean_abs, 2) if mean_abs is not None else None,
        "max_abs_cbe": round(abs(_safe_float(max_p["cbe_pct"])), 2) if max_p else None,
        "max_abs_sample": max_p["sample_id"] if max_p else None,
        "bias_direction": bias_dir,
        "ion_coverage_pct": round(ion_cov, 1),
        "measured_tds_pct": round(measured_tds_pct, 1),
        "measured_ec_pct": round(measured_ec_pct, 1),
        "tds_source_counts": tds_source_counts,
        "ec_source_counts": ec_source_counts,
        "qc_summary": qc_summary,
        "notes": notes,
        "remediation": remediation,
    }


def extract_sample_profiles(
    svc, view, batch_id: str, selected: dict, *, water_body: str = "地下水",
    water_bodies: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """从已核验的 CBE 结果与清洗产物中提取每个样品的完整水化学剖面。

    water_bodies：{sample_id: {"water_body": ..., "source": ...}}，由水体规则
    定义器（water_rules.resolve_water_bodies）解析；给出时每个样品按各自的
    水体类型匹配国标，未给出时全批回退到 water_body 单一类型（旧行为）。

    修复批 06 五轴分离：剖面严格遵循纳入行（included_rows）、有效选源
    （mapping.effective_columns 的选中列）与更正记录（corrections）；
    TDS/EC 标签由声明性质+核实状态+使用授权推导，导入表里有值不再
    自动等于实测（B02）；EC 按声明单位规范化为 µS/cm（B01），原值/
    原单位/换算因子保留在 ec_provenance。采用值与原文分开携带。
    """
    frame = selected["result"].cbe
    object_id = selected["object_id"]
    # R07：用户 CBE 阈值随剖面走（artifact request 优先，其次结果
    # frame attrs 快照），报告 KPI/评估/论文清单无显式参数时亦按
    # 同一阈值判级，不再写死 5/10 与状态文本打架。
    _artifact = selected.get("artifact") or {}
    _req_thresholds = (_artifact.get("request") or {}).get("thresholds")
    _attr_thresholds = getattr(frame, "attrs", {}).get("cbe_thresholds")
    _raw_thresholds = _req_thresholds or _attr_thresholds or {}
    _pass = _safe_float(_raw_thresholds.get(
        "pass_limit", _raw_thresholds.get("pass_limit_pct")))
    _warn = _safe_float(_raw_thresholds.get(
        "warn_limit", _raw_thresholds.get("warn_limit_pct")))
    cbe_thresholds = ({"pass_limit_pct": _pass, "warn_limit_pct": _warn}
                      if _pass is not None and _warn is not None
                      else {"pass_limit_pct": 5.0, "warn_limit_pct": 10.0})
    batch = view.state["batches"][batch_id]
    prep_raw = batch.get("preparation", {}) or {}
    mapping = prep_raw.get("mapping") or {}
    included_rows = set(mapping.get("included_rows") or [])
    included_samples = {str(s) for s in frame.index}
    effective_columns = mapping.get("effective_columns") or {}

    from ph_origin import adopted_ph_source, ph_label

    # --- 声明五轴（逐指标）：性质 / 核实 / 授权 / 模拟识别 ---
    decl_by_metric: dict[str, dict[str, Any]] = {}
    unit_by_letter: dict[str, str] = {}
    prep_state: dict[str, Any] = {}
    try:
        from workspace_runtime import preparation as _prep_view

        prep_state = _prep_view(batch)
    except Exception:
        prep_state = {}
    reviews = {r.get("review_id"): r for r in prep_state.get("review_records", [])}
    grants_by_column: dict[int, dict[str, Any]] = {}
    grant_is_synthetic = lambda grant: False  # noqa: E731 导入失败兜底
    try:
        from ui_approved_calculation import current_authorizations, grant_is_synthetic

        for grant in current_authorizations(prep_state, view.project_id, batch_id):
            for col in grant.get("columns", []):
                grants_by_column[int(col)] = grant
    except Exception:
        grants_by_column = {}
    for d in prep_state.get("input_declarations", []):
        if d.get("column_role") != "input":
            continue
        metric = str(d.get("metric_selection") or "")
        if not metric:
            continue
        unit = (d.get("effective") or {}).get("unit")
        if unit and d.get("column_letter"):
            unit_by_letter[str(d["column_letter"])] = str(unit)
        # 有效选源：同指标多列时只认 mapping 选中的列，其余列不进剖面。
        chosen_col = effective_columns.get(metric)
        if chosen_col is not None and int(d.get("column_index") or -1) != int(chosen_col):
            continue
        if metric in decl_by_metric:
            decl_by_metric[metric]["ambiguous_source"] = True
            continue
        nature = (d.get("effective") or {}).get("source_nature")
        review = reviews.get((d.get("axis_reviews") or {}).get("source_nature")) or {}
        verification = "formal_review" if review.get("review_state") == "user_confirmed" \
            else "declared_unverified"
        grant = grants_by_column.get(int(d.get("column_index") or -1))
        synthetic = False
        authorization = None
        if grant is not None:
            authorization = "approved_for_calculation"
            # R11：只认结构化 source_classification，备注文字不翻转来源。
            synthetic = grant_is_synthetic(grant)
            verification = "not_independently_verified"
        synthetic = synthetic or nature in ("synthetic", "simulated")
        label = source_axis_label(declared_nature=nature, verification_state=verification,
                                  authorization=authorization, synthetic=synthetic)
        decl_by_metric[metric] = {
            "column_index": d.get("column_index"), "column_letter": d.get("column_letter"),
            "declared_nature": nature, "verification_state": verification,
            "authorization": authorization, "synthetic": synthetic,
            "unit": unit, "label": label,
            "independence": measurement_independence(label),
            "formula_rows": list((d.get("source_observations") or {}).get("formula_rows") or []),
            "ambiguous_source": False,
        }

    # --- 更正记录（生效中）：只按选中 trace_id / 本次结果 provenance 回填 ---
    corrections_by_trace: dict[str, dict[str, Any]] = {}
    corrections_by_cell: dict[tuple[str, str, int], dict[str, Any]] = {}
    for c in prep_raw.get("corrections", []) or []:
        if c.get("active") and c.get("trace_id"):
            corrections_by_trace[str(c.get("trace_id"))] = c
        if c.get("active") and c.get("excel_row") is not None:
            corrections_by_cell[(str(c.get("sample_id")), str(c.get("ion")),
                                 int(c.get("excel_row")))] = c
    selected_trace: dict[tuple[str, str], str] = {}
    for item in prep_raw.get("selected_source_index") or []:
        if item.get("state") == "selected" and item.get("selected_trace_id"):
            selected_trace[(str(item.get("sample_id")), str(item.get("ion")))] = str(
                item.get("selected_trace_id"))
    artifact_prov = (selected.get("artifact") or {}).get("provenance") or []
    for item in artifact_prov:
        if item.get("sample_id") and item.get("ion") and item.get("trace_id"):
            selected_trace[(str(item.get("sample_id")), str(item.get("ion")))] = str(
                item.get("trace_id"))
    selected_rows: dict[str, set[int]] = {}
    trace_rows: dict[str, int] = {}
    traces_art = (prep_raw.get("artifacts") or {}).get("traces") or {}
    if traces_art.get("status") == "completed" and traces_art.get("value"):
        try:
            from application.preparation_codecs import load_traces as _load_traces
            for rec in _load_traces(traces_art["value"]).records:
                trace_rows[str(rec.trace_id)] = int(rec.excel_row)
        except Exception:
            trace_rows = {}
    for (sid_sel, _ion_sel), tid in selected_trace.items():
        row_no = trace_rows.get(tid)
        if row_no is None and "!" in tid:
            tail = tid.rsplit("!", 1)[-1]
            digits = "".join(ch for ch in tail if ch.isdigit())
            row_no = int(digits) if digits else None
        if row_no is not None:
            selected_rows.setdefault(sid_sel, set()).add(row_no)

    def correction_for(sid: str, metric: str) -> dict[str, Any] | None:
        tid = selected_trace.get((sid, metric))
        if tid and tid in corrections_by_trace:
            return corrections_by_trace[tid]
        rows = selected_rows.get(sid) or set()
        if len(rows) == 1:
            return corrections_by_cell.get((sid, metric, next(iter(rows))))
        return None

    # --- 非离子候选值：只取纳入行/纳入样品、有效选源列 ---
    candidates: dict[tuple[str, str], list[float]] = {}
    cleaning_art = prep_raw.get("artifacts", {}).get("cleaning")
    if cleaning_art and cleaning_art.get("status") == "completed":
        try:
            cleaning = load_cleaning(cleaning_art["value"])
            for rec in cleaning.records:
                val = _safe_float(getattr(rec, "analysis_value", None))
                metric_name = str(getattr(rec, "ion", "") or "")
                sid_rec = str(getattr(rec, "sample_id", ""))
                if val is not None and metric_name in ("TDS", "pH", "EC", "TEMP") \
                        and sid_rec in included_samples:
                    candidates.setdefault((sid_rec, metric_name), []).append(val)
        except Exception:
            pass
    # 前端兜底（只读）：清洗产物不含非离子记录时回读导入快照的已声明列，
    # 但只读纳入行——排除行（含模拟记录行）的值不得串入剖面。
    try:
        settings = mapping.get("settings", {}) or {}
        snap = batch.get("import_parse", {}).get("snapshot") or {}
        cells = snap.get("cells") or []
        sample_col = int(settings.get("sample_column") or 1)
        nonion_cols = {m: int(info["column_index"]) for m, info in decl_by_metric.items()
                       if m in ("TDS", "pH", "EC", "TEMP") and info.get("column_index")}
        rows_to_read = sorted(included_rows) if included_rows else list(
            range(int(settings.get("data_start_row") or 0),
                  int(settings.get("data_end_row") or 0) + 1))
        for row_no in rows_to_read:
            if not (1 <= row_no <= len(cells)):
                continue
            row_cells = cells[row_no - 1]
            if not (1 <= sample_col <= len(row_cells)):
                continue
            sid_cell = row_cells[sample_col - 1]
            sid = str(sid_cell.get("raw_text") or sid_cell.get("value") or "").strip()
            if sid not in included_samples:
                continue
            chosen_rows = selected_rows.get(sid) or set()
            if len(chosen_rows) == 1 and row_no not in chosen_rows:
                continue
            if len(chosen_rows) > 1:
                continue
            for metric, col_idx in nonion_cols.items():
                if (sid, metric) in candidates or not (1 <= col_idx <= len(row_cells)):
                    continue
                cell = row_cells[col_idx - 1]
                val = _safe_float(cell.get("value"))
                if val is None:
                    val = _safe_float(cell.get("cached_value"))
                if val is None:
                    val = _safe_float(cell.get("raw_text"))
                if val is not None:
                    candidates.setdefault((sid, metric), []).append(val)
    except Exception:
        pass

    def adopted_nonion(sid: str, metric: str) -> tuple[float | None, dict[str, Any]]:
        """采用值 + 溯源：更正优先；多候选不一致时不擅自选源。"""
        info = decl_by_metric.get(metric) or {}
        prov: dict[str, Any] = {
            "declared_nature": info.get("declared_nature"),
            "verification_state": info.get("verification_state"),
            "authorization": info.get("authorization"),
            "synthetic": bool(info.get("synthetic")),
            "independence": info.get("independence") or "unknown",
            "declared_unit": info.get("unit"),
            "label": info.get("label") or "未核实",
            "original_value": None, "adopted_value": None, "correction": None,
            "ambiguous_source": bool(info.get("ambiguous_source")),
        }
        vals = candidates.get((sid, metric), [])
        distinct = sorted(set(vals))
        original = distinct[0] if len(distinct) == 1 else None
        if len(distinct) > 1:
            prov["ambiguous_source"] = True
            prov["label"] = "选源不唯一·未采用"
            prov["independence"] = "unknown"
        prov["original_value"] = original
        corr = correction_for(sid, metric)
        if corr is not None:
            prov["correction"] = {
                "correction_id": corr.get("correction_id"),
                "original_raw_text": corr.get("original_raw_text"),
                "original_value": _safe_float(corr.get("original_parsed_value") if corr.get("original_parsed_value") is not None else corr.get("original_value")),
                "corrected_value": _safe_float(corr.get("corrected_value")),
                "reason": corr.get("reason"), "actor": corr.get("actor"),
            }
            if prov["original_value"] is None:
                prov["original_value"] = prov["correction"]["original_value"]
            prov["adopted_value"] = prov["correction"]["corrected_value"]
        else:
            prov["adopted_value"] = original
        return prov["adopted_value"], prov

    profiles = []
    for sample_id, row in frame.iterrows():
        sid = str(sample_id)
        meq_map: dict[str, float] = {}
        mg_map: dict[str, float] = {}
        raw_ions: list[dict[str, Any]] = []
        try:
            expl = svc.get_cbe_explanation(batch_id, object_id, sample_id, revision_id=view.revision_id)
            for item in expl.get("ions", []):
                ion = str(item.get("ion") or "")
                meq_val = _safe_float(item.get("meq_per_l"))
                raw_val = _safe_float(item.get("raw_value"))
                # raw_unit 为空时回填该列已声明单位；三者皆空保留空单位，
                # 禁止静默回退 mg/L（修复批 A 的缺单位拦截契约）。
                unit = str(item.get("raw_unit") or item.get("unit")
                           or unit_by_letter.get(str(item.get("excel_column_letter") or "")) or "")
                if raw_val is not None and ion:
                    info = decl_by_metric.get(ion) or {}
                    corr = correction_for(sid, ion)
                    raw_ions.append({
                        "ion": ion, "raw_value": raw_val, "unit": unit,
                        "has_selected_trace": bool(selected_trace.get((sid, ion))),
                        "raw_unit": unit, "meq_per_l": meq_val,
                        "reporting_basis": item.get("reporting_basis"),
                        "basis_verification_state": item.get("basis_verification_state"),
                        "normalized_mg_per_l": _safe_float(item.get("normalized_mg_per_l")),
                        "derived": bool(item.get("derived")),
                        # 批 06 五轴 + 采用值回溯：raw_value 为采用值，
                        # original_* 为原文，二者不得混同。
                        "declared_nature": item.get("declared_source_nature") or info.get("declared_nature"),
                        "verification_state": item.get("source_verification_state") or info.get("verification_state"),
                        "authorization": item.get("authorization") or info.get("authorization"),
                        "independence": item.get("independence") or info.get("independence") or "unknown",
                        "source_label": item.get("source_label") or info.get("label") or "未核实",
                        "adopted_value": _safe_float(item.get("adopted_value")) if item.get("adopted_value") is not None else raw_val,
                        "original_value": _safe_float(item.get("original_value")) if item.get("original_value") is not None
                            else (_safe_float(corr.get("original_parsed_value") if corr.get("original_parsed_value") is not None else corr.get("original_value")) if corr else raw_val),
                        "original_raw_text": item.get("original_raw_text")
                            or (corr.get("original_raw_text") if corr else None),
                        "correction": item.get("correction") or ({
                            "correction_id": corr.get("correction_id"),
                            "original_raw_text": corr.get("original_raw_text"),
                            "original_value": _safe_float(corr.get("original_parsed_value") if corr.get("original_parsed_value") is not None else corr.get("original_value")),
                            "corrected_value": _safe_float(corr.get("corrected_value")),
                            "reason": corr.get("reason"), "actor": corr.get("actor"),
                        } if corr else None),
                    })
                if meq_val is not None:
                    meq_map[ion] = meq_val
                    normalized_mg = _safe_float(item.get("normalized_mg_per_l"))
                    if normalized_mg is not None:
                        mg_map[ion] = normalized_mg
                    elif (item.get("reporting_basis") in (None, "ion")
                          and unit == "mg/L" and raw_val is not None):
                        mg_map[ion] = raw_val
                    elif ion in MOLAR_WEIGHT:
                        mw, z = MOLAR_WEIGHT[ion]
                        mg_map[ion] = meq_val * mw / z
        except Exception:
            pass

        nonion_prov: dict[str, dict[str, Any]] = {}
        for metric in ("TDS", "pH", "EC", "TEMP"):
            val, prov = adopted_nonion(sid, metric)
            nonion_prov[metric] = prov
            if val is not None and metric != "EC":
                mg_map[metric] = val
        # B01：EC 规范化为 µS/cm 后才进剖面/图/报告；原值原单位保留溯源。
        ec_prov = nonion_prov["EC"]
        ec_original = ec_prov["adopted_value"]
        ec_us, ec_factor = ec_to_us_cm(ec_original, ec_prov.get("declared_unit"))
        ec_prov.update({"original_adopted_value": ec_original,
                        "normalized_us_cm": ec_us, "conversion_factor": ec_factor,
                        "display_unit": "µS/cm" if ec_us is not None else ec_prov.get("declared_unit")})
        if ec_original is not None and ec_us is None:
            ec_prov["label"] = "单位未声明·未换算"
            ec_prov["independence"] = "unknown"
        if ec_us is not None:
            mg_map["EC"] = ec_us

        tds = mg_map.get("TDS")
        tds_estimated = False
        if tds is None and mg_map:
            ion_sum = sum(mg_map.get(k, 0.0) for k in ("Ca", "Mg", "Na", "K", "Cl", "SO4", "NO3", "F"))
            ion_sum += 0.5 * mg_map.get("HCO3", 0.0) + mg_map.get("CO3", 0.0)
            if ion_sum > 0:
                tds = ion_sum
                tds_estimated = True
        # B02：标签来自声明五轴，不再是「有值即实测」。
        tds_source = "估算" if tds_estimated else (nonion_prov["TDS"]["label"] if tds is not None else None)
        ec_value = mg_map.get("EC")
        ec_source = ec_prov["label"] if ec_original is not None else None

        wb_info = (water_bodies or {}).get(sid) or {}
        sample_water_body = wb_info.get("water_body") or water_body
        sample_wb_source = wb_info.get("source") or "全批统一设置"

        shukarev = classify_shukarev(meq_map)
        std_ref = evaluate_water_standard(mg_map, sample_water_body)

        # 批 15 Gibbs 变体（meq/L）：(Na+K)/(Na+K+Ca) 与 Cl/(Cl+HCO3+CO3)，
        # 轴名与公式一致。必需项缺测时比值为 None（不按 0 伪造端点）；
        # CO3 为可选组分，缺失时阴离子组以 HCO3 计并在图注中明示。
        na_k_meq = meq_map.get("Na", 0.0) + meq_map.get("K", 0.0)
        ca_meq = meq_map.get("Ca", 0.0)
        cl_meq = meq_map.get("Cl", 0.0)
        hco3_meq = meq_map.get("HCO3", 0.0) + meq_map.get("CO3", 0.0)
        _gibbs_cat_ok = all(k in meq_map and meq_map[k] >= 0 for k in ("Na", "K", "Ca"))
        _gibbs_ani_ok = all(k in meq_map and meq_map[k] >= 0 for k in ("Cl", "HCO3"))

        # 样品级状态标签：每份独立输出都须可见，不丢标签。
        labels: list[str] = []
        if any(info.get("synthetic") for info in decl_by_metric.values()):
            labels.append("模拟记录")
        ph_code = adopted_ph_source(nonion_prov["pH"]) if mg_map.get("pH") is not None else None
        if ph_code and ph_code != "reviewed_measured":
            labels.append(f"pH:{ph_label(ph_code)}")
        if tds_source and tds_source != "实测":
            labels.append(f"TDS:{tds_source}")
        if ec_source and ec_source != "实测":
            labels.append(f"EC:{ec_source}")
        for r in raw_ions:
            if r.get("correction"):
                labels.append(
                    f"{r['ion']}更正:{r['correction'].get('original_raw_text')}→"
                    f"{r['correction'].get('corrected_value')}")
            if r.get("source_label") not in (None, "实测"):
                labels.append(f"{r['ion']}:{r['source_label']}")
        labels = list(dict.fromkeys(labels))

        profiles.append({
            "sample_id": sid,
            "cbe_pct": _safe_float(row.get("cbe_pct")),
            "sum_cation": _safe_float(row.get("sum_cation")),
            "sum_anion": _safe_float(row.get("sum_anion")),
            "status": str(row.get("status") or ""),
            "cbe_thresholds": dict(cbe_thresholds),
            "meq": meq_map,
            "mg": mg_map,
            "raw_ions": raw_ions,
            "reporting_bases": {r["ion"]: r.get("reporting_basis") for r in raw_ions},
            "tds": tds,
            "tds_estimated": tds_estimated,
            "tds_source": tds_source,
            "tds_provenance": {**nonion_prov["TDS"], "label": tds_source,
                               "adopted_value": tds},
            "pH": mg_map.get("pH"),
            "pH_source": ph_code,
            "EC": ec_value,
            "ec_source": ec_source,
            "ec_provenance": {**ec_prov, "label": ec_source},
            "ec_original_value": ec_original,
            "ec_original_unit": ec_prov.get("declared_unit"),
            "provenance_labels": labels,
            "water_body": sample_water_body,
            "water_body_source": sample_wb_source,
            "water_type": shukarev["water_type"],
            "cation_pct": shukarev["cation_pct"],
            "anion_pct": shukarev["anion_pct"],
            "gb14848": std_ref,
            "gibbs_cat_ratio": (na_k_meq / (na_k_meq + ca_meq))
                if _gibbs_cat_ok and (na_k_meq + ca_meq) > 0 else None,
            "gibbs_ani_ratio": (cl_meq / (cl_meq + hco3_meq))
                if _gibbs_ani_ok and (cl_meq + hco3_meq) > 0 else None,
        })
    return profiles


def _status_color(status: str) -> str:
    return {"合格": "#10b981", "警告": "#f59e0b", "不合格": "#ef4444"}.get(status, "#64748b")


def _tip_attr(tip_html: str) -> str:
    """把悬停卡 HTML 安全放进 data-tip 属性（修复批 A）。

    动态字段（sample_id 等）须在拼装时先 html.escape；此处只做属性层
    转义。JS getAttribute 还原后 innerHTML 渲染的是预期标签，字段里的
    标签保持转义形态、只显示为文本，不会被当成 HTML 解析。
    """
    return html.escape(tip_html, quote=True)


def _wrap_interactive_chart(svg_body: str, chart_id: str) -> str:
    """为 SVG 包装现代毛玻璃悬浮卡片交互，支持在 Streamlit 与导出 HTML 中零依赖运行。"""
    return f"""
<div id="{chart_id}" class="hc-chart-wrap" style="position:relative;width:100%;font-family:'PingFang SC','Microsoft YaHei',system-ui,sans-serif;">
  {svg_body}
  <div class="hc-tip" style="display:none;position:fixed;z-index:9999;pointer-events:none;background:rgba(15,23,42,0.92);
       backdrop-filter:blur(8px);color:#f8fafc;padding:9px 12px;border-radius:10px;font-size:12px;line-height:1.5;
       box-shadow:0 10px 25px rgba(15,23,42,0.25);border:1px solid rgba(148,163,184,0.25);max-width:260px;"></div>
</div>
<script>
(function(){{
  var wrap = document.getElementById("{chart_id}");
  if(!wrap) return;
  var tip = wrap.querySelector(".hc-tip");
  wrap.querySelectorAll("[data-tip]").forEach(function(el){{
    el.style.cursor = "pointer";
    el.addEventListener("mouseenter", function(e){{
      tip.innerHTML = el.getAttribute("data-tip");
      tip.style.display = "block";
      el.setAttribute("data-orig-r", el.getAttribute("r") || "");
      if(el.tagName.toLowerCase() === "circle") el.setAttribute("r", "7.5");
    }});
    el.addEventListener("mousemove", function(e){{
      tip.style.left = Math.min(window.innerWidth - 270, e.clientX + 14) + "px";
      tip.style.top = Math.max(10, e.clientY - 18) + "px";
    }});
    el.addEventListener("mouseleave", function(){{
      tip.style.display = "none";
      var orig = el.getAttribute("data-orig-r");
      if(orig) el.setAttribute("r", orig);
    }});
  }});
}})();
</script>
"""


def _provenance_badge(profiles: list[dict[str, Any]]) -> str:
    """批 15：含未核实/模拟/外部/估算来源时图面可见角标（不弱化治理警告）。"""
    for p in profiles:
        blob = "；".join(str(x) for x in (p.get("provenance_labels") or []))
        blob += str(p.get("tds_source") or "") + str(p.get("ec_source") or "")
        if any(k in blob for k in ("未核实", "模拟", "外部", "估算", "声明为实测")):
            return "⚠ 含未核实/模拟/估算来源样品，见悬停来源标签"
    return ""


def _display_profiles(profiles, anonymous: bool):
    """R10 标名/匿名分治：匿名分享件以「样品N」替代原编号，
    可见标名、悬停 data-tip、未绘制名单一并匿名；本地件保留原编号。"""
    if not anonymous:
        return profiles
    out = []
    for i, p in enumerate(profiles, start=1):
        q = dict(p)
        q["sample_id"] = f"样品{i}"
        out.append(q)
    return out


def render_piper_svg(profiles: list[dict[str, Any]], show_labels: bool = True,
                     anonymous: bool = False) -> str:
    """生成交互式 Piper 三线图。show_labels：仅菱形区可见样品名（方案 B，默认开）。

    批 15 菱形投影（经典朝向）：u=Na+K meq 分数、v=(SO4+Cl) meq 分数，
    x=cx+(u+v-1)·dx_half，y=cy_bot-(1-u+v)·dy_half。四端元依次落
    左 Ca-HCO3 / 下 Na-HCO3 / 右 Na-Cl / 上 Ca-Cl，与分区①-④及图例一致。
    主要离子缺测/无效的样品不绘制并在图注点名，不按 0 伪造位置。

    R06 同尺度直投：菱形轴向量 (±s/2, ∓h) 长 s、角度 ±60°，与三角
    边同尺度，不再纵向压缩 0.5。菱形底点为两三角内顶点 60° 投影线
    的真实交点 cy_bot = y_cat0 - (gap/2)·√3（批 B 修正写死 461
    致底点上移 143.6、投影线角度失真）；画布相应增高。
    """
    profiles = _display_profiles(profiles, anonymous)
    s = 210.0
    h = s * math.sqrt(3) / 2.0
    gap = 72.0
    x_cat0, y_cat0 = 78.0, 667.0
    x_ani0, y_ani0 = x_cat0 + s + gap, 667.0
    cx = (x_cat0 + s + x_ani0) / 2.0
    cy_bot = y_cat0 - (gap / 2.0) * math.sqrt(3.0)  # ≈604.6 真交点
    dx_half = s / 2.0
    dy_half = h

    def cat_pt(ca_p: float, mg_p: float, nak_p: float) -> tuple[float, float]:
        tot = ca_p + mg_p + nak_p
        if tot <= 0:
            return x_cat0 + s / 2, y_cat0 - h / 3
        mg, nak = mg_p / tot, nak_p / tot
        return x_cat0 + nak * s + mg * (s / 2.0), y_cat0 - mg * h

    def ani_pt(hco3_p: float, so4_p: float, cl_p: float) -> tuple[float, float]:
        tot = hco3_p + so4_p + cl_p
        if tot <= 0:
            return x_ani0 + s / 2, y_ani0 - h / 3
        so4, cl = so4_p / tot, cl_p / tot
        return x_ani0 + cl * s + so4 * (s / 2.0), y_ani0 - so4 * h

    def d_pt(u: float, v: float) -> tuple[float, float]:
        # u=Na+K 分数（向右下），v=SO4+Cl 分数（向右上）
        return cx + (u + v - 1.0) * dx_half, cy_bot - (1.0 - u + v) * dy_half

    def dia_pt(ca_p: float, mg_p: float, nak_p: float, hco3_p: float, so4_p: float, cl_p: float) -> tuple[float, float]:
        tot_c, tot_a = ca_p + mg_p + nak_p, hco3_p + so4_p + cl_p
        u = (nak_p / tot_c) if tot_c > 0 else 0.5
        v = ((so4_p + cl_p) / tot_a) if tot_a > 0 else 0.5
        return d_pt(u, v)

    zones = [
        # 菱形中线（u=0.5 与 v=0.5）划分四个经典分区
        f'<line x1="{d_pt(0.5, 0)[0]:.1f}" y1="{d_pt(0.5, 0)[1]:.1f}" x2="{d_pt(0.5, 1)[0]:.1f}" y2="{d_pt(0.5, 1)[1]:.1f}" stroke="#7fb3c8" stroke-width="0.9"/>',
        f'<line x1="{d_pt(0, 0.5)[0]:.1f}" y1="{d_pt(0, 0.5)[1]:.1f}" x2="{d_pt(1, 0.5)[0]:.1f}" y2="{d_pt(1, 0.5)[1]:.1f}" stroke="#7fb3c8" stroke-width="0.9"/>',
    ]
    # 分区编号（位置与下方图例对应）
    for num, (u, v) in (("①", (0.25, 0.25)), ("②", (0.25, 0.75)), ("③", (0.75, 0.75)), ("④", (0.75, 0.25))):
        px, py = d_pt(u, v)
        zones.append(f'<text x="{px:.1f}" y="{py + 3:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#64748b">{num}</text>')

    # 三角边 0–100% 刻度标签（每 20%）：沿底边与斜边标注百分比方向
    ticks = []
    for frac in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        lab = f"{frac * 100:.0f}"
        # 阳离子三角：底边 Ca(左)→Na+K(右) 为 Na+K%；左斜边为 Mg%
        px, py = cat_pt(1 - frac, 0, frac)
        ticks.append(f'<text x="{px:.1f}" y="{py + 13:.1f}" text-anchor="middle" font-size="8" fill="#64748b">{lab}</text>')
        px, py = cat_pt(1 - frac, frac, 0)
        ticks.append(f'<text x="{px - 5:.1f}" y="{py + 3:.1f}" text-anchor="end" font-size="8" fill="#64748b">{lab}</text>')
        # 阴离子三角：底边 HCO3(左)→Cl(右) 为 Cl%；左斜边为 SO4%
        px, py = ani_pt(1 - frac, 0, frac)
        ticks.append(f'<text x="{px:.1f}" y="{py + 13:.1f}" text-anchor="middle" font-size="8" fill="#64748b">{lab}</text>')
        px, py = ani_pt(1 - frac, frac, 0)
        ticks.append(f'<text x="{px - 5:.1f}" y="{py + 3:.1f}" text-anchor="end" font-size="8" fill="#64748b">{lab}</text>')

    grid = []
    for frac in (0.2, 0.4, 0.6, 0.8):
        for fn in (cat_pt, ani_pt):
            for p1, p2 in (
                (fn(1 - frac, frac, 0), fn(0, frac, 1 - frac)),
                (fn(frac, 1 - frac, 0), fn(frac, 0, 1 - frac)),
                (fn(1 - frac, 0, frac), fn(0, 1 - frac, frac)),
            ):
                grid.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="#bcd9e4" stroke-width="0.7" stroke-dasharray="2,3"/>')
        for p1, p2 in ((d_pt(frac, 0), d_pt(frac, 1)), (d_pt(0, frac), d_pt(1, frac))):
            grid.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="#bcd9e4" stroke-width="0.7" stroke-dasharray="2,3"/>')

    pts = []
    dia_labels: list[tuple[float, float, str]] = []
    skipped: list[str] = []
    for p in profiles:
        cp, ap = p.get("cation_pct") or {}, p.get("anion_pct") or {}
        _req = [cp.get(k) for k in ("Ca", "Mg", "Na+K")] + \
               [ap.get(k) for k in ("HCO3+CO3", "SO4", "Cl")]
        if any(_safe_float(v) is None or _safe_float(v) < 0 for v in _req) or \
                sum(_safe_float(v) for v in _req[:3]) <= 0 or \
                sum(_safe_float(v) for v in _req[3:]) <= 0:
            skipped.append(str(p.get("sample_id", "?")))
            continue
        color = _status_color(p["status"])
        cbe_txt = f"{p['cbe_pct']:+.2f}%" if p.get("cbe_pct") is not None else "N/A"
        _sid = html.escape(str(p['sample_id']))
        _status = html.escape(str(p['status']))
        _wtype = html.escape(str(p['water_type']))
        _labels = "；".join(p.get("provenance_labels") or [])
        _label_html = f"<br/>来源：{html.escape(_labels)}" if _labels else ""
        _tds_lab = f"（{html.escape(str(p['tds_source']))}）" if p.get("tds_source") else ""
        tip_html = _tip_attr(
            f"<b>{_sid}</b> ({_status})<br/>"
            f"水化学型：{_wtype}<br/>"
            f"CBE：{cbe_txt} &nbsp;|&nbsp; TDS：{p['tds']:.1f} mg/L{_tds_lab}{_label_html}" if p.get("tds") is not None else
            f"<b>{_sid}</b> ({_status})<br/>水化学型：{_wtype}<br/>CBE：{cbe_txt}{_label_html}"
        )
        cx1, cy1 = cat_pt(cp["Ca"], cp["Mg"], cp["Na+K"])
        ax1, ay1 = ani_pt(ap["HCO3+CO3"], ap["SO4"], ap["Cl"])
        dx1, dy1 = dia_pt(cp["Ca"], cp["Mg"], cp["Na+K"], ap["HCO3+CO3"], ap["SO4"], ap["Cl"])
        # Piper 投影线：两三角点沿等值线方向投影至菱形交点（学术规范画法）
        pts.append(f'<line x1="{cx1:.1f}" y1="{cy1:.1f}" x2="{dx1:.1f}" y2="{dy1:.1f}" stroke="#7fb3c8" stroke-width="0.6" stroke-dasharray="1,3" opacity="0.55"/>')
        pts.append(f'<line x1="{ax1:.1f}" y1="{ay1:.1f}" x2="{dx1:.1f}" y2="{dy1:.1f}" stroke="#7fb3c8" stroke-width="0.6" stroke-dasharray="1,3" opacity="0.55"/>')
        for px, py, r in ((cx1, cy1, 5.0), (ax1, ay1, 5.0), (dx1, dy1, 5.8)):
            pts.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{r}" fill="{color}" fill-opacity="0.9" '
                f'stroke="#ffffff" stroke-width="1.5" data-tip="{tip_html}"/>'
            )
        dia_labels.append((dx1, dy1, str(p.get("sample_id", ""))))

    # 方案 B：仅菱形区可见样品名，确定性避让（候选偏移选与已放标签/点位
    # 重叠最小者），过长截断；标签不遮点位中心，悬停卡保留全名。
    # R06：菱形四角标（端元名）与分区编号预置为障碍框，顶点附近
    # 样品标签改走无重叠候选偏移，不再与角标轻微重叠。
    label_svg: list[str] = []
    if show_labels:
        def _corner_box(x, y, anchor, text, size=10.0):
            w = sum(size * (0.55 if ord(ch) < 128 else 1.0) for ch in text)
            x0 = x if anchor == "start" else x - w if anchor == "end" \
                else x - w / 2
            return (x0, y - size, x0 + w, y + 3)
        placed: list[tuple[float, float, float, float]] = [
            _corner_box(cx - dx_half - 8, cy_bot - dy_half + 4, "end",
                        "Ca²⁺+Mg²⁺–HCO₃⁻"),
            _corner_box(cx + dx_half + 8, cy_bot - dy_half + 4, "start",
                        "Na⁺–SO₄²⁻+Cl⁻"),
            _corner_box(cx, cy_bot - 2 * dy_half - 7, "middle",
                        "Ca²⁺+Mg²⁺–SO₄²⁻+Cl⁻"),
            _corner_box(cx, cy_bot + 15, "middle", "Na⁺–HCO₃⁻"),
        ]
        for _num, (_u, _v) in (("①", (0.25, 0.25)), ("②", (0.25, 0.75)),
                               ("③", (0.75, 0.75)), ("④", (0.75, 0.25))):
            _px, _py = d_pt(_u, _v)
            placed.append(_corner_box(_px, _py + 3, "middle", _num, 11.0))
        for dx1, dy1, sid in dia_labels:
            text = sid if len(sid) <= 14 else sid[:13] + "…"
            w_est = max(12.0, len(text) * 6.2)
            best = None
            for ox, oy, anchor in ((8, -8, "start"), (8, 13, "start"),
                                   (-8, -8, "end"), (-8, 13, "end"),
                                   (0, -11, "middle"), (0, 17, "middle"),
                                   (14, -16, "start"), (14, 20, "start"),
                                   (-14, -16, "end"), (-14, 20, "end"),
                                   (0, -20, "middle"), (0, 26, "middle"),
                                   (18, 4, "start"), (-18, 4, "end")):
                lx, ly = dx1 + ox, dy1 + oy
                x0 = lx if anchor == "start" else lx - w_est if anchor == "end" else lx - w_est / 2
                box = (x0, ly - 9, x0 + w_est, ly + 3)
                overlap = 0.0
                for b in placed:
                    ix = max(0.0, min(box[2], b[2]) - max(box[0], b[0]))
                    iy = max(0.0, min(box[3], b[3]) - max(box[1], b[1]))
                    overlap += ix * iy
                for px, py, _ in dia_labels:
                    if box[0] - 6 < px < box[2] + 6 and box[1] - 6 < py < box[3] + 6:
                        overlap += 40.0
                if best is None or overlap < best[0]:
                    best = (overlap, lx, ly, anchor, box)
                if overlap == 0:
                    break
            _, lx, ly, anchor, box = best
            placed.append(box)
            label_svg.append(
                f'<text class="hc-piper-sample-label" x="{lx:.1f}" y="{ly:.1f}" '
                f'text-anchor="{anchor}" font-size="9.5" font-weight="600" fill="#1e3a4c" '
                f'style="pointer-events:none;paint-order:stroke;stroke:#ffffff;stroke-width:2.5px">'
                f'{html.escape(text)}</text>')
    _badge = _provenance_badge(profiles)
    _foot = []
    if _badge:
        _foot.append(_badge)
    if skipped:
        _foot.append("未绘制（主要离子缺测/无效，不按0伪造）：" + "、".join(skipped))
    foot_svg = (f'<text class="hc-chart-foot" x="12" y="738" font-size="9" fill="#b45309">'
                f'{html.escape("；".join(_foot))}</text>') if _foot else ""

    cat_poly = f"{x_cat0:.1f},{y_cat0:.1f} {x_cat0 + s/2:.1f},{y_cat0 - h:.1f} {x_cat0 + s:.1f},{y_cat0:.1f}"
    ani_poly = f"{x_ani0:.1f},{y_ani0:.1f} {x_ani0 + s/2:.1f},{y_ani0 - h:.1f} {x_ani0 + s:.1f},{y_ani0:.1f}"
    dia_poly = f"{cx:.1f},{cy_bot:.1f} {cx - dx_half:.1f},{cy_bot - dy_half:.1f} {cx:.1f},{cy_bot - 2*dy_half:.1f} {cx + dx_half:.1f},{cy_bot - dy_half:.1f}"

    svg = f"""
<svg viewBox="0 0 650 750" width="100%" style="max-width:690px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
  <text x="325" y="28" text-anchor="middle" font-size="15" font-weight="700" fill="#10394c">Piper 三线图（Piper, 1944）· 水化学类型与演化</text>
  <text x="325" y="46" text-anchor="middle" font-size="9.5" fill="#64748b">菱形分区：① HCO₃⁻–Ca²⁺·Mg²⁺ 型 ② SO₄²⁻·Cl⁻–Ca²⁺·Mg²⁺ 型 ③ SO₄²⁻·Cl⁻–Na⁺ 型 ④ HCO₃⁻–Na⁺ 型（刻度为 meq%）</text>
  {''.join(zones)}
  {''.join(grid)}
  {''.join(ticks)}
  <polygon points="{cat_poly}" fill="none" stroke="#155e75" stroke-width="1.6"/>
  <polygon points="{ani_poly}" fill="none" stroke="#155e75" stroke-width="1.6"/>
  <polygon points="{dia_poly}" fill="none" stroke="#155e75" stroke-width="1.6"/>
  <text x="{x_cat0 - 8:.1f}" y="{y_cat0 + 16:.1f}" text-anchor="end" font-size="11" font-weight="700" fill="#334155">Ca²⁺</text>
  <text x="{x_cat0 + s/2:.1f}" y="{y_cat0 - h - 8:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">Mg²⁺</text>
  <text x="{x_cat0 + s:.1f}" y="{y_cat0 + 30:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">Na⁺+K⁺</text>
  <text x="{x_cat0 + s/2:.1f}" y="{y_cat0 + 50:.1f}" text-anchor="middle" font-size="11" fill="#64748b">阳离子毫克当量百分比 (%)</text>
  <text x="{x_ani0:.1f}" y="{y_ani0 + 30:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">HCO₃⁻+CO₃²⁻</text>
  <text x="{x_ani0 + s/2:.1f}" y="{y_ani0 - h - 8:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">SO₄²⁻</text>
  <text x="{x_ani0 + s + 6:.1f}" y="{y_ani0 + 16:.1f}" text-anchor="start" font-size="11" font-weight="700" fill="#334155">Cl⁻</text>
  <text x="{x_ani0 + s/2:.1f}" y="{y_ani0 + 50:.1f}" text-anchor="middle" font-size="11" fill="#64748b">阴离子毫克当量百分比 (%)</text>
  <text x="{cx - dx_half - 8:.1f}" y="{cy_bot - dy_half + 4:.1f}" text-anchor="end" font-size="10" fill="#475569">Ca²⁺+Mg²⁺–HCO₃⁻</text>
  <text x="{cx + dx_half + 8:.1f}" y="{cy_bot - dy_half + 4:.1f}" text-anchor="start" font-size="10" fill="#475569">Na⁺–SO₄²⁻+Cl⁻</text>
  <text x="{cx:.1f}" y="{cy_bot - 2*dy_half - 7:.1f}" text-anchor="middle" font-size="10" fill="#475569">Ca²⁺+Mg²⁺–SO₄²⁻+Cl⁻</text>
  <text x="{cx:.1f}" y="{cy_bot + 15:.1f}" text-anchor="middle" font-size="10" fill="#475569">Na⁺–HCO₃⁻</text>
  <circle cx="515" cy="72" r="4.5" fill="#10b981"/><text x="524" y="76" font-size="11" fill="#334155">合格</text>
  <circle cx="560" cy="72" r="4.5" fill="#f59e0b"/><text x="569" y="76" font-size="11" fill="#334155">警告</text>
  <circle cx="605" cy="72" r="4.5" fill="#ef4444"/><text x="614" y="76" font-size="11" fill="#334155">不合格</text>
  {''.join(pts)}
  {''.join(label_svg)}
  {foot_svg}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_piper_chart")


def render_gibbs_svg(profiles: list[dict[str, Any]],
                     anonymous: bool = False) -> str:
    """生成高颜值交互式 Gibbs 图（含控制机制分区色带与悬浮卡片）。"""
    profiles = _display_profiles(profiles, anonymous)
    y_top, y_bot = 68.0, 330.0

    def y_of_tds(tds: float) -> float:
        t = max(10.0, min(100000.0, tds))
        return y_bot - (math.log10(t) - 1.0) / 4.0 * (y_bot - y_top)

    # 批 15：内置 Gibbs 为 meq/L 变体，公式含 K⁺/CO₃²⁻，轴名必须与之一致
    # （与 WQChartPy 扩展的经典 Na⁺/HCO₃⁻ 摩尔比变体不同，见扩展 manifest）。
    panels = [
        (68.0, 240.0, "gibbs_cat_ratio", "(Na⁺+K⁺) / (Na⁺+K⁺+Ca²⁺)"),
        (368.0, 240.0, "gibbs_ani_ratio", "Cl⁻ / (Cl⁻+HCO₃⁻+CO₃²⁻)"),
    ]
    elements = []
    out_of_range: list[str] = []
    not_drawn: list[str] = []
    # Gibbs (1970) 经典回飞镖（Boomerang）包络线：(比值, TDS mg/L) 顶点，
    # 纵轴为半对数坐标 10–100000 mg/L。包络内为天然水体的典型分布域。
    boomerang = [
        (0.98, 12.0), (0.90, 60.0), (0.78, 400.0), (0.72, 3000.0),
        (0.80, 20000.0), (0.92, 100000.0), (0.55, 100000.0),
        (0.38, 20000.0), (0.22, 3000.0), (0.12, 400.0), (0.10, 60.0),
        (0.28, 12.0),
    ]
    for x0, w, field, xlabel in panels:
        env_pts = " ".join(f"{x0 + r * w:.1f},{y_of_tds(t):.1f}" for r, t in boomerang)
        elements.append(f'<polygon points="{env_pts}" fill="#dff0f5" fill-opacity="0.7" stroke="#0e7490" stroke-width="1.2" stroke-dasharray="5,4"/>')
        elements.append(f'<rect x="{x0}" y="{y_top}" width="{w}" height="{y_bot - y_top}" fill="none" stroke="#155e75" stroke-width="1.4"/>')
        # 三大控制区标注：蒸发浓缩在包络右上臂，岩石风化在中下主体，大气降水在低 TDS 右端
        elements.append(f'<text x="{x0 + w*0.80:.1f}" y="{y_of_tds(16000):.1f}" font-size="10.5" font-weight="600" fill="#b91c1c">蒸发浓缩控制</text>')
        elements.append(f'<text x="{x0 + w*0.16:.1f}" y="{y_of_tds(350):.1f}" font-size="10.5" font-weight="600" fill="#0e7490">岩石风化控制</text>')
        elements.append(f'<text x="{x0 + w*0.60:.1f}" y="{y_of_tds(22):.1f}" font-size="10.5" font-weight="600" fill="#2563eb">大气降水控制</text>')

        for exp in (1, 2, 3, 4, 5):
            yy = y_bot - (exp - 1) / 4.0 * (y_bot - y_top)
            elements.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0 + w}" y2="{yy:.1f}" stroke="#bcd9e4" stroke-width="0.7" stroke-dasharray="2,2"/>')
            elements.append(f'<text x="{x0 - 7}" y="{yy + 4:.1f}" text-anchor="end" font-size="10" fill="#475569">10^{exp}</text>')
        for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
            xx = x0 + tick * w
            elements.append(f'<text x="{xx:.1f}" y="{y_bot + 16:.1f}" text-anchor="middle" font-size="10" fill="#475569">{tick:.2g}</text>')
        elements.append(f'<text x="{x0 + w/2:.1f}" y="{y_bot + 35:.1f}" text-anchor="middle" font-size="11.5" font-weight="700" fill="#334155">{xlabel}</text>')

        for p in profiles:
            r, tds = _safe_float(p.get(field)), _safe_float(p.get("tds"))
            sid = str(p.get("sample_id", "?"))
            if r is None or tds is None or tds <= 0:
                if sid not in not_drawn:
                    not_drawn.append(sid)
                continue
            # 超界不静默夹边：边界处以空心三角 +「超界」标注，真实值见悬停/图注
            oor = not (0.0 <= r <= 1.0) or not (10.0 <= tds <= 100000.0)
            px, py = x0 + max(0.0, min(1.0, r)) * w, y_of_tds(tds)
            color = _status_color(p.get("status", ""))
            tds_note = f"（{html.escape(str(p['tds_source']))}）" if p.get("tds_source") else (" (估算)" if p.get("tds_estimated") else "")
            _glabels = "；".join(p.get("provenance_labels") or [])
            if _glabels:
                tds_note += f"<br/>来源：{html.escape(_glabels)}"
            oor_note = "<br/>⚠ 超界（图面为边界标注，非真实位置）" if oor else ""
            tip_html = _tip_attr(f"<b>{html.escape(sid)}</b> ({html.escape(str(p.get('water_type', '')))})<br/>TDS：{tds:.6g} mg/L{tds_note}<br/>比值：{r:.4f}{oor_note}")
            if oor:
                if sid not in out_of_range:
                    out_of_range.append(sid)
                elements.append(
                    f'<polygon class="hc-gibbs-out-of-range" points="{px:.1f},{py-7:.1f} {px-6.5:.1f},{py+5:.1f} {px+6.5:.1f},{py+5:.1f}" '
                    f'fill="none" stroke="{color}" stroke-width="1.8" data-tip="{tip_html}"/>'
                    f'<text x="{px+9:.1f}" y="{py+3:.1f}" font-size="9" font-weight="700" fill="#b91c1c">超界</text>')
            else:
                elements.append(
                    f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5.5" fill="{color}" fill-opacity="0.9" '
                    f'stroke="#ffffff" stroke-width="1.5" data-tip="{tip_html}"/>'
                )

    _gfoot = []
    _gbadge = _provenance_badge(profiles)
    if _gbadge:
        _gfoot.append(_gbadge)
    if out_of_range:
        _gfoot.append("超界样品（△标于边界、非真实位置，真实值见悬停）：" + "、".join(out_of_range))
    if not_drawn:
        _gfoot.append("未绘制（必需项缺测/无效，不按0伪造）：" + "、".join(not_drawn))
    gfoot_svg = (f'<text class="hc-chart-foot" x="12" y="396" font-size="9" fill="#b45309">'
                 f'{html.escape("；".join(_gfoot))}</text>') if _gfoot else ""
    svg = f"""
<svg viewBox="0 0 650 402" width="100%" style="max-width:690px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
  <text x="325" y="28" text-anchor="middle" font-size="15" font-weight="700" fill="#10394c">Gibbs 图（Gibbs, 1970）· 水化学成因机制判别</text>
  <text x="325" y="46" text-anchor="middle" font-size="9.5" fill="#64748b">比值以 meq/L 计（含 K⁺/CO₃²⁻ 变体）；虚线为回飞镖包络线；TDS 半对数（10–100000 mg/L）；分区仅提示、不能单独证明成因机制</text>
  <text x="18" y="198" text-anchor="middle" font-size="11.5" font-weight="700" fill="#334155" transform="rotate(-90 18 198)">TDS (mg/L)</text>
  {''.join(elements)}
  {gfoot_svg}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_gibbs_chart")


def _declutter_label_ys(ys: list[float], min_gap: float = 12.0,
                        top: float = 0.0,
                        bottom: float = float("inf")) -> list[float]:
    """刻度标签 y 避让（R07 小阈值）：保持顺序与原位尽量不动，
    相邻标签强制至少 min_gap 间距（字号 10 时不重叠）；阈值线
    位置不受影响，只挪文字。间距本已足够时原样返回。"""
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    placed = [0.0] * len(ys)
    prev = None
    for i in order:
        y = max(ys[i], top)
        if prev is not None and y < prev + min_gap:
            y = prev + min_gap
        placed[i] = y
        prev = y
    # 底部越界时整体上推再前向复核（标签数少，必然收敛）
    if placed and max(placed) > bottom:
        shift = max(placed) - bottom
        placed = [y - shift for y in placed]
        prev = None
        for i in order:
            if prev is not None and placed[i] < prev + min_gap:
                placed[i] = prev + min_gap
            prev = placed[i]
    return placed


def render_cbe_balance_svg(profiles: list[dict[str, Any]],
                           anonymous: bool = False) -> str:
    """生成高颜值 CBE(%) 偏差与阴阳离子平衡双图。"""
    # R07：合格带/虚线/刻度/标题一律用当前结果阈值，不写死 ±5%。
    _pass_limit, _warn_limit = resolve_cbe_thresholds(profiles)
    profiles = _display_profiles(profiles, anonymous)
    shown = [p for p in profiles if p.get("cbe_pct") is not None][:20]
    if not shown:
        return ""
    w = max(620, 100 + len(shown) * 38)
    h = 560
    y_top, y_bot = 55.0, 235.0
    y_mid = (y_top + y_bot) / 2.0
    max_abs = max([10.0] + [abs(p["cbe_pct"]) * 1.15 for p in shown])
    scale = (y_bot - y_top) / 2.0 / max_abs

    bars = []
    # 合格带（绿）与警告界（橙虚线）按 resolve_cbe_thresholds 阈值
    y_p5 = y_mid - _pass_limit * scale
    y_m5 = y_mid + _pass_limit * scale
    if y_top <= y_p5 and y_m5 <= y_bot:
        bars.append(f'<rect x="58" y="{y_p5:.1f}" width="{w - 82}" height="{y_m5 - y_p5:.1f}" fill="#ecfdf5" fill-opacity="0.75"/>')
    # 阈值线按真实位置画；刻度文字（含 0%）统一避让，小阈值
    # （如 ±0.5/±1.0）时标签间距不足字号会重叠，只挪文字不挪线。
    _axis = []  # (text, true_y, attrs)
    for thresh, color in ((-_warn_limit, "#f59e0b"), (_warn_limit, "#f59e0b"),
                          (-_pass_limit, "#10b981"), (_pass_limit, "#10b981")):
        yt = y_mid - thresh * scale
        if y_top <= yt <= y_bot:
            bars.append(f'<line x1="58" y1="{yt:.1f}" x2="{w - 24}" y2="{yt:.1f}" stroke="{color}" stroke-width="1.2" stroke-dasharray="4,3"/>')
            _axis.append((f"{thresh:+g}%", yt + 3,
                          'font-weight="600" fill="#0e7490"'))
    bars.append(f'<line x1="58" y1="{y_mid:.1f}" x2="{w - 24}" y2="{y_mid:.1f}" stroke="#475569" stroke-width="1.1"/>')
    _axis.append(("0%", y_mid + 3, 'fill="#334155"'))
    _label_ys = _declutter_label_ys([y for _, y, _ in _axis],
                                    min_gap=12.0,
                                    top=y_top, bottom=y_bot + 12)
    for (label, _true_y, attrs), label_y in zip(_axis, _label_ys):
        bars.append(f'<text x="52" y="{label_y:.1f}" text-anchor="end" font-size="10" {attrs}>{label}</text>')

    step = (w - 92) / len(shown)
    bw = min(24.0, step * 0.62)
    for idx, p in enumerate(shown):
        val = p["cbe_pct"]
        cx = 68 + idx * step + step / 2.0
        bh = abs(val) * scale
        by = y_mid - bh if val >= 0 else y_mid
        color = _status_color(p["status"])
        _sc, _sa = p.get('sum_cation'), p.get('sum_anion')
        _sc_txt = f"{_sc:.2f}" if _sc is not None else "—"
        _sa_txt = f"{_sa:.2f}" if _sa is not None else "—"
        _clabels = "；".join(p.get("provenance_labels") or [])
        tip_html = _tip_attr(
            f"<b>{html.escape(str(p['sample_id']))}</b> ({html.escape(str(p['status']))})<br/>"
            f"CBE：{val:+.2f}%<br/>阳离子 ΣC：{_sc_txt} meq/L<br/>阴离子 ΣA：{_sa_txt} meq/L"
            + (f"<br/>来源：{html.escape(_clabels)}" if _clabels else "")
        )
        bars.append(
            f'<rect x="{cx - bw/2:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{max(bh, 3.0):.1f}" '
            f'rx="4" fill="{color}" fill-opacity="0.9" data-tip="{tip_html}"/>'
        )
        # 棒棒糖端点：柱顶圆点强化读数定位
        bars.append(
            f'<circle cx="{cx:.1f}" cy="{(by if val >= 0 else by + bh):.1f}" r="3.6" fill="{color}" '
            f'stroke="#ffffff" stroke-width="1.2" data-tip="{tip_html}"/>'
        )
        bars.append(f'<text class="hc-cbe-sample-label" x="{cx:.1f}" y="{y_bot + 18:.1f}" text-anchor="middle" font-size="10" font-weight="600" fill="#475569">{html.escape(p["sample_id"][:8])}</text>')
        bars.append(f'<text x="{cx:.1f}" y="{(by - 5) if val >= 0 else (by + bh + 12):.1f}" text-anchor="middle" font-size="9" fill="#334155">{val:+.1f}%</text>')

    # ---- 下半图：阳/阴离子毫克当量（ΣC vs ΣA）成对柱状对比 ----
    pair = []
    p_top, p_bot = 300.0, 480.0
    pair.append(f'<text x="{w/2:.1f}" y="282" text-anchor="middle" font-size="13.5" font-weight="700" fill="#10394c">阳离子 ΣC 与阴离子 ΣA 毫克当量对比 (meq/L)</text>')
    pair.append(f'<rect x="58" y="{p_top:.1f}" width="{w - 82}" height="{p_bot - p_top:.1f}" fill="none" stroke="#bcd9e4" stroke-width="0.8"/>')
    max_meq = max([1.0] + [max(p.get("sum_cation") or 0.0, p.get("sum_anion") or 0.0) * 1.12 for p in shown])
    pair.append(f'<text x="52" y="{p_top + 4:.1f}" text-anchor="end" font-size="10" fill="#475569">{max_meq:.0f}</text>')
    pair.append(f'<text x="52" y="{p_bot + 3:.1f}" text-anchor="end" font-size="10" fill="#475569">0</text>')
    pair.append(f'<rect x="{w - 210}" y="262" width="10" height="10" fill="#2563eb"/><text x="{w - 196}" y="271" font-size="10.5" fill="#334155">ΣC 阳离子</text>')
    pair.append(f'<rect x="{w - 120}" y="262" width="10" height="10" fill="#f59e0b"/><text x="{w - 106}" y="271" font-size="10.5" fill="#334155">ΣA 阴离子</text>')
    for idx, p in enumerate(shown):
        cx = 68 + idx * step + step / 2.0
        gw = min(11.0, step * 0.30)
        for val, color, off in ((p.get("sum_cation"), "#2563eb", -gw - 1), (p.get("sum_anion"), "#f59e0b", 1)):
            if val is None:
                continue
            bh2 = max(2.0, val / max_meq * (p_bot - p_top))
            _sc2, _sa2 = p.get('sum_cation'), p.get('sum_anion')
            tip2 = _tip_attr(f"<b>{html.escape(str(p['sample_id']))}</b><br/>ΣC：{_sc2 if _sc2 is not None else '—'} meq/L<br/>ΣA：{_sa2 if _sa2 is not None else '—'} meq/L")
            pair.append(f'<rect x="{cx + off:.1f}" y="{p_bot - bh2:.1f}" width="{gw:.1f}" height="{bh2:.1f}" rx="2.5" fill="{color}" fill-opacity="0.9" data-tip="{tip2}"/>')
        pair.append(f'<text class="hc-cbe-sample-label" x="{cx:.1f}" y="{p_bot + 18:.1f}" text-anchor="middle" font-size="10" font-weight="600" fill="#475569">{html.escape(p["sample_id"][:8])}</text>')

    svg = f"""
<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
  <text x="{w/2:.1f}" y="28" text-anchor="middle" font-size="15" font-weight="700" fill="#10394c">样品电荷平衡误差 (CBE %) 分布 · 绿色区域为 ±{_pass_limit:g}% 合格带（警告界 ±{_warn_limit:g}%）</text>
  {''.join(bars)}
  {''.join(pair)}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_cbe_chart")
