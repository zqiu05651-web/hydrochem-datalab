"""Read-only diagnostics derived from the frozen Stage 3A QualityReport."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from core.quality_control import QualityFinding, QualityReport
from core.quality_control_rules import RULE_VERSION

__all__ = [
    "DIAGNOSTIC_RULE_VERSION",
    "DiagnosticFinding",
    "DiagnosticReport",
    "run_diagnostics",
]

DIAGNOSTIC_RULE_VERSION = "1.0.0"
_SUPPORTED_QC_RULE_VERSIONS = {RULE_VERSION}

_DIAGNOSTIC_TYPES = {
    "sample_id_integrity": "sample_identifier_integrity",
    "required_ion_presence": "required_ion_presence",
    "concentration_value": "ion_concentration_value",
    "unit_assessment": "unit_assessment",
    "ph_range": "ph_range",
    "tds_ion_sum": "tds_ion_sum_consistency",
    "tds_ec_ratio": "tds_ec_ratio",
    "ec_cation_ratio": "ec_cation_ratio",
    "cbe_status": "cbe_status",
    "mad_outlier": "statistical_outlier",
    "bdl_handling": "bdl_handling_status",
    "duplicate_resolution": "duplicate_resolution_status",
    "trace_completeness": "trace_completeness",
    "formula_pairing_integrity": "formula_pairing_integrity",
    "raw_corrected_difference": "raw_corrected_difference",
}

_POSSIBLE_CAUSES = {
    "sample_id_integrity": (
        "样品编号可能漏录、重复录入或在表格整理时发生冲突；当前证据不能区分这些情况。",
    ),
    "required_ion_presence": (
        "离子可能未测定、未录入或列映射不完整；需要核对原始实验室报告。",
    ),
    "concentration_value": (
        "可能存在录入格式、符号或单位标注问题；当前证据不能确定正确值。",
    ),
    "unit_assessment": (
        "单位可能缺失、标注不一致或使用了当前不支持的写法；不得据此猜测单位。",
    ),
    "ph_range": (
        "可能与仪器校准、测量条件或录入有关；需要核对原始记录，不能由该范围筛查确定原因。",
    ),
    "tds_ion_sum": (
        "可能涉及漏测离子、测定方法、烘干温度、分析误差或水样组成差异；该 finding 不能区分原因。",
    ),
    "tds_ec_ratio": (
        "可能涉及测量方法、单位标注、分析误差或水样组成差异；该比值不证明数据错误。",
    ),
    "ec_cation_ratio": (
        "可能涉及 EC 测量条件、单位或现有阳离子当量结果；需要核对输入和方法。",
    ),
    "cbe_status": (
        "需核对参与计算的离子、单位和追溯来源；QC 只转述既有 CBE 结果。",
    ),
    "mad_outlier": (
        "可能是录入或单位差异，也可能反映组内样品差异；统计离群提示本身不认定为错误。",
    ),
    "bdl_handling": (
        "原始检出限信息可能不足，或 BDL 处理状态仍待人工核对；不推测检出限。",
    ),
    "duplicate_resolution": (
        "可能是重复录入，也可能是有意的平行样或重复测定；需核对样品编号及原始单元格。",
    ),
    "trace_completeness": (
        "来源关联信息可能缺失或不完整；这不单独证明测量值缺失或错误。",
    ),
    "formula_pairing_integrity": (
        "可能是公式写法不受支持、引用或配对关系不完整；需要核对源工作簿和修正依据。",
    ),
    "raw_corrected_difference": (
        "差异可能来自预期修正、录入或单位处理；当前证据不设显著性阈值，也不判定差异错误。",
    ),
}

_REVIEW_SUGGESTIONS = {
    "sample_id_integrity": ("核对原始表中的样品编号、行位置和样品台账。",),
    "required_ion_presence": ("核对实验室报告、字段映射和该离子的测定状态。",),
    "concentration_value": ("核对原始单元格文本、数值格式、单位和实验室报告。",),
    "unit_assessment": ("核对原始表头/单位行及实验室报告；确认前不要换算。",),
    "ph_range": ("核对原始记录、仪器校准记录和测量条件。",),
    "tds_ion_sum": ("核对公式列出的离子、单位、TDS 测定方法及原始记录。",),
    "tds_ec_ratio": ("核对 TDS、EC 的单位、测量方法及温度条件。",),
    "ec_cation_ratio": ("核对 EC 单位，并查看引用的已验证 CBE 阳离子当量证据。",),
    "cbe_status": ("通过正式验证结果及其 trace_ids 复核参与离子和单位。",),
    "mad_outlier": ("先核对水体类型分组、样品数、原始值和单位；不要删除或修正样品。",),
    "bdl_handling": ("核对原始 BDL 文本及可获得的实验室检出限记录；不要推测数值。",),
    "duplicate_resolution": ("核对重复组的来源单元格及样品台账，判断是否为平行样。",),
    "trace_completeness": ("使用 finding 的 trace_ids 和 evidence 核对原始文件、工作表及单元格。",),
    "formula_pairing_integrity": ("核对公式文本、来源单元格、配对记录和修正说明。",),
    "raw_corrected_difference": ("并列核对 raw/corrected 单元格、公式信息和已有确认记录。",),
}


@dataclass(frozen=True)
class DiagnosticFinding:
    """One explanation; recorded state does not assert a measurement error."""

    diagnostic_id: str
    diagnostic_type: str
    sample_id: Optional[str]
    field: str
    classification: str
    trigger_conditions: tuple[str, ...]
    observed_data: dict
    evidence: dict
    conclusion: str
    possible_causes: tuple[str, ...]
    cause_status: str
    review_suggestions: tuple[str, ...]
    confidence: str
    confidence_basis: str
    applicability_limits: tuple[str, ...]
    source_finding_ids: tuple[str, ...]
    trace_ids: tuple[str, ...]

    def to_dict(self) -> dict:
        payload = asdict(self)
        for key in ("trigger_conditions", "possible_causes", "review_suggestions", "applicability_limits", "source_finding_ids", "trace_ids"):
            payload[key] = list(payload[key])
        return payload

    @classmethod
    def from_dict(cls, payload: dict) -> "DiagnosticFinding":
        values = dict(payload)
        for key in ("trigger_conditions", "possible_causes", "review_suggestions", "applicability_limits", "source_finding_ids", "trace_ids"):
            values[key] = tuple(values.get(key, ()))
        return cls(**values)


@dataclass(frozen=True)
class DiagnosticReport:
    run_id: str
    source_quality_run_id: str
    input_file_sha256: str
    diagnostic_rule_version: str
    findings: tuple[DiagnosticFinding, ...]
    generated_at: str

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "source_quality_run_id": self.source_quality_run_id,
            "input_file_sha256": self.input_file_sha256,
            "diagnostic_rule_version": self.diagnostic_rule_version,
            "generated_at": self.generated_at,
            "findings": [finding.to_dict() for finding in self.findings],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "DiagnosticReport":
        return cls(
            run_id=str(payload["run_id"]),
            source_quality_run_id=str(payload["source_quality_run_id"]),
            input_file_sha256=str(payload["input_file_sha256"]),
            diagnostic_rule_version=str(payload["diagnostic_rule_version"]),
            findings=tuple(DiagnosticFinding.from_dict(item) for item in payload.get("findings", ())),
            generated_at=str(payload["generated_at"]),
        )


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def _stable_id(
    input_sha256: str,
    sample_id: Optional[str],
    field: str,
    diagnostic_type: str,
    source_finding_ids: tuple[str, ...],
    source_rule_versions: tuple[str, ...],
    trace_ids: tuple[str, ...],
) -> str:
    identity = {
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "input_file_sha256": input_sha256.lower(),
        "sample_id": sample_id,
        "field": field,
        "diagnostic_type": diagnostic_type,
        "source_finding_ids": sorted(source_finding_ids),
        "source_rule_versions": sorted(source_rule_versions),
        "trace_ids": sorted(trace_ids),
    }
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "dg-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _classification(finding: QualityFinding) -> str:
    if finding.severity == "not_assessable" or finding.status == "not_assessable":
        return "not_assessable"
    if (
        finding.rule_id == "bdl_handling"
        and finding.severity == "info"
        and finding.finding_type == "bdl_replacement_recorded"
    ):
        return "recorded_state"
    if finding.rule_id == "raw_corrected_difference":
        return "recorded_state"
    if finding.status in {"unresolved", "confirmed"}:
        return "recorded_state"
    return "rule_anomaly"


def _diagnose(finding: QualityFinding, input_sha256: str) -> DiagnosticFinding:
    source_id = str(finding.finding_id)
    supported = finding.rule_version in _SUPPORTED_QC_RULE_VERSIONS and finding.rule_id in _DIAGNOSTIC_TYPES
    diagnostic_type = _DIAGNOSTIC_TYPES.get(finding.rule_id, "unsupported_quality_finding") if supported else "unsupported_quality_finding"
    classification = _classification(finding) if supported else "not_assessable"
    is_recorded_bdl_replacement = (
        finding.rule_id == "bdl_handling"
        and finding.severity == "info"
        and finding.finding_type == "bdl_replacement_recorded"
        and classification == "recorded_state"
    )
    causes = (
        _POSSIBLE_CAUSES.get(finding.rule_id, ())
        if supported and classification in {"rule_anomaly", "recorded_state"} and not is_recorded_bdl_replacement
        else ()
    )
    reviews = _REVIEW_SUGGESTIONS.get(finding.rule_id, ()) if supported else ()
    if supported:
        if is_recorded_bdl_replacement:
            conclusion = f"已记录 BDL 处理方式：{finding.message} 这只说明替代行为已记录，不表示其已获确认。"
            reviews = ("核对已记录的 BDL 处理方式是否符合项目规则。",)
        elif finding.rule_id == "raw_corrected_difference":
            conclusion = f"上游报告记录了原始值与修正值差异：{finding.message} 差异本身不表示错误或显著性。"
        elif classification == "recorded_state":
            conclusion = f"上游记录状态为 {finding.status}：{finding.message} 该状态不等同于测量错误已证实。"
        else:
            conclusion = f"Stage 3A 规则 {finding.rule_id} 记录为 {finding.severity}：{finding.message}"
        confidence = "medium" if classification == "rule_anomaly" else "high" if classification == "recorded_state" else "not_assessable"
        confidence_basis = (
            "该置信程度只描述上游 finding 和规则触发信息是否明确，不表示异常原因已证实。"
            if classification != "not_assessable"
            else "上游 finding 明确标记为不可评估。"
        )
        limitations = (finding.basis, finding.applicability_limitations, "规则异常不是对水样真实可靠性或地质成因的认定。")
        trigger = (f"rule_id={finding.rule_id}", f"rule_version={finding.rule_version}", f"finding_type={finding.finding_type}", f"severity={finding.severity}", f"status={finding.status}")
        cause_status = (
            "hypothesis_requires_manual_review"
            if causes or is_recorded_bdl_replacement
            else "not_provided"
        )
    else:
        conclusion = (
            f"未支持的上游规则 {finding.rule_id!r} / 版本 {finding.rule_version!r}；"
            "保留源 finding，但无法按当前诊断规则解释。"
        )
        confidence = "not_assessable"
        confidence_basis = "当前 Stage 3B 诊断目录未声明该上游规则或版本。"
        limitations = ("源 finding 保留供审查；诊断模块没有为未知规则补造结论。",)
        trigger = ("unsupported_quality_rule_or_version",)
        cause_status = "not_provided"

    return DiagnosticFinding(
        diagnostic_id=_stable_id(
            input_sha256,
            finding.sample_id,
            finding.field,
            diagnostic_type,
            (source_id,),
            (finding.rule_version,),
            tuple(finding.trace_ids),
        ),
        diagnostic_type=diagnostic_type,
        sample_id=finding.sample_id,
        field=finding.field,
        classification=classification,
        trigger_conditions=trigger,
        observed_data={
            "observed_value": _json_safe(finding.observed_value),
            "threshold": _json_safe(finding.threshold),
            "severity": finding.severity,
            "source_status": finding.status,
            "finding_type": finding.finding_type,
            "rule_id": finding.rule_id,
            "rule_version": finding.rule_version,
        },
        evidence=_json_safe(finding.evidence),
        conclusion=conclusion,
        possible_causes=causes,
        cause_status=cause_status,
        review_suggestions=reviews,
        confidence=confidence,
        confidence_basis=confidence_basis,
        applicability_limits=tuple(value for value in limitations if value),
        source_finding_ids=(source_id,),
        trace_ids=tuple(finding.trace_ids),
    )


def _cooccurrence_diagnoses(
    findings: tuple[QualityFinding, ...], input_sha256: str
) -> tuple[DiagnosticFinding, ...]:
    grouped: dict[str, list[QualityFinding]] = {}
    for finding in findings:
        supported = (
            finding.rule_version in _SUPPORTED_QC_RULE_VERSIONS
            and finding.rule_id in _DIAGNOSTIC_TYPES
        )
        classification = _classification(finding) if supported else "not_assessable"
        if classification not in {"recorded_state", "rule_anomaly"}:
            continue
        if finding.sample_id is not None and str(finding.sample_id).strip():
            grouped.setdefault(str(finding.sample_id), []).append(finding)

    results = []
    for sample_id, items in sorted(grouped.items()):
        distinct = {(item.rule_id, item.field) for item in items}
        if len(distinct) < 2:
            continue
        source_ids = tuple(sorted({str(item.finding_id) for item in items}))
        rule_ids = tuple(sorted({item.rule_id for item in items}))
        fields = tuple(sorted({item.field for item in items}))
        evidence = {
            "finding_count": len(items),
            "source_finding_ids": list(source_ids),
            "rule_ids": list(rule_ids),
            "fields": list(fields),
        }
        results.append(DiagnosticFinding(
            diagnostic_id=_stable_id(
                input_sha256,
                sample_id,
                "sample",
                "sample_issue_cooccurrence",
                source_ids,
                tuple(item.rule_version for item in items),
                tuple(trace_id for item in items for trace_id in item.trace_ids),
            ),
            diagnostic_type="sample_issue_cooccurrence",
            sample_id=sample_id,
            field="sample",
            classification="recorded_state",
            trigger_conditions=("同一样品编号至少对应两个不同的 (rule_id, field) QC findings。",),
            observed_data={"finding_count": len(items), "rule_ids": list(rule_ids), "fields": list(fields)},
            evidence=evidence,
            conclusion=f"样品 {sample_id} 有 {len(items)} 条 Stage 3A 质量发现共同出现；这里只记录关联，不表示存在因果关系。",
            possible_causes=(),
            cause_status="not_provided",
            review_suggestions=("分别核对每条源 finding 及其 trace_ids；不要从共现关系推断原因。",),
            confidence="high",
            confidence_basis="该诊断只确认输入 QualityReport 中同一样品编号下存在这些 findings。",
            applicability_limits=("同一 sample_id 的共现不证明 findings 有共同原因，也不证明水样无效。",),
            source_finding_ids=source_ids,
            trace_ids=tuple(sorted({trace_id for item in items for trace_id in item.trace_ids})),
        ))
    return tuple(results)


def run_diagnostics(quality_report: QualityReport) -> DiagnosticReport:
    """Derive traceable explanations from one Stage 3A report without mutation."""
    if not isinstance(quality_report, QualityReport):
        raise TypeError("quality_report 必须是 core.quality_control.QualityReport")
    if not quality_report.run_id.strip():
        raise ValueError("QualityReport.run_id 不能为空")
    input_sha256 = quality_report.input_file_sha256
    if not isinstance(input_sha256, str) or len(input_sha256) != 64:
        raise ValueError("QualityReport.input_file_sha256 必须是64位十六进制 SHA256")
    try:
        int(input_sha256, 16)
    except ValueError as exc:
        raise ValueError("QualityReport.input_file_sha256 必须是64位十六进制 SHA256") from exc
    if any(not isinstance(item, QualityFinding) for item in quality_report.findings):
        raise TypeError("QualityReport.findings 必须只包含 QualityFinding")
    for finding in quality_report.findings:
        if not finding.finding_id or not finding.rule_id or not finding.field:
            raise ValueError("QualityFinding 必须包含 finding_id、rule_id 和 field")

    findings = tuple(quality_report.findings)
    diagnoses = [_diagnose(item, input_sha256) for item in findings]
    diagnoses.extend(_cooccurrence_diagnoses(findings, input_sha256))
    return DiagnosticReport(
        run_id=str(uuid.uuid4()),
        source_quality_run_id=quality_report.run_id,
        input_file_sha256=input_sha256.lower(),
        diagnostic_rule_version=DIAGNOSTIC_RULE_VERSION,
        findings=tuple(diagnoses),
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
