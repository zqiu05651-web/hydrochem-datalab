"""报告基准（reporting basis）建模与规范化换算（修复批 B2 / 任务 05）。

观测值身份 = (ion, value, unit, reporting_basis)。单位轴（mg/L、mmol/L、
meq/L）只说"每升多少"，报告基准说"这个质量/物质的量是按什么物种计的"：
硝酸盐 14.0067 mg/L 以 N 计与以 NO3- 计相差 62.004/14.0067 ≈ 4.43 倍，
总碱度以 CaCO3 计与 HCO3- 实测也不是同一个量。换算层此前只有单位轴，
以 N 计数值被当离子基准计算，CBE 判级翻转（K1 复现）。

基准取值
--------
* ``ion``：以离子本身计（NO3-、NH4+、HCO3- 等），规范化恒等。
* ``element_N``：以元素 N 计，仅 NO3/NO2/NH4；mg/L 时乘 M(离子)/M(N)。
* ``CaCO3``：总碱度以 CaCO3 计，仅 HCO3；mg/L 时乘
  M(HCO3)/[M(CaCO3)/2] ≈ 1.2193，结果是**派生** HCO3 当量，不是实测。
* ``titration_alkalinity``：滴定碱度以 HCO3 当量表达（mg/L as HCO3 或
  meq/L 碱度），数值恒等但身份为派生；mmol/L 与碱度当量语义冲突，拒绝。

元素摩尔质量唯一来源是 ``core.constants.ELEMENT_MOLAR_MASS`` 显式常数表
（修复批 05：N=14.0067 实验室约定，C/S 为反推历史值显式化），不再由
离子表反推。本模块完成基准换算，再把规范化离子 mg/L 交给既有单位换算。

表头证据与正式声明冲突（R02，修复批 05）：表头带阻断级非离子基准标记
而正式声明与之不一致时，无显式覆盖理由（override_reason）一律阻断
（与未声明同级）；有理由才放行且 basis_conflict 随解析结果留痕，
供 provenance/审计记录。普通表头声明 element_N/CaCO3 不受影响。

两级未解析口径（初始约定 c）
--------------------------------
* 表头带非离子基准标记（以 N 计、NO3-N、总碱度、as CaCO3）但用户未正式
  声明基准 → **完全未定，阻断正式计算**，提示指名列与可选值。
* 表头无标记的基准敏感离子（NO3/NO2/NH4/HCO3）→ 按离子基准的低置信度
  身份记录（``default_ion_unreviewed``）并警告；主核对界面仍逐列要求
  用户选择基准并正式记录，保存后身份升级为 ``formal_review``。
* 非敏感离子基准恒为 ``ion``（``inherent_ion``）。

永不静默换算：每次规范化产出审计记录（原始值/单位/基准/规范化值/
换算因子与依据/派生标记/核实状态）；已规范化观测再次规范化（重复换算）
直接拒绝。
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

from core.constants import ELEMENT_MOLAR_MASS, IONS, get_ion, ion_label
from core.units import UNIT_MEQ_L, UNIT_MG_L, UNIT_MMOL_L, canonical_unit

__all__ = [
    "BASIS_ION",
    "BASIS_ELEMENT_N",
    "BASIS_CACO3",
    "BASIS_TITRATION_ALKALINITY",
    "REPORTING_BASES",
    "BASIS_LABELS",
    "BASIS_SENSITIVE_IONS",
    "ALLOWED_BASES",
    "ELEMENT_MOLAR_MASS",
    "CACO3_EQUIVALENT_WEIGHT",
    "BasisError",
    "UnresolvedBasisError",
    "allowed_bases",
    "basis_label",
    "factor_to_ion_mg",
    "normalize_observation",
    "Observation",
    "detect_basis_suggestion",
    "resolve_declaration_basis",
    "basis_options_text",
]

BASIS_ION = "ion"
BASIS_ELEMENT_N = "element_N"
BASIS_CACO3 = "CaCO3"
BASIS_TITRATION_ALKALINITY = "titration_alkalinity"

REPORTING_BASES: Tuple[str, ...] = (
    BASIS_ION,
    BASIS_ELEMENT_N,
    BASIS_CACO3,
    BASIS_TITRATION_ALKALINITY,
)

BASIS_LABELS: Mapping[str, str] = {
    BASIS_ION: "以离子计",
    BASIS_ELEMENT_N: "以元素 N 计",
    BASIS_CACO3: "总碱度以 CaCO3 计",
    BASIS_TITRATION_ALKALINITY: "滴定碱度（以 HCO3 当量计）",
}

#: 基准会影响数值含义、必须带基准身份的离子
BASIS_SENSITIVE_IONS: Tuple[str, ...] = ("NO3", "NO2", "NH4", "HCO3")

ALLOWED_BASES: Mapping[str, Tuple[str, ...]] = {
    "NO3": (BASIS_ION, BASIS_ELEMENT_N),
    "NO2": (BASIS_ION, BASIS_ELEMENT_N),
    "NH4": (BASIS_ION, BASIS_ELEMENT_N),
    "HCO3": (BASIS_ION, BASIS_CACO3, BASIS_TITRATION_ALKALINITY),
}


#: 元素摩尔质量（g/mol）：core.constants 显式常数表再导出，
#: 保持既有 import 路径；数值与约定说明只在 constants 登记一份。
# ELEMENT_MOLAR_MASS imported above.

#: CaCO3 当量质量 g/eq = M(CaCO3)/2，由显式元素表计算（=50.0435）。
CACO3_EQUIVALENT_WEIGHT = (
    ELEMENT_MOLAR_MASS["Ca"] + ELEMENT_MOLAR_MASS["C"]
    + 3 * ELEMENT_MOLAR_MASS["O"]
) / 2.0


class BasisError(ValueError):
    """报告基准未知、与离子/单位冲突或重复换算。"""


class UnresolvedBasisError(BasisError):
    """基准未解析：正式计算必须阻断，并给出可修复提示。"""


def allowed_bases(ion: object) -> Tuple[str, ...]:
    """该离子允许声明的报告基准（非敏感离子只有 ion）。"""
    key = get_ion(ion).key
    return ALLOWED_BASES.get(key, (BASIS_ION,))


def basis_label(ion: object, basis: object) -> str:
    """带离子名的基准展示，如「以 NO3- 计」「以 N 计（NO3）」。"""
    key = get_ion(ion).key
    if basis == BASIS_ION:
        return f"以 {ion_label(key)} 计"
    if basis == BASIS_ELEMENT_N:
        return f"以元素 N 计（{key}）"
    return BASIS_LABELS.get(str(basis), str(basis))


def basis_options_text(ion: object) -> str:
    """可修复提示用的可选值清单。"""
    return "、".join(
        f"{basis}（{basis_label(ion, basis)}）" for basis in allowed_bases(ion)
    )


def _check_basis(ion_key: str, basis: object, *, column_label: Optional[str]) -> str:
    where = f"{column_label}列 " if column_label else ""
    if basis is None or (isinstance(basis, str) and basis.strip() in ("", "unresolved")):
        raise UnresolvedBasisError(
            f"{where}{ion_label(ion_key)} 报告基准未解析，已阻断正式计算："
            f"请在核对步骤为该列声明基准，可选 {basis_options_text(ion_key)}；"
            "未声明前不按离子基准静默换算"
        )
    if basis not in REPORTING_BASES:
        raise BasisError(
            f"{where}{ion_label(ion_key)} 报告基准 {basis!r} 未知；"
            f"可选 {basis_options_text(ion_key)}"
        )
    if basis not in allowed_bases(ion_key):
        raise BasisError(
            f"{where}{ion_label(ion_key)} 不能声明基准 {basis}（{BASIS_LABELS[basis]}），"
            f"与该离子冲突；可选 {basis_options_text(ion_key)}"
        )
    return str(basis)


def factor_to_ion_mg(ion: object, basis: object, unit: object, *,
                     column_label: Optional[str] = None) -> Tuple[float, str]:
    """报告值 → 离子基准 mg/L 的乘数与换算依据文本。

    基准只改变质量/物质的量的计法：meq/L 是当量，同一物种的当量不随
    报告基准改变；mmol/L 以 N 计与以离子计物质的量相同（每离子含 1 个 N）。
    CaCO3 基准 mmol/L 指 mmol CaCO3 = 2 meq 碱度。
    """
    ion_obj = get_ion(ion)
    key = ion_obj.key
    resolved = _check_basis(key, basis, column_label=column_label)
    canonical = canonical_unit(unit)
    m_ion = ion_obj.molar_mass
    z = ion_obj.charge
    if resolved == BASIS_TITRATION_ALKALINITY and canonical == UNIT_MMOL_L:
        raise BasisError(
            f"{ion_label(key)} 滴定碱度不能用 mmol/L 声明（碱度是当量语义，"
            "mmol 与 meq 相差价态倍数）：请改声明 meq/L 碱度，"
            "或总碱度以 CaCO3 计（mg/L）"
        )
    if canonical == UNIT_MEQ_L:
        return m_ion / z, f"meq/L × M({key})/|z| = ×{m_ion / z:.6g} → 离子 mg/L"
    if canonical == UNIT_MMOL_L:
        if resolved == BASIS_CACO3:
            factor = 2.0 * m_ion
            return factor, (
                f"mmol/L as CaCO3 × 2 meq/mmol × M({key}) = ×{factor:.6g} "
                "→ 派生 HCO3 mg/L"
            )
        return m_ion, f"mmol/L × M({key}) = ×{m_ion:.6g} → 离子 mg/L（物质的量不随基准改变）"
    # mg/L
    if resolved == BASIS_ION:
        return 1.0, "mg/L 以离子计，恒等规范化"
    if resolved == BASIS_ELEMENT_N:
        m_n = ELEMENT_MOLAR_MASS["N"]
        factor = m_ion / m_n
        return factor, (
            f"mg/L 以 N 计 × M({key})/M(N) = {m_ion:.3f}/{m_n:.4f} "
            f"= ×{factor:.6g} → 离子 mg/L"
        )
    if resolved == BASIS_CACO3:
        factor = m_ion / CACO3_EQUIVALENT_WEIGHT
        return factor, (
            f"总碱度 mg/L as CaCO3 × M(HCO3)/[M(CaCO3)/2] "
            f"= {m_ion:.3f}/{CACO3_EQUIVALENT_WEIGHT:.4f} = ×{factor:.6g} "
            "→ 派生 HCO3 mg/L（非实测 HCO3-）"
        )
    # titration_alkalinity mg/L as HCO3 equivalent
    return 1.0, "滴定碱度 mg/L 以 HCO3 当量计，数值恒等，身份为派生（非物种实测）"


def normalize_observation(ion: object, value, unit: object, basis: object, *,
                          column_label: Optional[str] = None,
                          verification_state: str = "formal_review") -> dict:
    """把一个观测值规范化为离子基准 mg/L + meq/L，并产出审计记录。

    未解析/冲突基准抛 :class:`BasisError`（含可修复提示）；NaN 原样传播
    且审计记录保留；±inf 拒绝。``verification_state`` 记录基准身份的核实
    状态（formal_review / default_ion_unreviewed / inherent_ion）。
    """
    ion_obj = get_ion(ion)
    key = ion_obj.key
    factor, rationale = factor_to_ion_mg(
        key, basis, unit, column_label=column_label)
    canonical = canonical_unit(unit)
    if value is None:
        numeric = float("nan")
    else:
        if isinstance(value, bool):
            raise BasisError(f"{ion_label(key)} 观测值不能是布尔值")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as exc:
            raise BasisError(f"{ion_label(key)} 观测值不是数值：{value!r}") from exc
    if math.isinf(numeric):
        raise BasisError(f"{ion_label(key)} 观测值为正/负无穷，不能参与规范化换算")
    normalized_mg = numeric * factor
    normalized_meq = normalized_mg * ion_obj.charge / ion_obj.molar_mass
    derived = basis in (BASIS_CACO3, BASIS_TITRATION_ALKALINITY)
    return {
        "ion": key,
        "raw_value": None if math.isnan(numeric) else numeric,
        "raw_unit": canonical,
        "reporting_basis": str(basis),
        "reporting_basis_label": basis_label(key, basis),
        "normalized_mg_per_l": None if math.isnan(normalized_mg) else normalized_mg,
        "normalized_meq_per_l": None if math.isnan(normalized_meq) else normalized_meq,
        "factor_to_ion_mg": factor,
        "conversion_rationale": rationale,
        "derived": derived,
        "identity": "derived_alkalinity_equivalent" if derived else "ion_concentration",
        "verification_state": verification_state,
    }


@dataclass(frozen=True)
class Observation:
    """带基准身份的观测值；规范化只能做一次，重复换算拒绝。"""

    ion: str
    value: Optional[float]
    unit: str
    reporting_basis: Optional[str]
    normalized: bool = False

    def normalize(self, *, column_label: Optional[str] = None,
                  verification_state: str = "formal_review") -> dict:
        if self.normalized:
            raise BasisError(
                f"{ion_label(self.ion)} 观测已规范化，拒绝重复换算："
                "请使用原始值与原始基准重新规范化，不要对规范化值再乘基准因子"
            )
        audit = normalize_observation(
            self.ion, self.value, self.unit, self.reporting_basis,
            column_label=column_label, verification_state=verification_state)
        # R01：同一观测对象规范化成功后即被消费（frozen 亦置位），
        # 生产路径保留该对象时二次规范化真正触发拒绝，而不是每次
        # 新建即弃、守卫永不生效。失败（抛错）不消费，可修正后重试。
        object.__setattr__(self, "normalized", True)
        return audit


# =====================================================================
# 表头基准证据识别（只作建议/阻断依据，不代替用户正式声明）
# =====================================================================
# R02 右边界：元素标记的尾随 N 后不得紧跟字母/数字，但允许下划线
# 分隔单位（NO3-N_mg/L、NO3_N_mg/L）——\b 在 N 与 _ 之间不成立，
# 故用 (?![A-Za-z0-9]) 而非 \b。强元素标记（以 N 计 / NO3-N 式 /
# as N）优先于离子标记；硝酸盐氮/氨氮等泛称是弱标记，显式
# 「以铵根计」等离子计法可压过（见 detect_basis_suggestion）。
# R02 固定清单（Grok 三审，清单外不扩）：Nitrate-N/Nitrate_N/硝酸盐-N/
# NO3⁻-N/NO3--N/NO3—N/NO3(mg N/L)/NO3(as_N)/NO3(as Nitrogen) 及
# NO2/NH4 对应形（含 NH4+-N、NH4⁺-N、Ammonium-N、亚硝酸盐-N），
# 接 (mg/L) 或 _mg/L 结论不变。裸 NO3/Nitrate/硝酸盐/NH4/NO2 无建议；
# NO3(as NO3)、氨氮（以铵根计）、硝酸盐（以硝酸根计）仍 ion。
_STRONG_ELEMENT_N_MARKER = re.compile(
    r"(以\s*n\s*计|以氮计"
    r"|(?:no3|no2|nh4)\s*[+\-]?\s*[-–—_]{1,2}\s*n(?![A-Za-z0-9])"
    r"|(?:no3|no2|nh4)\s*[-–_]?\s*n(?![A-Za-z0-9])"
    r"|(?:nitrate|nitrite|ammonium|硝酸盐|亚硝酸盐)\s*[-–—_]\s*n(?![A-Za-z0-9])"
    r"|mg\s*n\s*/\s*l(?![A-Za-z0-9])"
    r"|as[\s_]+(?:nitrogen|n)(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
_ELEMENT_N_MARKER = re.compile(
    r"(以\s*n\s*计|以氮计"
    r"|(?:no3|no2|nh4)\s*[+\-]?\s*[-–—_]{1,2}\s*n(?![A-Za-z0-9])"
    r"|(?:no3|no2|nh4)\s*[-–_]?\s*n(?![A-Za-z0-9])"
    r"|(?:nitrate|nitrite|ammonium|硝酸盐|亚硝酸盐)\s*[-–—_]\s*n(?![A-Za-z0-9])"
    r"|mg\s*n\s*/\s*l(?![A-Za-z0-9])"
    r"|as[\s_]+(?:nitrogen|n)(?![A-Za-z0-9])|氮含量|硝酸盐氮|亚硝酸盐氮|氨氮)",
    re.IGNORECASE,
)
_CACO3_MARKER = re.compile(
    r"(caco3|碳酸钙|以钙计)", re.IGNORECASE)
_ALKALINITY_MARKER = re.compile(r"(总碱度|碱度|alkalinity)", re.IGNORECASE)
# R02：as NO3 / as NH4 等离子标记加右边界——as NO3-N 中 as NO3 只是
# 元素标记的前缀，不得误读为以离子计；as NO34 亦非离子标记。
_ION_MARKER = re.compile(
    r"(以\s*no3(?![A-Za-z0-9])|以硝酸根计|以硝酸盐计"
    r"|as\s+no3(?![A-Za-z0-9])(?!\s*[-–_]\s*n(?![A-Za-z0-9]))"
    r"|以\s*no2(?![A-Za-z0-9])|以亚硝酸根计|以亚硝酸盐计"
    r"|as\s+no2(?![A-Za-z0-9])(?!\s*[-–_]\s*n(?![A-Za-z0-9]))"
    r"|以\s*nh4(?![A-Za-z0-9])|以铵计|以铵根计|以铵离子计"
    r"|as\s+nh4(?![A-Za-z0-9])(?!\s*[-–_]\s*n(?![A-Za-z0-9]))"
    r"|以\s*hco3(?![A-Za-z0-9])|以重碳酸根计|以碳酸氢根计"
    r"|as\s+hco3(?![A-Za-z0-9]))",
    re.IGNORECASE,
)


def _header_text(header: object) -> str:
    text = unicodedata.normalize("NFKC", "" if header is None else str(header))
    return text.translate(str.maketrans({"⁻": "-", "⁺": "+", "−": "-", "₃": "3",
                                         "₄": "4", "₂": "2"}))


def detect_basis_suggestion(header: object, metric: object):
    """从表头识别基准证据。返回 (建议基准或 None, 证据文本, 是否阻断级)。

    阻断级 = 表头带非离子基准/碱度标记，未正式声明前不得正式计算。
    建议只是预填核对界面的选择，永远不代替用户正式声明。
    """
    if metric not in IONS:
        return None, "", False
    key = str(metric)
    text = _header_text(header)
    if key in ("NO3", "NO2", "NH4"):
        # R02 元素标记优先：强元素标记（以 N 计 / NO3-N 式 / as N，
        # 含 as NO3-N）压过一切离子标记，阻断级；只有泛称氮标记
        # （氨氮/硝酸盐氮）时，显式「以离子计」（如「氨氮（以铵根
        # 计）」）才压过泛称。冲突声明仍须覆盖理由。
        if _STRONG_ELEMENT_N_MARKER.search(text):
            return BASIS_ELEMENT_N, f"表头「{header}」带以 N 计标记", True
        if _ION_MARKER.search(text):
            return BASIS_ION, f"表头「{header}」明示以离子计", False
        if _ELEMENT_N_MARKER.search(text):
            return BASIS_ELEMENT_N, f"表头「{header}」带以 N 计标记", True
    if key == "HCO3" and _ALKALINITY_MARKER.search(text):
        if _CACO3_MARKER.search(text):
            return BASIS_CACO3, f"表头「{header}」为总碱度以 CaCO3 计", True
        if _ION_MARKER.search(text):
            # 「总碱度（以 HCO3 计）」是滴定碱度以 HCO3 当量表达，
            # 身份为派生而非 HCO3- 物种实测（批 B 口径核实）：预填
            # titration_alkalinity，声明滴定碱度不冲突；声明 ion
            # （冒充实测）或 CaCO3（换算不同）才冲突（R02 双向）。
            return (BASIS_TITRATION_ALKALINITY,
                    f"表头「{header}」为总碱度以 HCO3 当量计（滴定碱度）",
                    True)
        return None, (
            f"表头「{header}」是碱度列：请声明总碱度以 CaCO3 计，"
            "还是滴定碱度以 HCO3 当量计；两者换算不同，不得自动填成 HCO3- 实测"
        ), True
    if key == "HCO3" and _CACO3_MARKER.search(text):
        return BASIS_CACO3, f"表头「{header}」带 CaCO3 基准标记", True
    if key in BASIS_SENSITIVE_IONS and _ION_MARKER.search(text):
        return BASIS_ION, f"表头「{header}」明示以离子计", False
    return None, "", False


def resolve_declaration_basis(declaration: Mapping, reviews, effective_basis=None,
                              override_reason=None) -> dict:
    """解析一列的基准身份：正式声明 > 表头阻断证据 > 低置信默认。

    返回 {basis, verification_state, evidence, blocking, basis_conflict}；
    blocking=True 时正式计算必须阻断。旧项目声明缺少
    reporting_basis_selection 字段时按表头证据回退解析，不假装已正式
    声明（历史项目只读兼容仍 NOT RUN）。

    R02 冲突裁决（修复批 05，服务层拦截、绕过界面同样生效）：表头带
    阻断级基准证据而正式声明与之不一致时，须携带显式覆盖理由才放行——
    理由来源依次为参数 ``override_reason``、声明字段
    ``reporting_basis_override_reason``、正式核对记录字段
    ``basis_override_reason``（通用核对 reason 不算冲突确认）。
    无理由（或空白）→ blocking=True、verification_state=
    ``basis_conflict_unresolved``，与未声明同级阻断；有理由 →
    formal_review 且 ``basis_conflict={header_evidence, declared,
    reason}`` 留痕供 provenance/审计。无冲突时 basis_conflict=None。
    """
    metric = declaration.get("metric_selection")
    if metric not in IONS:
        return {"basis": None, "verification_state": "not_applicable",
                "evidence": "", "blocking": False, "basis_conflict": None}
    if metric not in BASIS_SENSITIVE_IONS:
        return {"basis": BASIS_ION, "verification_state": "inherent_ion",
                "evidence": "非基准敏感离子，基准恒为以离子计", "blocking": False,
                "basis_conflict": None}
    selection = declaration.get("reporting_basis_selection")
    # effective_basis 由调用方经 effective_axis 校验正式核对记录与目标指纹后传入；
    # 未传时退回本地检查（正式记录 + 决策与选择一致）。
    record = None
    if effective_basis is None:
        review_id = (declaration.get("axis_reviews") or {}).get("reporting_basis")
        record = next((r for r in reviews or () if r.get("review_id") == review_id), None)
        if (record is not None and record.get("review_state") == "user_confirmed"
                and record.get("basis_type") != "temporary_inference"
                and record.get("decision") == selection):
            effective_basis = selection
    suggestion, evidence, header_blocking = detect_basis_suggestion(
        declaration.get("original_header"), metric)
    if effective_basis in allowed_bases(metric):
        # 冲突双向（R02 新复审）：表头明示任一基准（非离子阻断级标记，
        # 或明示以离子计）而正式声明为另一基准即冲突，无专门理由阻断；
        # 碱度表头建议为 None 时声明 CaCO3/titration 是消歧，声明 ion
        # 才与碱度证据冲突。无标记表头建议为 None 且非阻断，不冲突。
        conflict = (
            (suggestion is not None and suggestion != effective_basis)
            or (header_blocking and suggestion is None
                and effective_basis == BASIS_ION))
        if not conflict:
            return {"basis": effective_basis, "verification_state": "formal_review",
                    "evidence": "用户已在核对步骤正式声明报告基准",
                    "blocking": False, "basis_conflict": None}
        reason = override_reason
        if reason is None:
            reason = declaration.get("reporting_basis_override_reason")
        if reason is None and record is not None:
            reason = record.get("basis_override_reason")
        reason = str(reason).strip() if reason is not None else ""
        basis_conflict = {"header_evidence": evidence,
                          "declared": effective_basis,
                          "reason": reason or None}
        if not reason:
            return {"basis": effective_basis,
                    "verification_state": "basis_conflict_unresolved",
                    "evidence": (
                        f"表头基准证据与正式声明冲突，已阻断正式计算：{evidence}，"
                        f"但声明为 {effective_basis}（{basis_label(metric, effective_basis)}）；"
                        "请改按表头证据声明，或提供显式覆盖理由"
                        "（reporting_basis_override_reason）说明为何不采表头标记"),
                    "blocking": True, "basis_conflict": basis_conflict}
        return {"basis": effective_basis, "verification_state": "formal_review",
                "evidence": (
                    f"表头基准证据与正式声明冲突，用户已提供覆盖理由放行："
                    f"{evidence}，声明 {effective_basis}，理由：{reason}"),
                "blocking": False, "basis_conflict": basis_conflict}
    if header_blocking:
        return {"basis": suggestion, "verification_state": "unresolved_header_evidence",
                "evidence": evidence, "blocking": True, "basis_conflict": None}
    if selection in allowed_bases(metric):
        # 已选择但未正式确认（草稿）：仍属未解析，不得当正式身份。
        return {"basis": selection, "verification_state": "unresolved_draft_selection",
                "evidence": "基准已选择但未正式确认", "blocking": True,
                "basis_conflict": None}
    return {"basis": BASIS_ION, "verification_state": "default_ion_unreviewed",
            "evidence": "表头无基准标记，按离子基准低置信度身份记录；"
                        "请在核对步骤逐列确认基准",
            "blocking": False, "basis_conflict": None}
