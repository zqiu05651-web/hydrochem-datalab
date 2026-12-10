"""meq/L 一致性验证与受控 CBE 入口（阶段2a）。

为什么需要
----------
阶段1的 ``compute_cbe`` 只吃 meq/L 表。如果上游把 mg/L 换算成 meq/L 时算错
（单位写错、系数写错、列错位），CBE 会给出"看起来很合理"的错误结果。
本模块在进入 CBE 之前，用**原始浓度 + 原始单位**重新换算一遍，与传入的
``df_meq`` 逐格比对；不一致就抛异常，绝不自动修正任何一边。

调用约束
--------
正式业务流程只能调用 :func:`compute_cbe_verified`：
先 :func:`verify_meq_consistency`，通过后才调用阶段1的 ``compute_cbe``。
阶段1的 ``cbe.py`` 冻结，本模块只调用、不修改。

一致性判定规则（必须写进报告）
------------------------------
* 容差固定 ``1e-9``（绝对）。
* 两边都是 NaN：记为 ``nan_pairs``，不参与比较（CBE 会把这行判"不可计算"）。
* 只有一边 NaN / 任一边 ±inf：不一致，报错（不把缺失当 0）。
* 样品编号必须集合与顺序一致、且两边都无重复。
* 离子列：``df_meq`` 用到的离子在 ``source_df`` 缺失 → 报错；
  ``source_df`` 多出的离子（未参与 CBE）→ 只记 warning。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Optional

import numpy as np
import pandas as pd

from core.cbe import CBEInputError, compute_cbe, explain_cbe
from core.constants import UnknownIonError, get_ion, ion_label, try_ion_key
from core.units import (
    MissingColumnError,
    NonFiniteValueError,
    UnitError,
    UnknownUnitError,
    canonical_unit,
    convert_dataframe,
)

__all__ = [
    "MEQ_ATOL",
    "ConsistencyIssue",
    "ConsistencyReport",
    "ConsistencyError",
    "MissingContextError",
    "TraceCoverageError",
    "MeqConsistencyError",
    "UnconfirmedIssueError",
    "VerificationInputError",
    "VerifiedCBEResult",
    "verify_meq_consistency",
    "compute_cbe_verified",
    "unsafe_compute_cbe_for_tests",
]

#: 固定绝对容差（meq/L）
MEQ_ATOL = 1e-9

#: 哨兵：用于区分"没传参数"与"传了 None"（两者都拒绝，但报错更明确）
_MISSING_CONTEXT = object()


@dataclass(frozen=True)
class ConsistencyIssue:
    """一处不一致 / 无法验证的记录。"""

    kind: str
    sample: object = None
    ion: Optional[str] = None
    detail: str = ""
    expected: Optional[float] = None
    actual: Optional[float] = None
    diff: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "sample": None if self.sample is None else str(self.sample),
            "ion": self.ion,
            "detail": self.detail,
            "expected": self.expected,
            "actual": self.actual,
            "diff": self.diff,
        }


class ConsistencyError(ValueError):
    """一致性验证相关错误的基类。"""


class VerificationInputError(ConsistencyError):
    """输入结构无法验证（不是 DataFrame、索引错位、重复编号等）。"""


class MissingContextError(ConsistencyError):
    """正式入口缺少必需的上下文（trace_table / detection_report）。"""


class TraceCoverageError(ConsistencyError):
    """追溯记录没有覆盖（或重复覆盖）参与 CBE 的 (sample_id, ion)。"""

    def __init__(self, missing, duplicates):
        self.missing = tuple(missing)
        self.duplicates = tuple(duplicates)
        lines = [
            "追溯覆盖检查失败："
            f"缺失 {len(self.missing)} 条、重复/不可唯一确定 {len(self.duplicates)} 条"
        ]
        for sample, ion in self.missing[:20]:
            lines.append(f"  - 缺失追溯：样品 {sample!r} / {ion_label(ion)}")
        if len(self.missing) > 20:
            lines.append(f"  … 其余 {len(self.missing) - 20} 条缺失见 .missing")
        for sample, ion, count in self.duplicates[:20]:
            lines.append(
                f"  - 追溯不唯一：样品 {sample!r} / {ion_label(ion)}（{count} 条记录）"
            )
        if len(self.duplicates) > 20:
            lines.append(f"  … 其余 {len(self.duplicates) - 20} 条见 .duplicates")
        super().__init__("\n".join(lines))


class UnconfirmedIssueError(ConsistencyError):
    """存在尚未人工确认的数据问题（如重复样品编号），拒绝进入验证/CBE。"""

    def __init__(self, reasons: Iterable[str]):
        self.reasons = tuple(reasons)
        super().__init__(
            "存在尚未人工确认的数据问题，拒绝执行验证/CBE：\n"
            + "\n".join(f"  - {reason}" for reason in self.reasons)
        )


def _report_blocking_reasons(detection_report) -> list:
    """列出报告里仍未确认、且属于阻塞级别的问题。

    重复事件会在报告里同时出现 ``DUPLICATE_SAMPLE_ION`` 与 ``DUPLICATE_SAMPLE_ID``：
    只要同一 (sheet, sample, ion) 的 ION 记录已确认，ID 记录视为同一次确认的
    一部分，不再重复阻塞（只影响该事件，不影响其他样品/离子的重复问题）。
    """
    items = list(getattr(detection_report, "items", ()) or ())
    resolved_keys = {
        item.key() for item in items if getattr(item, "resolved", False)
    }
    resolved_event_keys = {
        (*item.key(), item.event_id)
        for item in items
        if getattr(item, "resolved", False) and getattr(item, "event_id", None)
    }
    reasons: list = []
    for item in getattr(detection_report, "unresolved_items", ()) or ():
        if getattr(item, "severity", "error") != "error":
            continue
        if not getattr(item, "requires_manual_confirmation", True):
            continue
        if getattr(item, "error_type", None) == "DUPLICATE_SAMPLE_ID":
            mate = (
                getattr(item, "sheet", None),
                getattr(item, "sample_id", None),
                getattr(item, "ion", None),
                "DUPLICATE_SAMPLE_ION",
            )
            event_id = getattr(item, "event_id", None)
            if (
                (*mate, event_id) in resolved_event_keys
                if event_id
                else mate in resolved_keys
            ):
                continue
        detail = getattr(item, "message", "")
        sample = getattr(item, "sample_id", None)
        ion = getattr(item, "ion", None)
        prefix = f"[{getattr(item, 'error_type', 'UNKNOWN')}]"
        if sample or ion:
            prefix += f" 样品 {sample!r} / {ion or '—'}："
        reasons.append(f"{prefix}{detail}")
    return reasons


def _collect_blocking_reasons(trace_table=None, detection_report=None) -> list:
    """收集阶段2上下文里未确认的问题（鸭子类型，不在 core 里 import trace）。"""
    reasons: list = []
    if trace_table is not None:
        reasons.extend(getattr(trace_table, "blocking_reasons", ()) or ())
    if detection_report is not None:
        reasons.extend(_report_blocking_reasons(detection_report))
    unique: list = []
    for reason in reasons:
        if reason not in unique:
            unique.append(reason)
    return unique


def _coverage_pairs(df_meq: pd.DataFrame):
    """参与 CBE 的 (样品, 离子) 组合（按 df_meq 的离子列）。"""
    ions = []
    seen = set()
    for column in df_meq.columns:
        key = try_ion_key(column)
        if key is None or key in seen:
            continue
        seen.add(key)
        ions.append(key)
    pairs = []
    for sample in df_meq.index:
        for ion in ions:
            pairs.append((str(sample), ion))
    return pairs


def _assert_trace_coverage(df_meq: pd.DataFrame, trace_table) -> None:
    """正式入口必须自行确认：每个 (sample_id, ion) 有且只有一条可用追溯。"""
    missing: list = []
    duplicates: list = []
    resolutions = {
        (getattr(item, "sample_id", None), getattr(item, "ion", None)): item
        for item in (getattr(trace_table, "resolutions", ()) or ())
    }
    for sample, ion in _coverage_pairs(df_meq):
        matches = trace_table.query_all(sample, ion)
        if not matches:
            missing.append((sample, ion))
            continue
        if len(matches) == 1:
            continue
        resolution = resolutions.get((sample, ion))
        if resolution is None:
            duplicates.append((sample, ion, len(matches)))
            continue
        selected = getattr(resolution, "selected_trace_id", None)
        if selected is None or not any(
            getattr(record, "trace_id", None) == selected for record in matches
        ):
            duplicates.append((sample, ion, len(matches)))
    if missing or duplicates:
        raise TraceCoverageError(missing, duplicates)


def _assert_ready(trace_table=None, detection_report=None) -> None:
    reasons = _collect_blocking_reasons(trace_table, detection_report)
    if reasons:
        raise UnconfirmedIssueError(reasons)


def _require_context(name: str, value, hint: str):
    """正式入口的上下文必须显式提供；None 与省略参数一律拒绝。"""
    if value is _MISSING_CONTEXT or value is None:
        raise MissingContextError(
            f"缺少 {name} 上下文：{hint}。"
            "正式入口必须显式传入，不允许用 None 或省略参数绕过检查。"
        )
    return value


class MeqConsistencyError(ConsistencyError):
    """原始浓度重新换算的 meq/L 与 df_meq 不一致。"""

    def __init__(self, issues: Iterable[ConsistencyIssue], *, compared: int = 0, samples: int = 0):
        self.issues = tuple(issues)
        self.compared = compared
        self.samples = samples
        lines = [
            f"meq/L 一致性验证失败：{len(self.issues)} 处问题"
            f"（已比较 {compared} 格 / {samples} 个样品）"
        ]
        for issue in self.issues[:10]:
            if issue.kind == "value_mismatch":
                lines.append(
                    f"  - 样品 {issue.sample!r} / {ion_label(issue.ion) if issue.ion else '?'}："
                    f"原始浓度换算 {issue.expected:.12g} ≠ df_meq {issue.actual:.12g}"
                    f"（差值 {issue.diff:.3e} > {MEQ_ATOL:g}）"
                )
            elif issue.kind in ("nan_mismatch", "non_finite"):
                lines.append(
                    f"  - 样品 {issue.sample!r} / {ion_label(issue.ion) if issue.ion else '?'}："
                    f"{issue.detail}"
                )
            else:
                lines.append(f"  - {issue.detail}")
        if len(self.issues) > 10:
            lines.append(f"  … 其余 {len(self.issues) - 10} 处见 .issues")
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class ConsistencyReport:
    """验证通过后的记录（供审计/界面展示）。"""

    n_samples: int
    n_cells: int
    nan_pairs: int
    compared_ions: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "ok": True,
            "n_samples": self.n_samples,
            "n_cells": self.n_cells,
            "nan_pairs": self.nan_pairs,
            "compared_ions": list(self.compared_ions),
            "warnings": list(self.warnings),
            "atol": MEQ_ATOL,
        }


def _ion_columns(df: pd.DataFrame, role: str) -> dict:
    """列名 → 离子键；同一离子出现多列 → 无法验证。"""
    mapping: dict = {}
    duplicates: list = []
    for column in df.columns:
        key = try_ion_key(column)
        if key is None:
            continue
        if key in mapping:
            duplicates.append((key, mapping[key], column))
            continue
        mapping[key] = column
    if duplicates:
        raise VerificationInputError(
            f"{role} 中同一离子对应多列，无法确定用哪一列：{duplicates}"
        )
    return mapping


def _resolve_unit(units_map: Mapping, ion: str, column) -> Optional[str]:
    for key in (ion, column):
        if key in units_map:
            return units_map[key]
    for key, unit in units_map.items():
        if try_ion_key(key) == ion:
            return unit
    return None


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def verify_meq_consistency(
    source_df: pd.DataFrame,
    units_map: Mapping,
    df_meq: pd.DataFrame,
    *,
    trace_table=_MISSING_CONTEXT,
    detection_report=_MISSING_CONTEXT,
) -> ConsistencyReport:
    """用原始浓度 + 单位重新换算 meq/L，并与 ``df_meq`` 逐格比对。

    通过返回 :class:`ConsistencyReport`；不通过抛 :class:`MeqConsistencyError`
    （``.issues`` 里含样品、离子、期望值、实际值、差值）。

    ``trace_table`` / ``detection_report`` 是**必填上下文**：
    省略或传 ``None`` → :class:`MissingContextError`；其中仍有未人工确认的问题
    （重复样品、公式派生值、单位、K+Na 合并列等）→ :class:`UnconfirmedIssueError`。
    """
    trace_table = _require_context(
        "trace_table",
        trace_table,
        "必须提供单元格级追溯表（阶段2a build_traces 的 TraceTable）",
    )
    detection_report = _require_context(
        "detection_report",
        detection_report,
        "必须提供人工确认汇总（阶段2a detection_report.DetectionReport）",
    )
    if not isinstance(source_df, pd.DataFrame):
        raise VerificationInputError(
            f"source_df 必须是 pandas.DataFrame，收到 {type(source_df).__name__}"
        )
    if not isinstance(df_meq, pd.DataFrame):
        raise VerificationInputError(
            f"df_meq 必须是 pandas.DataFrame，收到 {type(df_meq).__name__}"
        )
    if not isinstance(units_map, Mapping):
        raise VerificationInputError(
            f"units_map 必须是 Mapping，收到 {type(units_map).__name__}"
        )

    source_map = _ion_columns(source_df, "source_df")
    meq_map = _ion_columns(df_meq, "df_meq")
    if not meq_map:
        raise VerificationInputError("df_meq 中没有可识别的离子列，无法验证")

    compare_ions = sorted(meq_map, key=lambda key: list(df_meq.columns).index(meq_map[key]))
    missing_in_source = [ion for ion in compare_ions if ion not in source_map]
    if missing_in_source:
        raise MeqConsistencyError(
            [
                ConsistencyIssue(
                    kind="missing_ion",
                    ion=ion,
                    detail=f"df_meq 使用了 {ion_label(ion)}，但 source_df 中没有原始浓度列，无法验证",
                )
                for ion in missing_in_source
            ],
            compared=0,
            samples=len(df_meq),
        )
    extra_in_source = [ion for ion in source_map if ion not in meq_map]

    # ---- 索引（样品编号）检查 ----
    issues: list[ConsistencyIssue] = []
    for role, frame in (("source_df", source_df), ("df_meq", df_meq)):
        duplicated = frame.index[frame.index.duplicated()].tolist()
        if duplicated:
            issues.append(
                ConsistencyIssue(
                    kind="duplicate_sample",
                    detail=f"{role} 中样品编号重复：{[str(item) for item in duplicated[:10]]}",
                )
            )
    if len(issues) == 0:
        if len(source_df) != len(df_meq):
            issues.append(
                ConsistencyIssue(
                    kind="sample_mismatch",
                    detail=f"样品数不一致：source_df {len(source_df)} 行，df_meq {len(df_meq)} 行",
                )
            )
        elif not source_df.index.equals(df_meq.index):
            source_labels = [str(item) for item in source_df.index]
            meq_labels = [str(item) for item in df_meq.index]
            only_source = [label for label in source_labels if label not in meq_labels]
            only_meq = [label for label in meq_labels if label not in source_labels]
            issues.append(
                ConsistencyIssue(
                    kind="sample_mismatch",
                    detail=(
                        "样品编号或顺序不一致："
                        f"仅在 source_df {only_source[:10]}；仅在 df_meq {only_meq[:10]}；"
                        f"顺序是否相同={source_labels == meq_labels}"
                    ),
                )
            )
    if issues:
        raise MeqConsistencyError(issues, compared=0, samples=len(df_meq))

    # 结构/范围检查通过后，正式入口自行完成追溯覆盖与确认状态检查
    _assert_trace_coverage(df_meq, trace_table)
    _assert_ready(trace_table, detection_report)

    # ---- 单位检查 ----
    units: dict = {}
    for ion in compare_ions:
        unit = _resolve_unit(units_map, ion, source_map[ion])
        if unit is None:
            issues.append(
                ConsistencyIssue(
                    kind="missing_unit",
                    ion=ion,
                    detail=f"{ion_label(ion)} 没有给出原始单位（不默认 mg/L），无法验证",
                )
            )
            continue
        try:
            canonical_unit(unit)
        except UnknownUnitError as exc:
            issues.append(
                ConsistencyIssue(
                    kind="unknown_unit",
                    ion=ion,
                    detail=f"{ion_label(ion)} 的原始单位 {unit!r} 无法识别：{exc}",
                )
            )
            continue
        units[ion] = unit
    if issues:
        raise MeqConsistencyError(issues, compared=0, samples=len(df_meq))

    # ---- 非有限值逐格预检（convert_dataframe 会整体拒绝，这里给出样品级定位） ----
    for ion in compare_ions:
        source_values = source_df[source_map[ion]].to_numpy(dtype="float64")
        meq_values = df_meq[meq_map[ion]].to_numpy(dtype="float64")
        for position in range(len(df_meq)):
            sample = df_meq.index[position]
            if np.isinf(source_values[position]):
                issues.append(
                    ConsistencyIssue(
                        kind="non_finite",
                        sample=sample,
                        ion=ion,
                        detail="原始浓度为正/负无穷，不能当作浓度参与 CBE",
                    )
                )
            if np.isinf(meq_values[position]):
                issues.append(
                    ConsistencyIssue(
                        kind="non_finite",
                        sample=sample,
                        ion=ion,
                        detail="df_meq 中该值为正/负无穷，不能当作浓度参与 CBE",
                    )
                )
    if issues:
        raise MeqConsistencyError(issues, compared=0, samples=len(df_meq))

    # ---- 用阶段1的 convert_dataframe 重新换算 ----
    subset_columns = [source_map[ion] for ion in compare_ions]
    try:
        reconverted = convert_dataframe(
            source_df[subset_columns], {ion: units[ion] for ion in compare_ions}, "meq/L"
        )
    except (MissingColumnError, UnknownUnitError, NonFiniteValueError, UnitError, UnknownIonError) as exc:
        raise MeqConsistencyError(
            [
                ConsistencyIssue(
                    kind="conversion_error",
                    detail=f"用 source_df + units_map 重新换算失败：{exc}",
                )
            ],
            compared=0,
            samples=len(df_meq),
        ) from exc

    # ---- 逐格比较 ----
    mismatches: list[ConsistencyIssue] = []
    nan_pairs = 0
    compared_cells = 0
    for ion in compare_ions:
        source_values = reconverted[source_map[ion]].to_numpy(dtype="float64")
        meq_values = df_meq[meq_map[ion]].to_numpy(dtype="float64")
        for position in range(len(df_meq)):
            expected = float(source_values[position])
            actual = float(meq_values[position])
            nan_expected = math.isnan(expected)
            nan_actual = math.isnan(actual)
            if nan_expected and nan_actual:
                nan_pairs += 1
                continue
            compared_cells += 1
            sample = df_meq.index[position]
            if nan_expected or nan_actual:
                mismatches.append(
                    ConsistencyIssue(
                        kind="nan_mismatch",
                        sample=sample,
                        ion=ion,
                        detail=(
                            "一边有值一边为空："
                            f"原始浓度换算={'NaN' if nan_expected else f'{expected:.12g}'}，"
                            f"df_meq={'NaN' if nan_actual else f'{actual:.12g}'}"
                        ),
                    )
                )
                continue
            diff = abs(expected - actual)
            if diff > MEQ_ATOL:
                mismatches.append(
                    ConsistencyIssue(
                        kind="value_mismatch",
                        sample=sample,
                        ion=ion,
                        expected=expected,
                        actual=actual,
                        diff=diff,
                    )
                )

    if mismatches:
        raise MeqConsistencyError(
            mismatches, compared=compared_cells, samples=len(df_meq)
        )

    warnings = []
    if extra_in_source:
        warnings.append(
            "以下离子只在 source_df 中出现、未参与本次 CBE，未做一致性验证："
            + "、".join(ion_label(ion) for ion in extra_in_source)
        )
    return ConsistencyReport(
        n_samples=len(df_meq),
        n_cells=compared_cells,
        nan_pairs=nan_pairs,
        compared_ions=tuple(compare_ions),
        warnings=tuple(warnings),
    )


@dataclass(frozen=True)
class VerifiedCBEResult:
    """受控入口的返回：CBE 结果 + 验证记录。"""

    cbe: pd.DataFrame
    verification: ConsistencyReport

    def explain(self, sample_id: object) -> dict:
        """按样品编号取 ``explain_cbe`` 的逐项解释（要求索引唯一）。"""
        return explain_cbe(self.cbe.loc[sample_id])

    def explain_with_trace(self, sample_id: object, trace_table) -> dict:
        """``explain_cbe`` 的全部内容 + 每个参与离子的原始 Excel 来源。

        对每个参与计算的离子附加：``trace_id``、``sheet``、``excel_row``、
        ``excel_column``、``excel_column_letter``、``cell_address``、``raw_text``、
        ``parsed_value``、``raw_unit``、``is_formula``、``formula``、``cached_value``、
        ``trace_status``。

        * 找不到 trace → 该离子仍保留，``trace_status="无来源记录"``，追溯字段为 None；
        * 同一 (样品, 离子) 有多条 trace 且未确认 → 由 ``trace_table.query`` 抛
          ``DuplicateSampleError``，不任选一条。
        """
        explanation = self.explain(sample_id)
        for item in explanation["ions"]:
            record = trace_table.query(sample_id, item["ion"])
            if record is None:
                item.update(
                    {
                        "trace_status": "无来源记录",
                        "trace_id": None,
                        "sheet": None,
                        "excel_row": None,
                        "excel_column": None,
                        "excel_column_letter": None,
                        "cell_address": None,
                        "raw_text": None,
                        "parsed_value": None,
                        "raw_unit": None,
                        "is_formula": None,
                        "formula": None,
                        "cached_value": None,
                    }
                )
            else:
                item.update(
                    {
                        "trace_status": "ok",
                        "trace_id": record.trace_id,
                        "sheet": record.sheet,
                        "excel_row": record.excel_row,
                        "excel_column": record.excel_column,
                        "excel_column_letter": record.excel_column_letter,
                        "cell_address": record.cell_address,
                        "raw_text": record.raw_text,
                        "parsed_value": record.parsed_value,
                        "raw_unit": record.raw_unit,
                        "is_formula": record.is_formula,
                        "formula": record.formula,
                        "cached_value": record.cached_value,
                    }
                )
        explanation["trace_attached"] = True
        return explanation


def compute_cbe_verified(
    source_df: pd.DataFrame,
    units_map: Mapping,
    df_meq: pd.DataFrame,
    thresholds=None,
    *,
    trace_table=_MISSING_CONTEXT,
    detection_report=_MISSING_CONTEXT,
    **cbe_kwargs,
) -> VerifiedCBEResult:
    """**正式业务唯一入口**：先验证一致性，再调用阶段1的 ``compute_cbe``。

    顺序固定：``verify_meq_consistency`` → 通过 → ``compute_cbe``。
    验证不通过时不会调用 CBE，也不会修改任何输入。

    ``trace_table`` / ``detection_report`` 为必填上下文：省略或 ``None`` 抛
    :class:`MissingContextError`；存在未确认问题（重复样品、公式派生值、单位、
    K+Na 合并列等）抛 :class:`UnconfirmedIssueError`，且**不会调用** ``compute_cbe``。
    """
    trace_table = _require_context(
        "trace_table",
        trace_table,
        "必须提供单元格级追溯表（阶段2a build_traces 的 TraceTable）",
    )
    detection_report = _require_context(
        "detection_report",
        detection_report,
        "必须提供人工确认汇总（阶段2a detection_report.DetectionReport）",
    )
    if "source" in cbe_kwargs or "source_units" in cbe_kwargs:
        raise VerificationInputError(
            "不要重复传入 source / source_units：受控入口会自动把原始浓度与单位交给 CBE，"
            "以保证 cbe_trace 与验证记录一致"
        )
    if not isinstance(df_meq, pd.DataFrame):
        raise VerificationInputError(
            f"df_meq 必须是 pandas.DataFrame，收到 {type(df_meq).__name__}"
        )
    # 结构/范围检查由 verify 完成；随后正式入口再自行确认追溯覆盖与确认状态，
    # 全部通过后才允许进入 CBE（不依赖调用方提前检查）。
    report = verify_meq_consistency(
        source_df,
        units_map,
        df_meq,
        trace_table=trace_table,
        detection_report=detection_report,
    )
    _assert_trace_coverage(df_meq, trace_table)
    _assert_ready(trace_table, detection_report)
    try:
        cbe = compute_cbe(
            df_meq,
            thresholds,
            source=source_df,
            source_units=units_map,
            **cbe_kwargs,
        )
    except (CBEInputError, UnknownIonError, UnitError) as exc:
        raise ConsistencyError(f"一致性验证通过，但 CBE 计算被拒绝：{exc}") from exc
    return VerifiedCBEResult(cbe=cbe, verification=report)


def unsafe_compute_cbe_for_tests(df_meq: pd.DataFrame, thresholds=None, **cbe_kwargs):
    """禁止业务代码调用，仅用于隔离测试。

    绕过阶段2的上下文门禁，直接调用阶段1的 ``compute_cbe``。
    生产模块（``core/`` 其它文件、``pages/``）不得导入、引用或调用本函数；
    该约束由 ``tests/test_unsafe_guard.py`` 的 AST 扫描自动检查。
    """
    return compute_cbe(df_meq, thresholds, **cbe_kwargs)
