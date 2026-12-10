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
}

MAJOR_EIGHT = ("Ca", "Mg", "Na", "K", "HCO3", "SO4", "Cl")


def _safe_float(val: Any) -> float | None:
    try:
        v = float(val)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def classify_shukarev(meq: dict[str, float]) -> dict[str, Any]:
    """根据主要阴阳离子毫克当量百分比（>=25% 规则）计算舒卡列夫水化学类型。"""
    ca = max(0.0, meq.get("Ca", 0.0))
    mg = max(0.0, meq.get("Mg", 0.0))
    nak = max(0.0, meq.get("Na", 0.0) + meq.get("K", 0.0))
    cat_total = ca + mg + nak

    hco3 = max(0.0, meq.get("HCO3", 0.0) + meq.get("CO3", 0.0))
    so4 = max(0.0, meq.get("SO4", 0.0))
    cl = max(0.0, meq.get("Cl", 0.0))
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


def assess_data_quality(profiles: list[dict[str, Any]], qc_findings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """详细评估本批数据的准确性（CBE 误差、系统偏差）与可用性（离子/辅助指标完整率、QC）。"""
    total = len(profiles)
    if total == 0:
        return {
            "grade": "无数据",
            "accuracy_score": 0.0,
            "usability_score": 0.0,
            "cbe_pass_rate": 0.0,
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

    cbe_vals = [p["cbe_pct"] for p in profiles if p.get("cbe_pct") is not None]
    passed = sum(1 for p in profiles if p.get("status") == "合格")
    pass_rate = passed / total * 100.0
    mean_abs = sum(abs(v) for v in cbe_vals) / len(cbe_vals) if cbe_vals else None
    max_p = max((p for p in profiles if p.get("cbe_pct") is not None), key=lambda x: abs(x["cbe_pct"]), default=None)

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

    measured_tds_cnt = sum(1 for p in profiles if p.get("tds") is not None and not p.get("tds_estimated"))
    measured_tds_pct = measured_tds_cnt / total * 100.0
    measured_ec_cnt = sum(1 for p in profiles if p.get("EC") is not None)
    measured_ec_pct = measured_ec_cnt / total * 100.0

    qc_list = list(qc_findings or [])
    if qc_list:
        qc_non_pass = sum(1 for f in qc_list if str(f.get("status") or "").lower() not in ("pass", "ok", "通过"))
        qc_summary = f"共 {len(qc_list)} 项，异常/提示 {qc_non_pass} 项"
    else:
        qc_summary = "尚未运行 QC 检查"

    acc_score = max(0.0, min(100.0, pass_rate * 0.7 + (max(0.0, 10.0 - (mean_abs or 10.0)) * 3.0)))
    use_score = max(0.0, min(100.0, ion_cov * 0.75 + measured_tds_pct * 0.25))

    if pass_rate >= 85.0 and ion_cov >= 85.0:
        grade = "高可用（可直接用于水化学成因与评价）"
    elif pass_rate >= 60.0 and ion_cov >= 70.0:
        grade = "有条件可用（建议复核超标/警告样品）"
    else:
        grade = "需复核后使用（失衡率较高或关键离子缺失）"

    notes = []
    if mean_abs is not None:
        notes.append(f"平均绝对电荷平衡误差 |CBE| = {mean_abs:.2f}%（合格率 {pass_rate:.1f}%）。")
    if max_p is not None and abs(max_p["cbe_pct"]) > 5.0:
        notes.append(f"最大偏差样品为 {max_p['sample_id']}（CBE = {max_p['cbe_pct']:+.2f}%），建议优先复核。")
    if measured_tds_pct < 100.0:
        notes.append(f"实测 TDS 覆盖率 {measured_tds_pct:.0f}%，缺失样品已自动用离子总和近似估算用于 Gibbs 图。")
    if not qc_list:
        notes.append("尚未执行 QC 规则检查，建议展开「质量检查与诊断」运行一次。")
    if measured_ec_pct < 100.0:
        notes.append(f"实测 EC 覆盖率 {measured_ec_pct:.0f}%，缺失样品无法做 TDS/EC 一致性互验。")

    # 分级整改建议（高=影响结论须先处理；中=影响完整性；低=完善性建议）
    remediation: list[dict[str, str]] = []
    failed_profiles = [p for p in profiles if p.get("status") == "不合格"]
    warned_profiles = [p for p in profiles if p.get("status") == "警告"]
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
        remediation.append({"level": "中", "text": "部分样品 TDS 为离子总和估算值，正式评价前应补测 TDS 实测值。"})
    if measured_ec_pct < 100.0:
        remediation.append({"level": "低", "text": "部分样品缺实测 EC，建议补测以便与 TDS 互验。"})
    if not qc_list:
        remediation.append({"level": "低", "text": "尚未运行 QC 检查，建议运行一次并处理异常/提示项。"})
    if not remediation:
        remediation.append({"level": "低", "text": "本批数据完整性与平衡质量良好，无强制整改项；按常规流程归档即可。"})

    return {
        "grade": grade,
        "accuracy_score": round(acc_score, 1),
        "usability_score": round(use_score, 1),
        "cbe_pass_rate": round(pass_rate, 1),
        "mean_abs_cbe": round(mean_abs, 2) if mean_abs is not None else None,
        "max_abs_cbe": round(abs(max_p["cbe_pct"]), 2) if max_p else None,
        "max_abs_sample": max_p["sample_id"] if max_p else None,
        "bias_direction": bias_dir,
        "ion_coverage_pct": round(ion_cov, 1),
        "measured_tds_pct": round(measured_tds_pct, 1),
        "measured_ec_pct": round(measured_ec_pct, 1),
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
    TDS/EC 来源：实测值来自清洗记录 CleaningRecord（analysis_value / ion），
    TDS 缺失实测时才按离子总和估算，并以 tds_source 明确区分，严禁混淆。
    """
    frame = selected["result"].cbe
    object_id = selected["object_id"]
    batch = view.state["batches"][batch_id]

    non_ions: dict[str, dict[str, float]] = {}
    cleaning_art = batch.get("preparation", {}).get("artifacts", {}).get("cleaning")
    if cleaning_art and cleaning_art.get("status") == "completed":
        try:
            cleaning = load_cleaning(cleaning_art["value"])
            for rec in cleaning.records:
                val = _safe_float(getattr(rec, "analysis_value", None))
                metric_name = str(getattr(rec, "ion", "") or "")
                if val is not None and metric_name:
                    non_ions.setdefault(str(rec.sample_id), {})[metric_name] = val
        except Exception:
            pass

    # 前端兜底（只读，不改后端）：部分准备路径的清洗产物不含 TDS/EC/pH/TEMP
    # 记录，此时回读导入快照中已声明的对应列——仍是导入表实测值，来源不变。
    # 同时准备「列字母 → 已声明单位」映射，供 raw_unit 缺失时回填（见下方）。
    unit_by_letter: dict[str, str] = {}
    try:
        from workspace_runtime import preparation as _prep_view

        prep_state = _prep_view(batch)
        decls = prep_state.get("input_declarations", [])
        for d in decls:
            unit = (d.get("effective") or {}).get("unit")
            if unit and d.get("column_letter"):
                unit_by_letter[str(d["column_letter"])] = str(unit)
        settings = (prep_state.get("mapping") or {}).get("settings", {})
        snap = batch.get("import_parse", {}).get("snapshot") or {}
        cells = snap.get("cells") or []
        nonion_cols = {str(d["metric_selection"]): int(d["column_index"])
                       for d in decls if str(d.get("metric_selection")) in ("TDS", "pH", "EC", "TEMP")
                       and d.get("column_index")}
        start = int(settings.get("data_start_row") or 0)
        end = int(settings.get("data_end_row") or 0)
        sample_col = int(settings.get("sample_column") or 1)
        if nonion_cols and cells and start and end:
            for row_no in range(start, end + 1):
                if not (1 <= row_no <= len(cells)):
                    continue
                row_cells = cells[row_no - 1]
                if not (1 <= sample_col <= len(row_cells)):
                    continue
                sid_cell = row_cells[sample_col - 1]
                sid = str(sid_cell.get("raw_text") or sid_cell.get("value") or "").strip()
                if not sid:
                    continue
                for metric, col_idx in nonion_cols.items():
                    if not (1 <= col_idx <= len(row_cells)):
                        continue
                    cell = row_cells[col_idx - 1]
                    val = _safe_float(cell.get("value"))
                    if val is None:
                        val = _safe_float(cell.get("cached_value"))
                    if val is None:
                        val = _safe_float(cell.get("raw_text"))
                    if val is not None:
                        non_ions.setdefault(sid, {}).setdefault(metric, val)
    except Exception:
        pass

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
                # raw_unit 为空时回填该列已声明单位（核对步骤保存），仍无才回退 mg/L
                unit = str(item.get("raw_unit") or item.get("unit")
                           or unit_by_letter.get(str(item.get("excel_column_letter") or "")) or "mg/L")
                if raw_val is not None and ion:
                    # 单位契约：unit 必须取解释记录的 raw_unit（后端已修复），
                    # 同时以 raw_unit 键显式携带，供 AI 双重验证原样透传。
                    raw_ions.append({"ion": ion, "raw_value": raw_val, "unit": unit,
                                     "raw_unit": unit, "meq_per_l": meq_val})
                if meq_val is not None:
                    meq_map[ion] = meq_val
                    if raw_val is not None and "mg/l" in unit.lower():
                        mg_map[ion] = raw_val
                    elif ion in MOLAR_WEIGHT:
                        mw, z = MOLAR_WEIGHT[ion]
                        mg_map[ion] = meq_val * mw / z
        except Exception:
            pass

        extras = non_ions.get(sid, {})
        for k in ("TDS", "pH", "EC", "TEMP"):
            if k in extras:
                mg_map[k] = extras[k]

        tds = mg_map.get("TDS")
        tds_estimated = False
        if tds is None and mg_map:
            ion_sum = sum(mg_map.get(k, 0.0) for k in ("Ca", "Mg", "Na", "K", "Cl", "SO4", "NO3", "F"))
            ion_sum += 0.5 * mg_map.get("HCO3", 0.0) + mg_map.get("CO3", 0.0)
            if ion_sum > 0:
                tds = ion_sum
                tds_estimated = True
        # 来源徽章口径：TDS/EC 在 extras 中即为导入表实测（CleaningRecord）；
        # TDS 仅在无实测时估算；EC 不做估算，无实测即为缺失。
        tds_source = "实测" if (tds is not None and not tds_estimated) else ("估算" if tds is not None else None)
        ec_value = mg_map.get("EC")
        ec_source = "实测" if ec_value is not None else None

        # 本样品的水体类型：优先规则解析结果，否则回退全批单一类型。
        wb_info = (water_bodies or {}).get(sid) or {}
        sample_water_body = wb_info.get("water_body") or water_body
        sample_wb_source = wb_info.get("source") or "全批统一设置"

        shukarev = classify_shukarev(meq_map)
        std_ref = evaluate_water_standard(mg_map, sample_water_body)

        na_k_meq = meq_map.get("Na", 0.0) + meq_map.get("K", 0.0)
        ca_meq = meq_map.get("Ca", 0.0)
        cl_meq = meq_map.get("Cl", 0.0)
        hco3_meq = meq_map.get("HCO3", 0.0) + meq_map.get("CO3", 0.0)

        profiles.append({
            "sample_id": sid,
            "cbe_pct": _safe_float(row.get("cbe_pct")),
            "sum_cation": _safe_float(row.get("sum_cation")),
            "sum_anion": _safe_float(row.get("sum_anion")),
            "status": str(row.get("status") or ""),
            "meq": meq_map,
            "mg": mg_map,
            "raw_ions": raw_ions,
            "tds": tds,
            "tds_estimated": tds_estimated,
            "tds_source": tds_source,
            "pH": mg_map.get("pH"),
            "EC": ec_value,
            "ec_source": ec_source,
            "water_body": sample_water_body,
            "water_body_source": sample_wb_source,
            "water_type": shukarev["water_type"],
            "cation_pct": shukarev["cation_pct"],
            "anion_pct": shukarev["anion_pct"],
            "gb14848": std_ref,
            "gibbs_cat_ratio": (na_k_meq / (na_k_meq + ca_meq)) if (na_k_meq + ca_meq) > 0 else None,
            "gibbs_ani_ratio": (cl_meq / (cl_meq + hco3_meq)) if (cl_meq + hco3_meq) > 0 else None,
        })
    return profiles


def _status_color(status: str) -> str:
    return {"合格": "#10b981", "警告": "#f59e0b", "不合格": "#ef4444"}.get(status, "#64748b")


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


def render_piper_svg(profiles: list[dict[str, Any]]) -> str:
    """生成高颜值交互式 Piper 三线图（含分区底色、网格刻度与悬浮卡片）。"""
    s = 210.0
    h = s * math.sqrt(3) / 2.0
    gap = 72.0
    x_cat0, y_cat0 = 78.0, 485.0
    x_ani0, y_ani0 = x_cat0 + s + gap, 485.0
    cx = (x_cat0 + s + x_ani0) / 2.0
    cy_bot = 485.0 - h - 24.0
    dx_half = s / 2.0
    dy_half = h / 2.0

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

    def dia_pt(ca_p: float, mg_p: float, nak_p: float, hco3_p: float, so4_p: float, cl_p: float) -> tuple[float, float]:
        tot_c, tot_a = ca_p + mg_p + nak_p, hco3_p + so4_p + cl_p
        u = (nak_p / tot_c) if tot_c > 0 else 0.5
        v = ((so4_p + cl_p) / tot_a) if tot_a > 0 else 0.5
        return cx + (u - v) * dx_half, cy_bot - (u + v) * dy_half

    # 中央菱形分区（Piper 1944 / 舒卡列夫分区）：只画边界线与区号，不填色块。
    def d_xy(u: float, v: float) -> str:
        return f"{cx + (u - v) * dx_half:.1f},{cy_bot - (u + v) * dy_half:.1f}"

    def d_pt(u: float, v: float) -> tuple[float, float]:
        return cx + (u - v) * dx_half, cy_bot - (u + v) * dy_half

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
        grid.append(f'<line x1="{cx + frac * dx_half:.1f}" y1="{cy_bot - frac * dy_half:.1f}" x2="{cx + (frac - 1) * dx_half:.1f}" y2="{cy_bot - (frac + 1) * dy_half:.1f}" stroke="#bcd9e4" stroke-width="0.7" stroke-dasharray="2,3"/>')
        grid.append(f'<line x1="{cx - frac * dx_half:.1f}" y1="{cy_bot - frac * dy_half:.1f}" x2="{cx + (1 - frac) * dx_half:.1f}" y2="{cy_bot - (1 + frac) * dy_half:.1f}" stroke="#bcd9e4" stroke-width="0.7" stroke-dasharray="2,3"/>')

    pts = []
    for p in profiles:
        cp, ap = p["cation_pct"], p["anion_pct"]
        if sum(cp.values()) <= 0 or sum(ap.values()) <= 0:
            continue
        color = _status_color(p["status"])
        cbe_txt = f"{p['cbe_pct']:+.2f}%" if p.get("cbe_pct") is not None else "N/A"
        tip_html = html.escape(
            f"<b>{p['sample_id']}</b> ({p['status']})<br/>"
            f"水化学型：{p['water_type']}<br/>"
            f"CBE：{cbe_txt} &nbsp;|&nbsp; TDS：{p['tds']:.1f} mg/L" if p.get("tds") is not None else
            f"<b>{p['sample_id']}</b> ({p['status']})<br/>水化学型：{p['water_type']}<br/>CBE：{cbe_txt}"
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

    cat_poly = f"{x_cat0:.1f},{y_cat0:.1f} {x_cat0 + s/2:.1f},{y_cat0 - h:.1f} {x_cat0 + s:.1f},{y_cat0:.1f}"
    ani_poly = f"{x_ani0:.1f},{y_ani0:.1f} {x_ani0 + s/2:.1f},{y_ani0 - h:.1f} {x_ani0 + s:.1f},{y_ani0:.1f}"
    dia_poly = f"{cx:.1f},{cy_bot:.1f} {cx - dx_half:.1f},{cy_bot - dy_half:.1f} {cx:.1f},{cy_bot - 2*dy_half:.1f} {cx + dx_half:.1f},{cy_bot - dy_half:.1f}"

    svg = f"""
<svg viewBox="0 0 650 530" width="100%" style="max-width:690px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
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
  <text x="{x_cat0 + s + 6:.1f}" y="{y_cat0 + 16:.1f}" text-anchor="start" font-size="11" font-weight="700" fill="#334155">Na⁺+K⁺</text>
  <text x="{x_cat0 + s/2:.1f}" y="{y_cat0 + 32:.1f}" text-anchor="middle" font-size="11" fill="#64748b">阳离子毫克当量百分比 (%)</text>
  <text x="{x_ani0 - 6:.1f}" y="{y_ani0 + 16:.1f}" text-anchor="end" font-size="11" font-weight="700" fill="#334155">HCO₃⁻+CO₃²⁻</text>
  <text x="{x_ani0 + s/2:.1f}" y="{y_ani0 - h - 8:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#334155">SO₄²⁻</text>
  <text x="{x_ani0 + s + 6:.1f}" y="{y_ani0 + 16:.1f}" text-anchor="start" font-size="11" font-weight="700" fill="#334155">Cl⁻</text>
  <text x="{x_ani0 + s/2:.1f}" y="{y_ani0 + 32:.1f}" text-anchor="middle" font-size="11" fill="#64748b">阴离子毫克当量百分比 (%)</text>
  <text x="{cx - dx_half - 10:.1f}" y="{cy_bot - dy_half + 4:.1f}" text-anchor="end" font-size="10" fill="#475569">Ca²⁺+Mg²⁺</text>
  <text x="{cx + dx_half + 10:.1f}" y="{cy_bot - dy_half + 4:.1f}" text-anchor="start" font-size="10" fill="#475569">SO₄²⁻+Cl⁻</text>
  <circle cx="515" cy="52" r="4.5" fill="#10b981"/><text x="524" y="56" font-size="11" fill="#334155">合格</text>
  <circle cx="560" cy="52" r="4.5" fill="#f59e0b"/><text x="569" y="56" font-size="11" fill="#334155">警告</text>
  <circle cx="605" cy="52" r="4.5" fill="#ef4444"/><text x="614" y="56" font-size="11" fill="#334155">不合格</text>
  {''.join(pts)}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_piper_chart")


def render_gibbs_svg(profiles: list[dict[str, Any]]) -> str:
    """生成高颜值交互式 Gibbs 图（含控制机制分区色带与悬浮卡片）。"""
    y_top, y_bot = 68.0, 330.0

    def y_of_tds(tds: float) -> float:
        t = max(10.0, min(100000.0, tds))
        return y_bot - (math.log10(t) - 1.0) / 4.0 * (y_bot - y_top)

    panels = [
        (68.0, 240.0, "gibbs_cat_ratio", "Na⁺ / (Na⁺ + Ca²⁺)"),
        (368.0, 240.0, "gibbs_ani_ratio", "Cl⁻ / (Cl⁻ + HCO₃⁻)"),
    ]
    elements = []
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
            r, tds = p.get(field), p.get("tds")
            if r is None or tds is None or tds <= 0:
                continue
            px, py = x0 + max(0.0, min(1.0, r)) * w, y_of_tds(tds)
            color = _status_color(p["status"])
            tds_note = " (估算)" if p.get("tds_estimated") else ""
            tip_html = html.escape(f"<b>{p['sample_id']}</b> ({p['water_type']})<br/>TDS：{tds:.1f} mg/L{tds_note}<br/>比值：{r:.2f}")
            elements.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5.5" fill="{color}" fill-opacity="0.9" '
                f'stroke="#ffffff" stroke-width="1.5" data-tip="{tip_html}"/>'
            )

    svg = f"""
<svg viewBox="0 0 650 385" width="100%" style="max-width:690px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
  <text x="325" y="28" text-anchor="middle" font-size="15" font-weight="700" fill="#10394c">Gibbs 图（Gibbs, 1970）· 水化学成因机制判别</text>
  <text x="325" y="46" text-anchor="middle" font-size="9.5" fill="#64748b">虚线为经典回飞镖包络线；纵轴 TDS 为半对数坐标（10–100000 mg/L）</text>
  <text x="18" y="198" text-anchor="middle" font-size="11.5" font-weight="700" fill="#334155" transform="rotate(-90 18 198)">TDS (mg/L)</text>
  {''.join(elements)}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_gibbs_chart")


def render_cbe_balance_svg(profiles: list[dict[str, Any]]) -> str:
    """生成高颜值 CBE(%) 偏差与阴阳离子平衡双图。"""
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
    # ±5% 绿色安全带
    y_p5, y_m5 = y_mid - 5.0 * scale, y_mid + 5.0 * scale
    if y_top <= y_p5 and y_m5 <= y_bot:
        bars.append(f'<rect x="58" y="{y_p5:.1f}" width="{w - 82}" height="{y_m5 - y_p5:.1f}" fill="#ecfdf5" fill-opacity="0.75"/>')
    for thresh in (-5.0, 5.0):
        yt = y_mid - thresh * scale
        if y_top <= yt <= y_bot:
            bars.append(f'<line x1="58" y1="{yt:.1f}" x2="{w - 24}" y2="{yt:.1f}" stroke="#10b981" stroke-width="1.2" stroke-dasharray="4,3"/>')
            bars.append(f'<text x="52" y="{yt + 3:.1f}" text-anchor="end" font-size="10" font-weight="600" fill="#0e7490">{thresh:+.0f}%</text>')
    bars.append(f'<line x1="58" y1="{y_mid:.1f}" x2="{w - 24}" y2="{y_mid:.1f}" stroke="#475569" stroke-width="1.1"/>')
    bars.append(f'<text x="52" y="{y_mid + 3:.1f}" text-anchor="end" font-size="10" fill="#334155">0%</text>')

    step = (w - 92) / len(shown)
    bw = min(24.0, step * 0.62)
    for idx, p in enumerate(shown):
        val = p["cbe_pct"]
        cx = 68 + idx * step + step / 2.0
        bh = abs(val) * scale
        by = y_mid - bh if val >= 0 else y_mid
        color = _status_color(p["status"])
        tip_html = html.escape(
            f"<b>{p['sample_id']}</b> ({p['status']})<br/>"
            f"CBE：{val:+.2f}%<br/>阳离子 ΣC：{p['sum_cation']:.2f} meq/L<br/>阴离子 ΣA：{p['sum_anion']:.2f} meq/L"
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
        bars.append(f'<text x="{cx:.1f}" y="{y_bot + 18:.1f}" text-anchor="middle" font-size="10" font-weight="600" fill="#475569">{html.escape(p["sample_id"][:8])}</text>')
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
            tip2 = html.escape(f"<b>{p['sample_id']}</b><br/>ΣC：{p.get('sum_cation')} meq/L<br/>ΣA：{p.get('sum_anion')} meq/L")
            pair.append(f'<rect x="{cx + off:.1f}" y="{p_bot - bh2:.1f}" width="{gw:.1f}" height="{bh2:.1f}" rx="2.5" fill="{color}" fill-opacity="0.9" data-tip="{tip2}"/>')
        pair.append(f'<text x="{cx:.1f}" y="{p_bot + 18:.1f}" text-anchor="middle" font-size="10" font-weight="600" fill="#475569">{html.escape(p["sample_id"][:8])}</text>')

    svg = f"""
<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px;height:auto;background:linear-gradient(180deg,#ffffff 0%,#edf6f8 100%);border-radius:14px;border:1px solid #d3e4ea;box-shadow:0 6px 20px rgba(14,116,144,0.08);">
  <text x="{w/2:.1f}" y="28" text-anchor="middle" font-size="15" font-weight="700" fill="#10394c">样品电荷平衡误差 (CBE %) 分布 · 绿色区域为 ±5% 合格带</text>
  {''.join(bars)}
  {''.join(pair)}
</svg>"""
    return _wrap_interactive_chart(svg, "hc_cbe_chart")
