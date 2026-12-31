"""Source codes for the adopted pH column. Never infer a measurement from a number."""
from collections import Counter

PH_LABELS = {
    "synthetic": "模拟",
    "synthetic_corrected": "模拟（人工更正）",
    "corrected": "人工更正",
    "formula_derived": "公式派生",
    "external_formula": "外部处理·公式派生·未独立核实",
    "external": "外部处理·未独立核实",
    "declared_measured": "声明为实测·未核实",
    "reviewed_measured": "实测（已核对）",
    "unverified": "输入值（来源未核实）",
    "assumed_default": "默认假设pH=7（缺少输入值）",
}


def adopted_ph_source(prov):
    nature = prov.get("declared_nature")
    corrected = prov.get("correction") is not None
    if prov.get("synthetic") or nature in ("synthetic", "simulated"):
        return "synthetic_corrected" if corrected else "synthetic"
    if corrected:
        return "corrected"
    if prov.get("ambiguous_source"):
        return "unverified"
    if prov.get("authorization") == "approved_for_calculation" or nature == "external":
        return "external_formula" if nature == "formula_derived" else "external"
    if nature == "formula_derived":
        return "formula_derived"
    if nature == "measured":
        if prov.get("verification_state") == "formal_review" and prov.get("label") == "实测":
            return "reviewed_measured"
        return "declared_measured"
    return "unverified"


def profile_ph_source(profile):
    if (profile.get("mg") or {}).get("pH") is None:
        return "assumed_default"
    code = profile.get("pH_source")
    if not isinstance(code, str) or code not in PH_LABELS or code == "assumed_default":
        return "unverified"
    return code


def ph_label(code):
    # Earlier versions used "measured" for every supplied value.
    return PH_LABELS.get(code, PH_LABELS["unverified"])


def ph_summary(rows):
    counts = Counter(ph_label(r.get("pH_source")) for r in rows)
    return "pH 来源（逐样品）" + "、".join(
        f"{label} {count} 个" for label, count in counts.items()
    ) if counts else "pH 来源未核实"
