"""Read-only, rule-based water chemistry quality checks.

This module reports observations only. It does not edit inputs, resolve
confirmation items, or decide whether ``compute_cbe_verified`` may run.
"""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
import uuid
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import numpy as np
import pandas as pd

from column_mapper import extract_unit, identify_header
from core.constants import (
    DEFAULT_ANIONS,
    DEFAULT_CATIONS,
    STATUS_FAIL,
    STATUS_NOT_COMPUTABLE,
    STATUS_PASS,
    STATUS_WARNING,
)
from core.consistency import VerifiedCBEResult
from core.units import UNIT_MG_L, convert
from core.quality_control_rules import (
    HCO3_TDS_COEFFICIENT,
    MAD_ROBUST_Z_COEFFICIENT,
    RULE_DEFINITIONS,
    RULE_VERSION,
)

__all__ = [
    "QualityControlConfig",
    "QualityFinding",
    "QualityReport",
    "run_quality_checks",
]

REQUIRED_TDS_IONS = ("Na", "K", "Ca", "Mg", "Cl", "SO4", "NO3", "F", "HCO3")
ION_FIELDS = tuple(dict.fromkeys((*DEFAULT_CATIONS, *DEFAULT_ANIONS)))
_CBE_SUM_CATION = "sum_cation"
_PH = "pH"
_TDS = "TDS"
_EC = "EC"

_RULE_DETAILS = {
    rule_id: (details["basis"], details["applicability_limitations"])
    for rule_id, details in RULE_DEFINITIONS.items()
}

KNOWN_LIMITATIONS = (
    "QC 仅生成只读质量检查报告。",
    "QC 不修改原始数据。",
    "QC 不修改正式计算门禁，且不实现门禁适配器。",
    "QC 不自动确认 BDL。",
    "QC 不自动解决重复样品。",
    "QC 不自动修复或补造追溯信息。",
    "QC 不自动采纳公式修正。",
    "QC 不能替代人工审核。",
    "MAD 统计离群提示不代表数据错误。",
    "未提供清洗、追溯、重复检测或公式配对对象时，相应规则会标记 not_assessable。",
    "QC 报告通过不代表数据满足正式 CBE 计算条件。",
    "当前阶段尚未实现阶段3B数据诊断、阶段3C审计日志及后续用户界面。",
)


@dataclass(frozen=True)
class QualityControlConfig:
    ph_error_low: float = 0.0
    ph_warning_low: float = 5.0
    ph_warning_high: float = 10.0
    ph_error_high: float = 14.0
    tds_ratio_low: float = 1.0
    tds_ratio_high: float = 1.2
    tds_ec_reference_low: float = 0.55
    tds_ec_reference_high: float = 0.75
    tds_ec_warning_low: float = 0.5
    tds_ec_warning_high: float = 0.8
    ec_cation_ratio_low: float = 0.9
    ec_cation_ratio_high: float = 1.1
    ec_high_info_threshold: float = 5000.0
    mad_z_threshold: float = 3.5
    mad_min_samples: int = 8

    def __post_init__(self) -> None:
        numeric = [value for key, value in asdict(self).items() if key != "mad_min_samples"]
        if any(isinstance(value, bool) or not math.isfinite(float(value)) for value in numeric):
            raise ValueError("质量检查阈值必须是有限数值")
        if isinstance(self.mad_min_samples, bool) or not isinstance(self.mad_min_samples, int) or self.mad_min_samples < 1:
            raise ValueError("mad_min_samples 必须是正整数")
        if not (
            self.ph_error_low < self.ph_warning_low < self.ph_warning_high < self.ph_error_high
            and self.tds_ratio_low < self.tds_ratio_high
            and self.tds_ec_warning_low < self.tds_ec_reference_low
            < self.tds_ec_reference_high < self.tds_ec_warning_high
            and self.ec_cation_ratio_low < self.ec_cation_ratio_high
            and self.mad_z_threshold > 0
            and self.ec_high_info_threshold > 0
        ):
            raise ValueError("质量检查阈值次序或范围无效")


@dataclass(frozen=True)
class QualityFinding:
    finding_id: str
    rule_id: str
    rule_version: str
    severity: str
    observed_value: Any
    threshold: Any
    evidence: dict
    message: str
    sample_id: Optional[str]
    field: str
    finding_type: str
    basis: str
    applicability_limitations: str
    run_id: str = ""
    status: str = "detected"
    trace_ids: tuple[str, ...] = ()
    blocking: bool = False
    requires_confirmation: bool = False
    expected_condition: str = ""

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["trace_ids"] = list(self.trace_ids)
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "QualityFinding":
        values = dict(payload)
        values["trace_ids"] = tuple(values.get("trace_ids", ()))
        return cls(**values)


@dataclass(frozen=True)
class QualityReport:
    run_id: str
    input_file_sha256: str
    findings: tuple[QualityFinding, ...]
    thresholds: dict
    rule_catalog: dict
    generated_at: str
    known_limitations: tuple[str, ...] = KNOWN_LIMITATIONS

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "input_file_sha256": self.input_file_sha256,
            "generated_at": self.generated_at,
            "thresholds": dict(self.thresholds),
            "rule_catalog": dict(self.rule_catalog),
            "known_limitations": list(self.known_limitations),
            "findings": [finding.to_dict() for finding in self.findings],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "QualityReport":
        return cls(
            run_id=str(payload["run_id"]),
            input_file_sha256=str(payload["input_file_sha256"]),
            findings=tuple(QualityFinding.from_dict(item) for item in payload.get("findings", ())),
            thresholds=dict(payload.get("thresholds", {})),
            rule_catalog=dict(payload.get("rule_catalog", {})),
            generated_at=str(payload["generated_at"]),
            known_limitations=tuple(payload.get("known_limitations", KNOWN_LIMITATIONS)),
        )


def _normal_field(column: Any) -> Optional[str]:
    match = identify_header(column)
    if match.kind == "ion" and match.field:
        return match.field
    if match.field in {_PH, _TDS, _EC}:
        return match.field
    return None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, (bool, np.bool_)) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _is_missing(value: Any) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return True
    try:
        result = pd.isna(value)
    except (TypeError, ValueError):
        return False
    return isinstance(result, (bool, np.bool_)) and bool(result)


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


def _canonical_unit_lookup(units_map: Mapping, field: str, column: Any) -> Optional[str]:
    for key in (field, column):
        if key in units_map and units_map[key] is not None:
            return str(units_map[key])
    for key, value in units_map.items():
        if value is not None and _normal_field(key) == field:
            return str(value)
    header_unit = extract_unit(column)
    return header_unit.canonical if header_unit and header_unit.supported else None


