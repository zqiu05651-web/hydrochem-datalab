"""列名识别与映射（阶段2a）。

职责边界
--------
* 只做"表头文本 → 标准字段"的识别与**建议**，不改数据、不做单位换算。
* 标准离子字段与阶段1 ``core.constants.IONS`` 完全一致；NH4/NO2 识别但默认不进 CBE。
* 识别结果带置信度、映射依据、单位；无法确定时标"需人工确认"，不猜。
* 同一个标准离子对应多个原始列时只标记冲突，不合并。

单位识别
--------
支持 mg/L、mmol/L、meq/L、μg/L（ug/L）、g/L、µS/cm、mS/cm。
μg/L、g/L、µS/cm、mS/cm 不是阶段1 ``units.py`` 支持的浓度单位，
标 ``unit_supported=False`` 并原样保留文本，**不换算、不改阶段1代码**。
表头没有单位时 ``unit=None``，标待确认，绝不默认 mg/L。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Iterable, Optional, Sequence

from core.constants import IONS, try_ion_key
from core.units import UnknownUnitError, canonical_unit

__all__ = [
    "ION_FIELDS",
    "PROPERTY_FIELDS",
    "HEADER_FIELD_LABELS",
    "UnitMatch",
    "HeaderMatch",
    "ColumnMappingReport",
    "extract_unit",
    "normalize_header",
    "identify_header",
    "map_headers",
]

#: 可参与 CBE 的离子（与阶段1一致）
ION_FIELDS = ("Na", "K", "Ca", "Mg", "HCO3", "CO3", "Cl", "SO4", "NO3", "F")
#: 可选离子（识别但不默认参与 CBE）
OPTIONAL_ION_FIELDS = ("NH4", "NO2")
#: 非离子指标
PROPERTY_FIELDS = ("sample_id", "pH", "TDS", "EC", "TEMP")

HEADER_FIELD_LABELS = {
    "Na": "钠",
    "K": "钾",
    "Ca": "钙",
    "Mg": "镁",
    "HCO3": "重碳酸盐",
    "CO3": "碳酸盐",
    "Cl": "氯化物",
    "SO4": "硫酸盐",
    "NO3": "硝酸盐",
    "F": "氟化物",
    "NH4": "铵",
    "NO2": "亚硝酸盐",
    "Na_K": "钠钾合并列",
    "sample_id": "样品编号",
    "pH": "pH",
    "TDS": "总溶解固体",
    "EC": "电导率",
    "TEMP": "温度",
}

# =====================================================================
# 单位识别
# =====================================================================
_UNIT_PATTERN = re.compile(
    r"(?:mg|mmol|meq|mEq|μg|µg|ug|g)\s*(?:/|·|／)\s*(?:L|l)(?:-?1|⁻¹)?"
    r"|(?:毫克|毫摩尔|毫当量|微克|克)\s*(?:/|／)\s*升"
    r"|mS\s*/\s*cm|µS\s*/\s*cm|uS\s*/\s*cm|μS\s*/\s*cm",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class UnitMatch:
    """表头/单位行中的单位片段。"""

    text: str
    canonical: Optional[str]
    supported: bool
    reason: str


def extract_unit(text: object) -> Optional[UnitMatch]:
    """从表头文本中抽取第一个单位；没有单位返回 None。

    注意：``μg/L``、``g/L``、``µS/cm`` 会被识别为"有单位"，但
    ``supported=False``（阶段1 不支持），调用方必须保留原文并请人工确认。
    """
    if text is None:
        return None
    match = _UNIT_PATTERN.search(str(text))
    if not match:
        return None
    raw = match.group(0)
    try:
        canonical = canonical_unit(raw)
        return UnitMatch(text=raw, canonical=canonical, supported=True, reason="阶段1 支持该单位")
    except UnknownUnitError as exc:
        return UnitMatch(
            text=raw,
            canonical=None,
            supported=False,
            reason=f"阶段1 不支持该单位，需人工换算并说明依据（{exc}）",
        )


# =====================================================================
# 表头归一化与同义词
# =====================================================================
_SYMBOL_TRANSLATE = str.maketrans(
    {
        "⁻": "-",
        "⁺": "+",
        "−": "-",
        "–": "-",
        "—": "-",
        "·": "",
        "•": "",
        "（": "(",
        "）": ")",
        "【": "[",
        "】": "]",
    }
)

_BASIS_MARKER = re.compile(r"(以n计|以氮计|no3-?n|nh4-?n|no2-?n|-n$|硝酸盐氮|亚硝酸盐氮|氨氮)", re.IGNORECASE)
_KNA_PATTERN = re.compile(r"(na\s*\+?\s*k|k\s*\+?\s*na|钠\s*钾|钾\s*钠)", re.IGNORECASE)


def normalize_header(text: object) -> str:
    """归一化表头：NFKC、去单位、去空格与修饰符号、统一大小写符号。"""
    if text is None:
        return ""
    stripped = _UNIT_PATTERN.sub(" ", str(text))
    normalized = unicodedata.normalize("NFKC", stripped).translate(_SYMBOL_TRANSLATE)
    normalized = re.sub(r"[\s_]+", "", normalized)
    normalized = normalized.strip("()[]{}:：")
    return normalized.lower()


_RAW_SYNONYMS: dict[str, tuple[str, str, str]] = {
    # 归一化文本: (标准字段, 置信度, 类别)
    "样品编号": ("sample_id", "high", "property"),
    "样品号": ("sample_id", "high", "property"),
    "水样编号": ("sample_id", "high", "property"),
    "样品": ("sample_id", "medium", "property"),
    "样号": ("sample_id", "medium", "property"),
    "编号": ("sample_id", "medium", "property"),
    "sample": ("sample_id", "high", "property"),
    "sampleid": ("sample_id", "high", "property"),
    "sample_id": ("sample_id", "high", "property"),
    "id": ("sample_id", "medium", "property"),
    "井号": ("sample_id", "medium", "property"),
    "点号": ("sample_id", "medium", "property"),
    "采样点": ("sample_id", "medium", "property"),
    "取样点": ("sample_id", "medium", "property"),
    "ph": ("pH", "high", "property"),
    "ph值": ("pH", "high", "property"),
    "酸碱度": ("pH", "medium", "property"),
    "tds": ("TDS", "high", "property"),
    "总溶解固体": ("TDS", "high", "property"),
    "溶解性总固体": ("TDS", "high", "property"),
    "矿化度": ("TDS", "low", "property"),
    "ec": ("EC", "high", "property"),
    "电导率": ("EC", "high", "property"),
    "电导": ("EC", "medium", "property"),
    "conductivity": ("EC", "high", "property"),
    "比电导": ("EC", "medium", "property"),
    "spc": ("EC", "medium", "property"),
    "温度": ("TEMP", "high", "property"),
    "水温": ("TEMP", "high", "property"),
    "temp": ("TEMP", "high", "property"),
    "temperature": ("TEMP", "high", "property"),
    # 离子中文名
    "钠": ("Na", "high", "ion"),
    "钠离子": ("Na", "high", "ion"),
    "sodium": ("Na", "high", "ion"),
    "钾": ("K", "high", "ion"),
    "钾离子": ("K", "high", "ion"),
    "potassium": ("K", "high", "ion"),
    "钙": ("Ca", "high", "ion"),
    "钙离子": ("Ca", "high", "ion"),
    "calcium": ("Ca", "high", "ion"),
    "镁": ("Mg", "high", "ion"),
    "镁离子": ("Mg", "high", "ion"),
    "magnesium": ("Mg", "high", "ion"),
    "碳酸氢根": ("HCO3", "high", "ion"),
    "重碳酸根": ("HCO3", "high", "ion"),
    "碳酸氢盐": ("HCO3", "high", "ion"),
    "重碳酸盐": ("HCO3", "high", "ion"),
    "碳酸氢根离子": ("HCO3", "high", "ion"),
    "bicarbonate": ("HCO3", "high", "ion"),
    "碳酸根": ("CO3", "high", "ion"),
    "碳酸盐": ("CO3", "high", "ion"),
    "carbonate": ("CO3", "high", "ion"),
    "氯离子": ("Cl", "high", "ion"),
    "氯化物": ("Cl", "high", "ion"),
    "氯": ("Cl", "medium", "ion"),
    "chloride": ("Cl", "high", "ion"),
    "硫酸根": ("SO4", "high", "ion"),
    "硫酸盐": ("SO4", "high", "ion"),
    "硫酸根离子": ("SO4", "high", "ion"),
    "sulfate": ("SO4", "high", "ion"),
    "sulphate": ("SO4", "high", "ion"),
    "硝酸根": ("NO3", "high", "ion"),
    "硝酸盐": ("NO3", "high", "ion"),
    # 批 B：硝酸盐氮=以 N 计（基准标记另行要求人工确认）；以硝酸盐计=离子计
    "硝酸盐氮": ("NO3", "high", "ion"),
    "以硝酸盐计": ("NO3", "high", "ion"),
    "以硝酸根计": ("NO3", "high", "ion"),
    "nitrate": ("NO3", "high", "ion"),
    "氟离子": ("F", "high", "ion"),
    "氟化物": ("F", "high", "ion"),
    "氟": ("F", "medium", "ion"),
    "fluoride": ("F", "high", "ion"),
    "铵离子": ("NH4", "high", "ion"),
    "铵": ("NH4", "medium", "ion"),
    "铵根": ("NH4", "high", "ion"),
    "氨氮": ("NH4", "high", "ion"),
    "ammonium": ("NH4", "high", "ion"),
    "亚硝酸根": ("NO2", "high", "ion"),
    "亚硝酸盐": ("NO2", "high", "ion"),
    "亚硝酸盐氮": ("NO2", "high", "ion"),
    "以亚硝酸盐计": ("NO2", "high", "ion"),
    "nitrite": ("NO2", "high", "ion"),
}

SYNONYMS: dict[str, tuple[str, str, str]] = {
    normalize_header(key): value for key, value in _RAW_SYNONYMS.items()
}

#: 模糊匹配只对 ASCII 词做（中文差一个字就是另一种离子，禁止模糊）
_FUZZY_CANDIDATES = {
    key: value for key, value in SYNONYMS.items() if key.isascii() and len(key) >= 4
}


def _parenthetical_parts(text: str) -> list[str]:
    inner = re.findall(r"[\(\[（【](.*?)[\)\]）】]", text)
    return [part for part in inner if part.strip()]


@dataclass(frozen=True)
class HeaderMatch:
    """一个表头单元格的识别结果。"""

    original: str
    normalized: str
    field: Optional[str]
    kind: str  # "ion" | "property" | "ion_group" | "unknown"
    confidence: str  # "high" | "medium" | "low" | "none"
    method: str  # "exact" | "synonym" | "fuzzy" | "none"
    evidence: str
    unit_text: Optional[str] = None
    unit: Optional[str] = None
    unit_supported: Optional[bool] = None
    unit_reason: Optional[str] = None
    needs_confirmation: bool = False
    notes: tuple[str, ...] = ()

    @property
    def is_ion(self) -> bool:
        return self.kind in ("ion", "ion_group")

    def to_dict(self) -> dict:
        return {
            "original": self.original,
            "normalized": self.normalized,
            "field": self.field,
            "kind": self.kind,
            "confidence": self.confidence,
            "method": self.method,
            "evidence": self.evidence,
            "unit_text": self.unit_text,
            "unit": self.unit,
            "unit_supported": self.unit_supported,
            "unit_reason": self.unit_reason,
            "needs_confirmation": self.needs_confirmation,
            "notes": list(self.notes),
        }


def _lookup_field(normalized: str) -> Optional[tuple[str, str, str, str]]:
    """返回 (field, kind, confidence, method) 或 None。"""
    if not normalized:
        return None
    key = try_ion_key(normalized)
    if key is not None:
        return key, "ion", "high", "exact"
    if normalized in SYNONYMS:
        field_name, confidence, kind = SYNONYMS[normalized]
        return field_name, kind, confidence, "synonym"
    if normalized.isascii() and len(normalized) >= 4:
        close = difflib.get_close_matches(normalized, list(_FUZZY_CANDIDATES), n=2, cutoff=0.9)
        if len(close) == 1:
            field_name, _confidence, kind = _FUZZY_CANDIDATES[close[0]]
            return field_name, kind, "low", "fuzzy"
    return None


def identify_header(text: object) -> HeaderMatch:
    """识别单个表头文本，返回带置信度与依据的 :class:`HeaderMatch`。"""
    original = "" if text is None else str(text)
    normalized = normalize_header(original)
    unit_match = extract_unit(original)
    notes: list[str] = []
    needs_confirmation = False

    # 钠钾合并列：绝不能自动算成 Na 或 K
    if _KNA_PATTERN.search(normalized):
        return HeaderMatch(
            original=original,
            normalized=normalized,
            field="Na_K",
            kind="ion_group",
            confidence="medium",
            method="synonym",
            evidence="命中「钾/钠合并列」写法（Na+K）",
            unit_text=unit_match.text if unit_match else None,
            unit=unit_match.canonical if unit_match else None,
            unit_supported=unit_match.supported if unit_match else None,
            unit_reason=unit_match.reason if unit_match else None,
            needs_confirmation=True,
            notes=("K+Na 合并列：默认不能当作 Na 参与 CBE，需人工决定拆分或按 Na 处理",),
        )

    candidates = [normalized]
    candidates.extend(normalize_header(part) for part in _parenthetical_parts(original))
    candidates.append(normalize_header(_UNIT_PATTERN.sub("", original)))
    # 去掉括号内的说明（如"硝酸盐(以N计)"→"硝酸盐"）
    candidates.append(normalize_header(re.sub(r"[\(（][^\)）]*[\)）]", "", original)))
    # "NO3-N" → 去掉 -N 再查一次（保留下方的 needs_confirmation 提示）
    if _BASIS_MARKER.search(normalized):
        suffix_stripped = re.sub(r"[-–]?n$", "", normalized)
        if suffix_stripped and suffix_stripped != normalized:
            candidates.append(suffix_stripped)

    found: Optional[tuple[str, str, str, str]] = None
    used = ""
    for candidate in candidates:
        if not candidate:
            continue
        found = _lookup_field(candidate)
        if found is not None:
            used = candidate
            break

    # 基准标记（以 N 计）会改变数值含义，必须人工确认
    if _BASIS_MARKER.search(normalized):
        needs_confirmation = True
        notes.append("检测到「以 N 计」写法：与离子基准不同，换算系数需人工确认")

    if found is None:
        return HeaderMatch(
            original=original,
            normalized=normalized,
            field=None,
            kind="unknown",
            confidence="none",
            method="none",
            evidence="未命中离子键、同义词或安全的模糊匹配",
            unit_text=unit_match.text if unit_match else None,
            unit=unit_match.canonical if unit_match else None,
            unit_supported=unit_match.supported if unit_match else None,
            unit_reason=unit_match.reason if unit_match else None,
            needs_confirmation=needs_confirmation,
            notes=tuple(notes),
        )

    field_name, kind, confidence, method = found
    if confidence == "low":
        needs_confirmation = True
        notes.append("模糊匹配置信度低，请确认")
    if unit_match is not None and not unit_match.supported:
        needs_confirmation = True
        notes.append(unit_match.reason or "单位不受支持")
    return HeaderMatch(
        original=original,
        normalized=normalized,
        field=field_name,
        kind=kind,
        confidence=confidence,
        method=method,
        evidence=f"归一化后 {used!r} 命中" + ("离子键" if method == "exact" else "同义词表"),
        unit_text=unit_match.text if unit_match else None,
        unit=unit_match.canonical if unit_match else None,
        unit_supported=unit_match.supported if unit_match else None,
        unit_reason=unit_match.reason if unit_match else None,
        needs_confirmation=needs_confirmation,
        notes=tuple(notes),
    )


# =====================================================================
# 整行/整表映射
# =====================================================================
@dataclass(frozen=True)
class ColumnMappingReport:
    """一组表头的映射结果（只建议、不改数据）。"""

    items: tuple[HeaderMatch, ...]
    conflicts: tuple[dict, ...] = ()
    unknown_columns: tuple[str, ...] = ()
    missing_units: tuple[str, ...] = ()
    ion_columns: dict = field(default_factory=dict)
    needs_confirmation: bool = False

    def to_dict(self) -> dict:
        return {
            "items": [item.to_dict() for item in self.items],
            "conflicts": list(self.conflicts),
            "unknown_columns": list(self.unknown_columns),
            "missing_units": list(self.missing_units),
            "ion_columns": dict(self.ion_columns),
            "needs_confirmation": self.needs_confirmation,
        }


def _apply_external_units(matches: list, units: Sequence[object]) -> list:
    """用独立单位行（或多层表头的单位层）覆盖表头里的单位。"""
    if len(units) != len(matches):
        raise ValueError(
            f"units 长度 {len(units)} 与 headers 长度 {len(matches)} 不一致"
        )
    result = []
    for match, unit_cell in zip(matches, units):
        if match.kind != "ion" or unit_cell is None or not str(unit_cell).strip():
            result.append(match)
            continue
        unit_match = extract_unit(unit_cell)
        if unit_match is None:
            result.append(
                replace(
                    match,
                    unit_text=str(unit_cell).strip(),
                    unit=None,
                    unit_supported=False,
                    unit_reason="单位行给出了文本，但无法识别为受支持单位",
                    needs_confirmation=True,
                    notes=tuple(match.notes) + ("单位文本无法识别，需人工确认",),
                )
            )
            continue
        supported = unit_match.supported
        result.append(
            replace(
                match,
                unit_text=unit_match.text,
                unit=unit_match.canonical,
                unit_supported=supported,
                unit_reason=unit_match.reason,
                needs_confirmation=match.needs_confirmation or (supported is False),
                notes=tuple(match.notes) + ((unit_match.reason,) if not supported else ()),
            )
        )
    return result


def map_headers(headers: Sequence[object], *, units: Optional[Sequence[object]] = None) -> ColumnMappingReport:
    """把一行表头映射为标准字段，并检查冲突、缺单位、未知列。

    Parameters
    ----------
    headers : Sequence[object]
        表头文本（通常是识别出的表头行）。
    units : Sequence[object] | None
        可选的**独立单位行**（与 ``headers`` 等长）。多层表头里单位常与字段分行，
        这时传进来，避免误报"缺单位"。``None``/空字符串表示该列没有单位。

    同一个标准离子对应多个原始列时：不合并、两列都保留，标记 ``conflicts``，
    并把两条记录都标为"需人工确认"。
    """
    matches = [identify_header(header) for header in headers]
    if units is not None:
        matches = _apply_external_units(matches, units)

    # 字段 → 出现的列下标（只针对离子；属性字段重复也提示）
    by_field: dict[str, list[int]] = {}
    for index, match in enumerate(matches):
        if match.field:
            by_field.setdefault(match.field, []).append(index)

    conflicts = []
    for field_name, positions in by_field.items():
        if len(positions) > 1:
            conflicts.append(
                {
                    "field": field_name,
                    "label": HEADER_FIELD_LABELS.get(field_name, field_name),
                    "columns": [matches[pos].original for pos in positions],
                    "reason": "同一标准字段对应多个原始列，未合并，需人工确认使用哪一列",
                }
            )

    conflict_fields = {item["field"] for item in conflicts}
    updated: list[HeaderMatch] = []
    missing_units: list[str] = []
    for match in matches:
        if match.field and match.field in conflict_fields:
            match = replace(
                match,
                needs_confirmation=True,
                notes=tuple(match.notes) + ("该字段存在重复列冲突，未自动合并",),
            )
        if match.kind == "ion":
            if match.unit is None:
                missing_units.append(match.original)
                match = replace(
                    match,
                    needs_confirmation=True,
                    notes=tuple(match.notes)
                    + ("未识别到单位：不默认 mg/L，需人工确认",),
                )
            elif match.unit_supported is False:
                match = replace(match, needs_confirmation=True)
        updated.append(match)

    unknown = tuple(match.original for match in updated if match.kind == "unknown")
    ion_columns = {
        match.field: match.original
        for match in updated
        if match.field and match.kind == "ion" and match.field not in conflict_fields
    }
    needs_confirmation = bool(
        conflicts
        or missing_units
        or any(match.needs_confirmation for match in updated if match.field)
        or any(match.confidence == "low" for match in updated)
    )

    return ColumnMappingReport(
        items=tuple(updated),
        conflicts=tuple(conflicts),
        unknown_columns=unknown,
        missing_units=tuple(missing_units),
        ion_columns=ion_columns,
        needs_confirmation=needs_confirmation,
    )