def _ec_to_us_cm(value: Any, unit: Optional[str]) -> Optional[float]:
    if value is None or unit is None:
        return None
    normalized = unicodedata.normalize("NFKC", unit).strip().casefold().replace("μ", "u").replace("µ", "u")
    normalized = normalized.replace(" ", "")
    factors = {
        "us/cm": 1.0,
        "μs/cm": 1.0,
        "microsiemens/cm": 1.0,
        "microsiemens/centimeter": 1.0,
        "ms/cm": 1000.0,
        "millisiemens/cm": 1000.0,
        "millisiemens/centimeter": 1000.0,
    }
    factor = factors.get(normalized)
    numeric = _number(value)
    return numeric * factor if numeric is not None and factor is not None else None


def _index_columns(df: pd.DataFrame) -> dict[str, list[Any]]:
    result: dict[str, list[Any]] = {}
    for column in df.columns:
        field = _normal_field(column)
        if field:
            result.setdefault(field, []).append(column)
    return result


def _stable_finding_id(
    rule_id: str,
    rule_version: str,
    input_sha256: str,
    sample_id: Optional[str],
    field: str,
    finding_type: str,
) -> str:
    identity = {
        "rule_id": rule_id,
        "rule_version": rule_version,
        "input_file_sha256": input_sha256.lower(),
        "sample_id": sample_id,
        "field": field,
        "finding_type": finding_type,
    }
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "qf-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_quality_checks(
    data: pd.DataFrame,
    *,
    input_file_sha256: str,
    units_map: Mapping,
    water_types: Mapping[str, str],
    cbe_result: Optional[VerifiedCBEResult] = None,
    cleaning_result: Any = None,
    trace_table: Any = None,
    detection_report: Any = None,
    pairing_report: Any = None,
    config: Optional[QualityControlConfig] = None,
    report_cleaning_record_details: bool = False,
) -> QualityReport:
    """Run read-only QC over one source dataset and optional verified CBE result.

    Optional cleaning, trace, detection and pairing reports are observed only.
    The function never resolves issues or changes formal computation gating.
    ``water_types`` explicitly maps sample IDs to groups; ``cbe_result`` is the
    sole source for the cation sum rule. Missing cleaning links are summarized
    unless ``report_cleaning_record_details`` requests per-field findings.
    """
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data 必须是 pandas.DataFrame")
    if not isinstance(units_map, Mapping):
        raise TypeError("units_map 必须是 Mapping")
    if not isinstance(water_types, Mapping):
        raise TypeError("water_types 必须是 sample_id 到 water_type 的 Mapping")
    if not isinstance(report_cleaning_record_details, bool):
        raise TypeError("report_cleaning_record_details 必须是 bool")
    if not isinstance(input_file_sha256, str) or len(input_file_sha256) != 64:
        raise ValueError("input_file_sha256 必须是64位十六进制 SHA256")
    try:
        int(input_file_sha256, 16)
    except ValueError as exc:
        raise ValueError("input_file_sha256 必须是64位十六进制 SHA256") from exc
    cfg = config or QualityControlConfig()
    columns = _index_columns(data)
    findings: list[QualityFinding] = []
    seen_ids: set[str] = set()
    run_id = str(uuid.uuid4())
    input_sha = input_file_sha256.lower()
    trace_records = tuple(getattr(trace_table, "records", ()) or ())

    def matching_trace_ids(sample_id: Optional[str], field: str) -> tuple[str, ...]:
        if sample_id is None:
            return ()
        return tuple(
            str(record.trace_id)
            for record in trace_records
            if str(getattr(record, "sample_id", "")) == str(sample_id)
            and str(getattr(record, "ion", "")) == field
            and getattr(record, "trace_id", None)
        )

    def add(
        rule_id: str,
        severity: str,
        observed: Any,
        threshold: Any,
        evidence: dict,
        message: str,
        sample_id: Optional[str],
        field: str,
        finding_type: str,
        *,
        trace_ids: tuple[str, ...] = (),
        status: Optional[str] = None,
        blocking: bool = False,
        requires_confirmation: bool = False,
        expected_condition: Optional[str] = None,
    ) -> None:
        basis, limitations = _RULE_DETAILS[rule_id]
        definition = RULE_DEFINITIONS[rule_id]
        finding_id = _stable_finding_id(rule_id, RULE_VERSION, input_sha, sample_id, field, finding_type)
        if finding_id in seen_ids:
            return
        seen_ids.add(finding_id)
        findings.append(QualityFinding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=RULE_VERSION,
            severity=severity,
            observed_value=_json_value(observed),
            threshold=_json_value(threshold),
            evidence=_json_value(evidence),
            message=message,
            sample_id=sample_id,
            field=field,
            finding_type=finding_type,
            basis=basis,
            applicability_limitations=limitations,
            run_id=run_id,
            status=status or ("not_assessable" if severity == "not_assessable" else "detected"),
            trace_ids=tuple(trace_ids or matching_trace_ids(sample_id, field)),
            blocking=bool(blocking),
            requires_confirmation=bool(requires_confirmation),
            expected_condition=expected_condition or definition["expected_condition"],
        ))

    # Sample identity checks operate on the original index and never rewrite it.
    sample_ids = [None if _is_missing(sample) else str(sample) for sample in data.index]
    for pos, sample_id in enumerate(sample_ids):
        if sample_id is None or not sample_id.strip():
            add("sample_id_integrity", "error", sample_id, "non-empty", {"row_position": pos}, "样品编号为空。", sample_id, "sample_id", "missing_sample_id")
    sample_counts = Counter(sample_id for sample_id in sample_ids if sample_id is not None and sample_id.strip())
    duplicate_ids = {sample_id for sample_id, count in sample_counts.items() if count > 1}
    for sample_id in sorted(duplicate_ids):
        positions = [pos for pos, value in enumerate(sample_ids) if value == sample_id]
        add("sample_id_integrity", "error", sample_id, "unique within input", {"row_positions": positions}, "样品编号在当前输入中重复；未合并记录。", sample_id, "sample_id", "duplicate_sample_id")

    ambiguous_columns = {field: cols for field, cols in columns.items() if len(cols) > 1}
    for field, cols in ambiguous_columns.items():
        add("unit_assessment", "not_assessable", cols, "one unambiguous column", {"columns": cols}, f"字段 {field} 有多个候选列，无法选择用于质量检查。", None, field, "ambiguous_input_column")

    selected = {field: cols[0] for field, cols in columns.items() if len(cols) == 1}
    raw_units = {
        field: _canonical_unit_lookup(units_map, field, column)
        for field, column in selected.items()
        if field not in {_PH}
    }

    def raw_at(pos: int, field: str) -> Any:
        column = selected.get(field)
        return None if column is None else data.iloc[pos][column]

    def mg_l_at(pos: int, ion: str) -> tuple[Optional[float], dict]:
        column = selected.get(ion)
        raw_value = None if column is None else data.iloc[pos][column]
        unit = raw_units.get(ion)
        number = _number(raw_value)
        converted = None
        conversion_error = None
        if number is not None and unit is not None:
            try:
                converted = float(convert(number, unit, UNIT_MG_L, ion=ion))
            except Exception as exc:
                conversion_error = str(exc)
        return converted, {"raw_value": _json_value(raw_value), "unit": unit, "mg_L": converted, "conversion_error": conversion_error}

    # Generic concentration value and unit observations.
    for pos, sample_id in enumerate(sample_ids):
        for ion in ION_FIELDS:
            if ion not in selected:
                if ion in REQUIRED_TDS_IONS:
                    add("required_ion_presence", "not_assessable", None, "one column and finite value", {"reason": "column absent"}, f"缺少 {ion} 列，相关离子总量无法评估。", sample_id, ion, "missing_required_ion_column")
                continue
            raw_value = raw_at(pos, ion)
            number = _number(raw_value)
            if number is None:
                is_missing = _is_missing(raw_value)
                severity = "not_assessable" if is_missing else "error"
                finding_type = "missing_concentration" if is_missing else "non_numeric_concentration"
                message = f"{ion} 值缺失，不能作为有限浓度评估。" if is_missing else f"{ion} 值不是数值；未进行转换或修正。"
                add("concentration_value", severity, raw_value, "finite numeric concentration", {"unit": raw_units.get(ion)}, message, sample_id, ion, finding_type)
                if ion in REQUIRED_TDS_IONS:
                    add("required_ion_presence", "not_assessable", raw_value, "finite numeric value", {"unit": raw_units.get(ion)}, f"必需离子 {ion} 缺失或不是有效数值。", sample_id, ion, f"required_ion_{finding_type}")
                continue
            if ion in REQUIRED_TDS_IONS and number < 0:
                add("required_ion_presence", "not_assessable", number, ">= 0 mg/L", {"unit": raw_units.get(ion)}, f"必需离子 {ion} 为负值，不能用于理论离子总量检查。", sample_id, ion, "required_ion_negative")
            unit = raw_units.get(ion)
            converted, conversion = mg_l_at(pos, ion)
            if unit is None or converted is None:
                add("unit_assessment", "not_assessable", raw_value, "convertible to mg/L", conversion, f"{ion} 单位缺失或无法转换，未假设单位。", sample_id, ion, "unit_missing_or_unconvertible")
                continue
            if converted < 0:
                add("concentration_value", "error", converted, ">= 0 mg/L", conversion, f"{ion} 浓度为负值；未自动修改。", sample_id, ion, "negative_concentration")

    # pH physical/operational bounds.
    for pos, sample_id in enumerate(sample_ids):
        raw = raw_at(pos, _PH)
        ph = _number(raw)
        if ph is None:
            add("ph_range", "not_assessable", raw, [cfg.ph_error_low, cfg.ph_error_high], {"raw_value": _json_value(raw)}, "pH 缺失或无效，无法检查范围。", sample_id, _PH, "missing_or_invalid_ph")
        elif ph < cfg.ph_error_low or ph > cfg.ph_error_high:
            add("ph_range", "error", ph, [cfg.ph_error_low, cfg.ph_error_high], {"value": ph}, "pH 超出配置的物理范围；请核对原始记录和测量条件。", sample_id, _PH, "ph_out_of_bounds")
        elif ph < cfg.ph_warning_low or ph > cfg.ph_warning_high:
            add("ph_range", "warning", ph, [cfg.ph_warning_low, cfg.ph_warning_high], {"value": ph}, "pH 位于需复核的筛查范围之外。", sample_id, _PH, "ph_screening_range")

    # TDS / ionic sum. All ions are converted through the Stage 1 unit API.
    tds_unit = raw_units.get(_TDS)
    for pos, sample_id in enumerate(sample_ids):
        tds_raw = raw_at(pos, _TDS)
        tds_value = _number(tds_raw)
        tds_mg_l = None
        tds_conversion_error = None
        if tds_value is not None and tds_unit is not None:
            try:
                tds_mg_l = float(convert(tds_value, tds_unit, UNIT_MG_L))
            except Exception as exc:
                tds_conversion_error = str(exc)
        ion_values: dict[str, Any] = {}
        missing: list[str] = []
        for ion in REQUIRED_TDS_IONS:
            converted, item = mg_l_at(pos, ion)
            ion_values[ion] = item
            if converted is None or converted < 0:
                missing.append(ion)
            else:
                ion_values[ion]["converted"] = converted
        if missing:
            add("tds_ion_sum", "not_assessable", None, [cfg.tds_ratio_low, cfg.tds_ratio_high], {"ions": ion_values, "missing_or_invalid_ions": missing}, f"缺少或无法转换离子 {', '.join(missing)}；TDS_calc 无法评估。", sample_id, _TDS, "tds_calc_not_assessable")
            continue
        if tds_mg_l is None or tds_mg_l < 0:
            add("tds_ion_sum", "not_assessable", tds_raw, [cfg.tds_ratio_low, cfg.tds_ratio_high], {"tds_unit": tds_unit, "conversion_error": tds_conversion_error}, "TDS 实测值缺失、无效或不能转换为 mg/L。", sample_id, _TDS, "tds_measurement_not_assessable")
            continue
        tds_calc = sum(ion_values[ion]["converted"] for ion in REQUIRED_TDS_IONS if ion != "HCO3") + HCO3_TDS_COEFFICIENT * ion_values["HCO3"]["converted"]
        if not math.isfinite(tds_calc) or tds_calc == 0:
            add("tds_ion_sum", "not_assessable", tds_calc, [cfg.tds_ratio_low, cfg.tds_ratio_high], {"ions": ion_values, "formula": f"Na+K+Ca+Mg+Cl+SO4+NO3+F+{HCO3_TDS_COEFFICIENT}*HCO3"}, "TDS_calc 为零或无效，无法计算 TDS 比值。", sample_id, _TDS, "tds_calc_zero_or_invalid")
            continue
        ratio = tds_mg_l / tds_calc
        evidence = {
            "ions": ion_values,
            "tds_measured_raw": _json_value(tds_raw),
            "tds_measured_unit": tds_unit,
            "tds_measured_mg_L": tds_mg_l,
            "formula": f"TDS_calc = Na + K + Ca + Mg + Cl + SO4 + NO3 + F + {HCO3_TDS_COEFFICIENT}*HCO3",
            "tds_calc_mg_L": tds_calc,
            "tds_ratio": ratio,
        }
        if ratio < cfg.tds_ratio_low or ratio > cfg.tds_ratio_high:
            add("tds_ion_sum", "warning", ratio, [cfg.tds_ratio_low, cfg.tds_ratio_high], evidence, "TDS 实测值与理论离子总量比值超出参考区间；可能涉及漏测离子、测定方法/烘干温度差异、分析误差或水样组成差异，需核查，不直接判为错误。", sample_id, _TDS, "tds_ratio_outside_reference")

    # TDS / EC screening band: outside reference but within warning guard band is info.
    for pos, sample_id in enumerate(sample_ids):
        tds_raw, ec_raw = raw_at(pos, _TDS), raw_at(pos, _EC)
        tds_value, ec_value = _number(tds_raw), _number(ec_raw)
        tds_unit, ec_unit = raw_units.get(_TDS), raw_units.get(_EC)
        tds_mg_l = None
        if tds_value is not None and tds_unit is not None:
            try:
                tds_mg_l = float(convert(tds_value, tds_unit, UNIT_MG_L))
            except Exception:
                pass
        ec_us_cm = _ec_to_us_cm(ec_value, ec_unit)
        evidence = {
            "tds_raw": _json_value(tds_raw), "tds_unit": tds_unit, "tds_mg_L": tds_mg_l,
            "ec_raw": _json_value(ec_raw), "ec_unit": ec_unit, "ec_uS_cm": ec_us_cm,
        }
        if tds_mg_l is None or tds_mg_l < 0 or ec_us_cm is None or ec_us_cm <= 0:
            reason = "TDS 缺失/无效/单位不可转换" if tds_mg_l is None else "EC 缺失、为零、无效或单位不可转换"
            add("tds_ec_ratio", "not_assessable", None, [cfg.tds_ec_reference_low, cfg.tds_ec_reference_high], {**evidence, "reason": reason}, reason + "，无法评估 TDS/EC。", sample_id, _EC, "tds_ec_not_assessable")
            continue
        ratio = tds_mg_l / ec_us_cm
        evidence["tds_ec_ratio"] = ratio
        threshold = {
            "reference": [cfg.tds_ec_reference_low, cfg.tds_ec_reference_high],
            "warning_below": cfg.tds_ec_warning_low,
            "warning_above": cfg.tds_ec_warning_high,
        }
        if ratio < cfg.tds_ec_warning_low or ratio > cfg.tds_ec_warning_high:
            add("tds_ec_ratio", "warning", ratio, threshold, evidence, "TDS/EC 超出配置的提示边界；该比值仅作筛查，需结合测量方法和水样组成核查。", sample_id, _EC, "tds_ec_outside_warning_band")
        elif ratio < cfg.tds_ec_reference_low or ratio > cfg.tds_ec_reference_high:
            add("tds_ec_ratio", "info", ratio, threshold, evidence, "TDS/EC 位于参考区间之外但未超出提示边界。", sample_id, _EC, "tds_ec_outside_reference_only")

    # The cation sum is read only from the existing verified calculation result.
    cbe_frame = cbe_result.cbe if isinstance(cbe_result, VerifiedCBEResult) else None
    for pos, sample_id in enumerate(sample_ids):
        cbe_sample_id = data.index[pos]
        if cbe_frame is None or cbe_sample_id not in cbe_frame.index or "status" not in cbe_frame.columns:
            add("cbe_status", "not_assessable", None, None, {"reason": "verified CBE result unavailable"}, "没有对应的正式验证 CBE 结果；QC 不自行计算 CBE。", sample_id, "cbe_status", "verified_cbe_unavailable")
        else:
            cbe_row = cbe_frame.loc[cbe_sample_id]
            if isinstance(cbe_row, pd.DataFrame):
                add("cbe_status", "not_assessable", None, None, {"reason": "duplicate sample in verified CBE result"}, "验证 CBE 结果中样品编号不唯一，无法选择结果。", sample_id, "cbe_status", "verified_cbe_sample_ambiguous")
            else:
                cbe_status = cbe_row.get("status")
                cbe_pct = _number(cbe_row.get("cbe_pct"))
                cbe_thresholds = cbe_frame.attrs.get("cbe_thresholds")
                cbe_evidence = {
                    "cbe_status": cbe_status,
                    "cbe_pct": cbe_pct,
                    "sum_cation_meq_L": _number(cbe_row.get("sum_cation")),
                    "sum_anion_meq_L": _number(cbe_row.get("sum_anion")),
                    "status_detail": cbe_row.get("status_detail"),
                    "thresholds": cbe_thresholds,
                }
                if cbe_status == STATUS_WARNING:
                    add("cbe_status", "warning", cbe_pct, cbe_thresholds, cbe_evidence, "现有正式 CBE 结果为警告状态；QC 仅转述已有结果，不重新计算。", sample_id, "cbe_pct", "verified_cbe_warning")
                elif cbe_status == STATUS_FAIL:
                    add("cbe_status", "error", cbe_pct, cbe_thresholds, cbe_evidence, "现有正式 CBE 结果为不合格状态；QC 仅转述已有结果，不重新计算。", sample_id, "cbe_pct", "verified_cbe_fail")
                elif cbe_status == STATUS_NOT_COMPUTABLE:
                    add("cbe_status", "not_assessable", cbe_pct, cbe_thresholds, cbe_evidence, "现有正式 CBE 结果不可计算；QC 不重算或填补缺失值。", sample_id, "cbe_pct", "verified_cbe_not_computable")
                elif cbe_status != STATUS_PASS:
                    add("cbe_status", "not_assessable", cbe_status, None, cbe_evidence, "现有正式 CBE 结果状态无法识别。", sample_id, "cbe_status", "verified_cbe_status_unrecognized")

        ec_raw = raw_at(pos, _EC)
        ec_value = _number(ec_raw)
        ec_unit = raw_units.get(_EC)
        ec_us_cm = _ec_to_us_cm(ec_value, ec_unit)
        cation_sum = None
        if cbe_frame is not None and cbe_sample_id in cbe_frame.index and _CBE_SUM_CATION in cbe_frame.columns:
            cation_sum = _number(cbe_frame.loc[cbe_sample_id, _CBE_SUM_CATION])
        evidence = {"ec_raw": _json_value(ec_raw), "ec_unit": ec_unit, "ec_uS_cm": ec_us_cm, "sum_cation_meq_L_from_verified_cbe": cation_sum}
        if ec_us_cm is None or ec_us_cm <= 0:
            add("ec_cation_ratio", "not_assessable", None, [cfg.ec_cation_ratio_low, cfg.ec_cation_ratio_high], evidence, "EC 缺失、为零、无效或单位不可转换，无法评估阳离子当量关系。", sample_id, _EC, "ec_invalid")
            continue
        if cation_sum is None or cation_sum < 0:
            add("ec_cation_ratio", "not_assessable", None, [cfg.ec_cation_ratio_low, cfg.ec_cation_ratio_high], evidence, "现有 VerifiedCBEResult 缺少该样品阳离子当量总和，无法评估。", sample_id, _CBE_SUM_CATION, "verified_cation_sum_unavailable")
            continue
        ratio = 100.0 * cation_sum / ec_us_cm
        evidence["ec_cation_ratio"] = ratio
        if ratio < cfg.ec_cation_ratio_low or ratio > cfg.ec_cation_ratio_high:
            severity = "info" if ec_us_cm > cfg.ec_high_info_threshold else "warning"
            message = "EC 高于配置阈值，本项仅作信息提示。" if severity == "info" else "EC 与现有 CBE 阳离子当量总和的比值超出参考区间，需核查测量和输入。"
            add("ec_cation_ratio", severity, ratio, [cfg.ec_cation_ratio_low, cfg.ec_cation_ratio_high], evidence, message, sample_id, _EC, "ec_cation_ratio_outside_reference")

    # Robust outlier screening is independent for each ion and water type.
    group_positions: dict[str, list[int]] = {}
    for pos, sample_id in enumerate(sample_ids):
        water_type = water_types.get(data.index[pos], water_types.get(sample_id))
        if water_type is not None and str(water_type).strip():
            group_positions.setdefault(str(water_type), []).append(pos)
        else:
            add("mad_outlier", "not_assessable", None, cfg.mad_min_samples, {"reason": "water type missing"}, "未提供水体类型分组，不能混合进行统计离群检查。", sample_id, "water_type", "water_type_missing")
    for water_type, positions in sorted(group_positions.items()):
        for ion in ION_FIELDS:
            if ion not in selected:
                add("mad_outlier", "not_assessable", None, cfg.mad_min_samples, {"water_type": water_type, "sample_count": len(positions), "reason": "ion column absent"}, f"{water_type} 缺少 {ion} 列，不能进行该离子 MAD 检查。", None, ion, f"mad_ion_column_missing:{water_type}")
                continue
            observations = []
            for pos in positions:
                value, _ = mg_l_at(pos, ion)
                if value is not None and value >= 0:
                    observations.append((pos, sample_ids[pos], value))
            if len(observations) < cfg.mad_min_samples:
                add("mad_outlier", "not_assessable", len(observations), cfg.mad_min_samples, {"water_type": water_type, "sample_count": len(positions), "valid_observation_count": len(observations)}, f"{water_type} 的 {ion} 有效样本数少于 {cfg.mad_min_samples}，不进行统计离群判定。", None, ion, f"mad_insufficient_samples:{water_type}")
                continue
            values = np.asarray([item[2] for item in observations], dtype="float64")
            median = float(np.median(values))
            mad = float(np.median(np.abs(values - median)))
            if mad == 0 or not math.isfinite(mad):
                add("mad_outlier", "not_assessable", mad, f"> 0; |z| threshold {cfg.mad_z_threshold}", {"water_type": water_type, "sample_count": len(positions), "valid_observation_count": len(observations), "median": median, "MAD": mad}, f"{water_type} 的 {ion} MAD 为零或无效，稳健 z 分数无法评估。", None, ion, f"mad_zero_or_invalid:{water_type}")
                continue
            for _, sample_id, value in observations:
                z_score = MAD_ROBUST_Z_COEFFICIENT * (value - median) / mad
                if abs(z_score) > cfg.mad_z_threshold:
                    add("mad_outlier", "info", z_score, cfg.mad_z_threshold, {"water_type": water_type, "sample_count": len(positions), "valid_observation_count": len(observations), "median": median, "MAD": mad, "z_score": z_score, "value_mg_L": value}, f"{ion} 离群提示，非错误。该统计提示不自动删除或修正样品。", sample_id, ion, "mad_statistical_outlier")

    # B1: report BDL treatment state from the immutable cleaning result.
    if cleaning_result is None or not hasattr(cleaning_result, "records"):
        add("bdl_handling", "not_assessable", None, None, {"reason": "CleaningResult not provided"}, "未提供有效 CleaningResult，无法检查 BDL 原文和处理状态。", None, "cleaning_result", "cleaning_result_unavailable")
    else:
        from core.cleaning import detect_bdl

        cleaning_records = tuple(getattr(cleaning_result, "records", ()) or ())
        for record in cleaning_records:
            raw_text = getattr(record, "raw_text", "")
            detection = detect_bdl(raw_text)
            is_bdl = bool(getattr(record, "is_bdl", False) or detection.is_bdl)
            issue_type = getattr(record, "issue_type", None)
            unknown_limit = detection.token_type == "unknown_limit"
            unresolved_detections = tuple(
                item for item in getattr(detection_report, "items", ())
                if getattr(item, "error_type", "") == "UNPARSEABLE_BDL"
                and getattr(item, "sample_id", None) == getattr(record, "sample_id", None)
                and getattr(item, "ion", None) == getattr(record, "ion", None)
                and getattr(record, "trace_id", None) in tuple(getattr(item, "conflicting_trace_ids", ()) or ())
                and not getattr(item, "resolved", False)
            )
            resolved_detections = tuple(
                item for item in getattr(detection_report, "items", ())
                if getattr(item, "error_type", "") == "UNPARSEABLE_BDL"
                and getattr(item, "sample_id", None) == getattr(record, "sample_id", None)
                and getattr(item, "ion", None) == getattr(record, "ion", None)
                and getattr(record, "trace_id", None) in tuple(getattr(item, "conflicting_trace_ids", ()) or ())
                and getattr(item, "resolved", False)
            )
            if not (is_bdl or issue_type == "UNPARSEABLE_BDL"):
                continue
            has_explicit_resolution = bool(resolved_detections) and not unresolved_detections
            requires_confirmation = bool(unresolved_detections) or (
                bool(unknown_limit or getattr(record, "requires_confirmation", False) or issue_type == "UNPARSEABLE_BDL")
                and not has_explicit_resolution
            )
            if requires_confirmation:
                severity, status, finding_type = "error", "unresolved", "bdl_requires_confirmation"
                message = "BDL 处理仍需人工确认；保留原文，不推测检出限或生成替代值。"
            elif has_explicit_resolution:
                severity, status, finding_type = "info", "confirmed", "bdl_confirmed_in_detection_report"
                message = "BDL 对应确认事件已解决；QC 仅记录状态，不修改清洗结果。"
            else:
                severity, status, finding_type = "info", "detected", "bdl_replacement_recorded"
                message = "存在已记录处理值的 BDL；QC 不重新判断替代方法是否适当。"
            record_trace_id = getattr(record, "trace_id", None)
            related_trace_ids = (str(record_trace_id),) if record_trace_id else ()
            add(
                "bdl_handling", severity, raw_text,
                {"known_limit": detection.detection_limit, "confirmation_required": True},
                {
                    "raw_text": raw_text,
                    "token_type": detection.token_type,
                    "detection_limit": getattr(record, "detection_limit", detection.detection_limit),
                    "analysis_value": _json_value(getattr(record, "analysis_value", None)),
                    "bdl_replacement_value": _json_value(getattr(record, "bdl_replacement_value", None)),
                    "is_bdl_replacement": bool(getattr(record, "is_bdl_replacement", False)),
                    "bdl_method": getattr(record, "bdl_method", None),
                    "value_type": getattr(record, "value_type", None),
                    "issue_type": issue_type,
                    "requires_confirmation_in_cleaning_result": bool(getattr(record, "requires_confirmation", False)),
                    "unknown_limit": unknown_limit,
                    "related_detection_events": [item.to_dict() for item in unresolved_detections + resolved_detections],
                }, message, getattr(record, "sample_id", None), str(getattr(record, "ion", "unknown")),
                finding_type, trace_ids=related_trace_ids, status=status,
                blocking=requires_confirmation, requires_confirmation=requires_confirmation,
            )

    # B2: read duplicate events from the existing trace and detection objects.
    missing = []
    if trace_table is None or not all(hasattr(trace_table, name) for name in ("duplicates", "resolutions")):
        missing.append("TraceTable")
    if detection_report is None or not hasattr(detection_report, "items"):
        missing.append("DetectionReport")
    if missing:
        add("duplicate_resolution", "not_assessable", None, "both reports supplied", {"missing_inputs": missing}, f"缺少 {', '.join(missing)}，无法核对重复样品的来源和处理状态。", None, "duplicate_reports", "duplicate_inputs_unavailable")
    else:
        duplicate_groups = tuple(getattr(trace_table, "duplicates", ()) or ())
        detection_items = tuple(getattr(detection_report, "items", ()) or ())
        seen_duplicate_events: set[tuple] = set()
        for duplicate in duplicate_groups:
            sample = str(getattr(duplicate, "sample_id", ""))
            ion = str(getattr(duplicate, "ion", ""))
            sheet = str(getattr(duplicate, "sheet", ""))
            conflict_ids = tuple(getattr(duplicate, "conflicting_trace_ids", ()) or ())
            conflict_cells = tuple(getattr(duplicate, "conflicting_cells", ()) or ())
            matching_items = tuple(
                item for item in detection_items
                if str(getattr(item, "error_type", "")).startswith("DUPLICATE_SAMPLE_")
                and str(getattr(item, "sample_id", "")) == sample
                and str(getattr(item, "ion", "")) == ion
                and (not getattr(item, "sheet", None) or str(item.sheet) == sheet)
                and (not getattr(item, "conflicting_trace_ids", ()) or set(conflict_ids) & set(item.conflicting_trace_ids))
            )
            table_resolved = any(
                str(getattr(item, "sample_id", "")) == sample and str(getattr(item, "ion", "")) == ion
                for item in (getattr(trace_table, "resolutions", ()) or ())
            )
            report_resolved = bool(matching_items) and all(bool(getattr(item, "resolved", False)) for item in matching_items)
            key = (sample, ion, sheet, conflict_ids)
            seen_duplicate_events.add(key)
            linked = tuple(dict.fromkeys((*conflict_ids, *(trace_id for item in matching_items for trace_id in (getattr(item, "conflicting_trace_ids", ()) or ())))))
            if not matching_items:
                if table_resolved:
                    severity, status = "not_assessable", "not_assessable"
                    requires_confirmation, blocking = False, False
                    message = "追溯表中的重复组已有选择，但 DetectionReport 中缺少可关联事件。"
                else:
                    severity, status = "error", "unresolved"
                    requires_confirmation, blocking = True, True
                    message = "追溯表发现尚未选择来源记录的重复组；DetectionReport 中也没有可关联事件。"
            elif table_resolved and report_resolved:
                severity, status = "info", "confirmed"
                requires_confirmation, blocking = False, False
                message = "重复组已有追溯选择及对应确认记录；QC 不修改该处理状态。"
            else:
                severity, status = "error", "unresolved"
                requires_confirmation, blocking = True, True
                message = "重复样品组尚未在追溯选择和确认报告两侧均完成处理。"
            add(
                "duplicate_resolution", severity, len(conflict_ids), "one explicitly selected source record",
                {"sheet": sheet, "ion": ion, "conflicting_cells": conflict_cells, "conflicting_trace_ids": conflict_ids, "trace_table_resolved": table_resolved, "detection_report_events": [item.to_dict() for item in matching_items], "detection_report_resolved": report_resolved},
                message, sample, f"{ion}@{sheet}", "duplicate_group_status", trace_ids=linked,
                status=status, blocking=blocking, requires_confirmation=requires_confirmation,
            )
        for item in detection_items:
            if not str(getattr(item, "error_type", "")).startswith("DUPLICATE_SAMPLE_"):
                continue
            sample = str(getattr(item, "sample_id", "") or "")
            ion = str(getattr(item, "ion", "") or "")
            sheet = str(getattr(item, "sheet", "") or "")
            linked = tuple(getattr(item, "conflicting_trace_ids", ()) or ())
            if any(
                sample == key[0]
                and ion == key[1]
                and (not sheet or sheet == key[2])
                and (not linked or bool(set(linked) & set(key[3])))
                for key in seen_duplicate_events
            ):
                continue
            resolved = bool(getattr(item, "resolved", False))
            status = "confirmed" if resolved else "unresolved"
            add(
                "duplicate_resolution", "not_assessable" if resolved else "error", None,
                "duplicate group present in TraceTable", {"detection_event": item.to_dict(), "trace_table_group_found": False},
                "DetectionReport 有重复事件，但 TraceTable 中没有匹配的原始重复组。", sample or None,
                f"{ion}@{sheet}" if ion or sheet else "duplicate_event", "duplicate_trace_group_missing",
                trace_ids=linked, status=status, blocking=not resolved,
                requires_confirmation=not resolved,
            )

    # B3: verify cell-level provenance without substituting DataFrame positions.
    if trace_table is None or not hasattr(trace_table, "records"):
        add("trace_completeness", "not_assessable", None, "TraceTable supplied", {"reason": "TraceTable unavailable"}, "未提供有效 TraceTable，无法验证原始 Excel 单元格追溯。", None, "trace_table", "trace_table_unavailable")
    else:
        table_file_sha = getattr(trace_table, "file_sha256", None)
        if table_file_sha and str(table_file_sha).lower() != input_sha:
            add("trace_completeness", "error", table_file_sha, input_sha, {"trace_table_file_sha256": table_file_sha, "input_file_sha256": input_sha}, "TraceTable 来源文件哈希与 QC 输入文件哈希不一致。", None, "source_file", "trace_source_hash_mismatch", blocking=True, requires_confirmation=True)
        cleaning_by_trace = {
            str(getattr(record, "trace_id", "")): record
            for record in (getattr(cleaning_result, "records", ()) or ())
            if getattr(record, "trace_id", None)
        }
        trace_fields = tuple(field for field in selected if field in ION_FIELDS)
        cleaning_trace_gaps = []
        for pos, sample_id in enumerate(sample_ids):
            for field_name in trace_fields:
                matches = tuple(
                    record for record in trace_records
                    if str(getattr(record, "sample_id", "")) == str(sample_id)
                    and str(getattr(record, "ion", "")) == field_name
                )
                if not matches:
                    add("trace_completeness", "error", None, "one original cell trace", {"input_value": _json_value(raw_at(pos, field_name)), "reason": "no matching CellTrace"}, f"样品 {sample_id} 的 {field_name} 没有对应的原始单元格追溯记录。", sample_id, field_name, "trace_record_missing", blocking=True, requires_confirmation=True)
                    continue
                if len(matches) != 1:
                    ids = tuple(str(getattr(item, "trace_id", "")) for item in matches if getattr(item, "trace_id", None))
                    add("trace_completeness", "not_assessable", len(matches), 1, {"trace_ids": ids, "reason": "multiple matching CellTrace records"}, f"样品 {sample_id} 的 {field_name} 对应多个追溯单元格，无法唯一关联。", sample_id, field_name, "trace_record_ambiguous", trace_ids=ids, blocking=True, requires_confirmation=True)
                    continue
                record = matches[0]
                trace_id = str(getattr(record, "trace_id", "") or "")
                cleaning_link = cleaning_by_trace.get(trace_id)
                missing_metadata = [
                    name for name in ("sheet", "cell_address", "raw_text", "excel_row", "excel_column")
                    if getattr(record, name, None) in (None, "")
                ]
                trace_file_prefix = trace_id.split(":", 1)[0] if ":" in trace_id else None
                prefix_mismatch = bool(trace_file_prefix and not input_sha.startswith(trace_file_prefix.lower()))
                if missing_metadata or prefix_mismatch:
                    add("trace_completeness", "error", missing_metadata, "complete source cell metadata", {"trace_id": trace_id, "sheet": getattr(record, "sheet", None), "excel_row": getattr(record, "excel_row", None), "excel_column": getattr(record, "excel_column", None), "cell_address": getattr(record, "cell_address", None), "raw_text": getattr(record, "raw_text", None), "file_sha256_prefix": trace_file_prefix, "input_file_sha256": input_sha, "missing_metadata": missing_metadata, "prefix_mismatch": prefix_mismatch}, f"样品 {sample_id} 的 {field_name} 追溯信息不完整或来源文件标识不匹配。", sample_id, field_name, "trace_record_incomplete", trace_ids=(trace_id,) if trace_id else (), blocking=True, requires_confirmation=True)
                elif cleaning_link is None:
                    reason = "CleaningResult unavailable" if cleaning_result is None else "no CleaningRecord with matching trace_id"
                    gap = {
                        "sample_id": sample_id,
                        "field": field_name,
                        "trace_id": trace_id,
                        "source_cell": f"{record.sheet}!{record.cell_address}",
                        "raw_text": record.raw_text,
                    }
                    if cleaning_result is None and not report_cleaning_record_details:
                        cleaning_trace_gaps.append(gap)
                    else:
                        add("trace_completeness", "not_assessable", trace_id, "CleaningRecord linked by trace_id", {**gap, "cleaning_record_available": False, "reason": reason}, f"样品 {sample_id} 的 {field_name} 有原始单元格追溯，但清洗处理追溯未提供或未能匹配。", sample_id, field_name, "cleaning_record_missing", trace_ids=(trace_id,))
        if cleaning_result is None and trace_fields and not report_cleaning_record_details:
            expected_trace_links = len(sample_ids) * len(trace_fields)
            available_trace_links = sum(
                any(
                    str(getattr(record, "sample_id", "")) == str(sample_id)
                    and str(getattr(record, "ion", "")) == field_name
                    for record in trace_records
                )
                for sample_id in sample_ids
                for field_name in trace_fields
            )
            add(
                "trace_completeness",
                "not_assessable",
                len(cleaning_trace_gaps),
                0,
                {
                    "reason": "CleaningResult unavailable",
                    "missing_cleaning_record_count": len(cleaning_trace_gaps),
                    "expected_trace_link_count": expected_trace_links,
                    "available_trace_link_count": available_trace_links,
                    "missing_cleaning_records": cleaning_trace_gaps,
                },
                "未提供 CleaningResult，无法检查离子追溯记录对应的清洗处理记录。",
                None,
                "cleaning_result",
                "cleaning_records_unavailable",
                trace_ids=tuple(item["trace_id"] for item in cleaning_trace_gaps),
            )

    # B4/B5: inspect the existing pairing report; never parse or evaluate formulas here.
    if pairing_report is None or not all(hasattr(pairing_report, name) for name in ("issues", "formula_flags", "differences", "confirmations")):
        add("formula_pairing_integrity", "not_assessable", None, "PairingReport supplied", {"reason": "PairingReport unavailable"}, "未提供 PairingReport，无法评估公式和原始/修正配对异常。", None, "pairing_report", "pairing_report_unavailable")
        add("raw_corrected_difference", "not_assessable", None, "PairingReport supplied", {"reason": "PairingReport unavailable"}, "未提供 PairingReport，无法比较原始数据与修正数据。", None, "pairing_report", "pairing_report_unavailable")
    else:
        pair_issues = tuple(getattr(pairing_report, "issues", ()) or ())
        confirmations = tuple(getattr(pairing_report, "confirmations", ()) or ())
        issues_by_location: dict[tuple, list] = {}
        for issue in pair_issues:
            key = (getattr(issue, "sheet", None), getattr(issue, "sample_id", None), getattr(issue, "ion", None))
            issues_by_location.setdefault(key, []).append(issue)
            issue_ids = tuple(getattr(issue, "trace_ids", ()) or ())
            issue_confirmed = any(getattr(confirmation, "issue_id", None) == getattr(issue, "issue_id", None) for confirmation in confirmations)
            issue_pending = bool(getattr(issue, "requires_confirmation", False) and not issue_confirmed)
            status = "unresolved" if issue_pending else "confirmed" if issue_confirmed else "detected"
            add(
                "formula_pairing_integrity", "error" if issue_pending else "info",
                getattr(issue, "code", None), "formula reference and pairing are reviewable",
                {"issue": issue.to_dict(), "confirmation": [item.to_dict() for item in confirmations if getattr(item, "issue_id", None) == getattr(issue, "issue_id", None)]},
                getattr(issue, "message", "配对报告记录了一项公式或配对问题。"), getattr(issue, "sample_id", None),
                f"{getattr(issue, 'ion', None) or 'formula'}@{getattr(issue, 'sheet', None) or 'unknown'}",
                str(getattr(issue, "code", "pairing_issue")), trace_ids=issue_ids, status=status,
                blocking=issue_pending, requires_confirmation=issue_pending,
            )

        for unknown_column in tuple(getattr(pairing_report, "unrecognized_columns", ()) or ()):
            add(
                "formula_pairing_integrity", "not_assessable", unknown_column,
                "column mapping is known", {"unrecognized_column": unknown_column},
                "配对报告存在无法识别的列，不能据此判断其原始/修正数据含义。", None,
                "unrecognized_column", "pairing_column_unrecognized",
            )

        flags = tuple(getattr(pairing_report, "formula_flags", ()) or ())
        issue_locations = {
            (getattr(issue, "sheet", None), cell)
            for issue in pair_issues for cell in (getattr(issue, "cells", ()) or ())
        }
        for flag in flags:
            bad_status = getattr(flag, "status", None) != "parsed"
            missing_cache = getattr(flag, "cached_value", None) is None
            location = (getattr(flag, "sheet", None), getattr(flag, "cell", None))
            if not (bad_status or missing_cache) or (bad_status and location in issue_locations):
                continue
            linked = tuple(
                str(record.trace_id) for record in trace_records
                if getattr(record, "sheet", None) == location[0] and getattr(record, "cell_address", None) == location[1]
            )
            status_text = getattr(flag, "status", "unknown")
            issue_type = "formula_parse_or_reference_issue" if bad_status else "formula_cached_value_missing"
            add("formula_pairing_integrity", "error", status_text if bad_status else None, "parsed formula with available cache", {"formula_flag": flag.to_dict(), "cached_value_missing": missing_cache}, f"公式 {location[0]}!{location[1]} 未能可靠解析或缺少缓存值。", None, f"formula@{location[0]}!{location[1]}", issue_type, trace_ids=linked, blocking=True, requires_confirmation=True)

        differences = tuple(getattr(pairing_report, "differences", ()) or ())
        if not differences:
            add("raw_corrected_difference", "not_assessable", None, "at least one unique raw/corrected pair", {"reason": "no comparable DifferenceRow"}, "PairingReport 中没有可比较的原始/修正数据配对。", None, "raw_corrected_pair", "no_difference_rows")
        for row in differences:
            raw_value = _number(getattr(row, "raw_value", None))
            corrected_value = _number(getattr(row, "corrected_value", None))
            raw_trace_id = getattr(row, "raw_trace_id", None)
            corrected_trace_id = getattr(row, "corrected_trace_id", None)
            linked = tuple(value for value in (raw_trace_id, corrected_trace_id) if value)
            pair_field = f"{getattr(row, 'ion', 'unknown')}@{getattr(row, 'raw_sheet', 'raw')}->{getattr(row, 'corrected_sheet', 'corrected')}"
            if raw_value is None or corrected_value is None:
                add("raw_corrected_difference", "not_assessable", None, "unique finite numeric pair", {"sample_id": getattr(row, "sample_id", None), "ion": getattr(row, "ion", None), "raw_value": _json_value(getattr(row, "raw_value", None)), "corrected_value": _json_value(getattr(row, "corrected_value", None)), "pairing_status": getattr(row, "status", None), "raw_trace_id": raw_trace_id, "corrected_trace_id": corrected_trace_id}, "原始/修正值缺失、非数值或配对状态不唯一，未计算差异。", getattr(row, "sample_id", None), pair_field, "raw_corrected_pair_not_assessable", trace_ids=linked)
                continue
            difference = corrected_value - raw_value
            relative_change = difference / abs(raw_value) if raw_value != 0 else None
            related_confirmation = tuple(
                confirmation for confirmation in confirmations
                if corrected_trace_id in tuple(getattr(confirmation, "trace_ids", ()) or ())
            )
            changed = not math.isclose(raw_value, corrected_value, rel_tol=0.0, abs_tol=1e-12)
            requires_confirmation = changed and not related_confirmation
            status = "unresolved" if requires_confirmation else "confirmed" if related_confirmation else "detected"
            add(
                "raw_corrected_difference", "info", difference,
                {"difference": "corrected - raw", "relative_change": "difference / abs(raw); unavailable when raw is zero"},
                {"sample_id": getattr(row, "sample_id", None), "ion": getattr(row, "ion", None), "raw_value": raw_value, "corrected_value": corrected_value, "difference": difference, "relative_change": relative_change, "ratio": getattr(row, "ratio", None), "correction_basis": {"formula_multiplier": getattr(row, "formula_multiplier", None), "formula_multiplier_matches": getattr(row, "formula_multiplier_matches", None), "formula_source_matches_pair": getattr(row, "formula_source_matches_pair", None)}, "correction_confirmed": bool(related_confirmation), "confirmation_records": [item.to_dict() for item in related_confirmation], "raw_sheet": getattr(row, "raw_sheet", None), "raw_cell": getattr(row, "raw_cell", None), "raw_trace_id": raw_trace_id, "corrected_sheet": getattr(row, "corrected_sheet", None), "corrected_cell": getattr(row, "corrected_cell", None), "corrected_trace_id": corrected_trace_id},
                "已报告原始值与修正值差异；修正值不会覆盖原值或自动进入正式 CBE。" if not requires_confirmation else "原始值与修正值不同，且未找到覆盖该修正单元格的人工确认记录。",
                getattr(row, "sample_id", None), pair_field, "raw_corrected_values_differ" if changed else "raw_corrected_values_equal",
                trace_ids=linked, status=status, blocking=requires_confirmation,
                requires_confirmation=requires_confirmation,
            )

    configured_thresholds = asdict(cfg)
    rule_thresholds = {
        "sample_id_integrity": "non-empty and unique in the current input batch",
        "required_ion_presence": list(REQUIRED_TDS_IONS),
        "concentration_value": ">= 0 and finite numeric value",
        "unit_assessment": "convertible to mg/L or supported EC unit",
        "ph_range": {"error": [cfg.ph_error_low, cfg.ph_error_high], "warning_inner": [cfg.ph_warning_low, cfg.ph_warning_high]},
        "tds_ion_sum": {"ratio": [cfg.tds_ratio_low, cfg.tds_ratio_high], "hco3_coefficient": HCO3_TDS_COEFFICIENT},
        "tds_ec_ratio": {"reference": [cfg.tds_ec_reference_low, cfg.tds_ec_reference_high], "warning_outside": [cfg.tds_ec_warning_low, cfg.tds_ec_warning_high]},
        "ec_cation_ratio": {"reference": [cfg.ec_cation_ratio_low, cfg.ec_cation_ratio_high], "high_ec_info_above": cfg.ec_high_info_threshold},
        "cbe_status": "read existing VerifiedCBEResult status only",
        "mad_outlier": {"abs_z": cfg.mad_z_threshold, "minimum_samples": cfg.mad_min_samples, "robust_z_coefficient": MAD_ROBUST_Z_COEFFICIENT},
        "bdl_handling": "unknown limit or unresolved treatment requires review; no inferred limit",
        "duplicate_resolution": "explicit trace selection and matching DetectionReport resolution",
        "trace_completeness": "one source CellTrace with file, sheet, cell, sample, field and raw value",
        "formula_pairing_integrity": "existing PairingReport issues and formula flags",
        "raw_corrected_difference": "unique finite numeric pair; relative change unavailable when raw is zero",
    }
    return QualityReport(
        run_id=run_id,
        input_file_sha256=input_sha,
        findings=tuple(findings),
        thresholds=configured_thresholds,
        rule_catalog={
            rule_id: {
                "rule_id": rule_id,
                "rule_version": RULE_VERSION,
                "threshold": rule_thresholds.get(rule_id),
                **details,
            }
            for rule_id, details in RULE_DEFINITIONS.items()
        },
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        known_limitations=KNOWN_LIMITATIONS,
    )
