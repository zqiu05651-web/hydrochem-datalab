"""单元格级原始数据追溯（阶段2a）。

一个 :class:`CellTrace` 就是"这个样品的这个离子，来自哪个文件、哪张表、哪个格子"：
``trace_id`` / ``sample_id`` / ``ion`` / sheet / Excel 行号 / 列号 / 列字母 / 地址 /
原始文本 / 解析值 / 原始单位 / 原始列名 / 映射方式 / 公式 / 公式缓存值。

trace_id 跨文件唯一
-------------------
格式：``{file_sha256前12位}:{sheet}!{address}``，例如 ``a1b2c3d4e5f6:Sheet1!B5``。
SHA256 由 :mod:`io_excel` 在读文件时计算，这里**直接接收**，绝不重复计算、也不用
文件名/路径/修改时间代替。可用 :func:`parse_trace_id` 反解。

重复样品编号（最高优先级）
--------------------------
同一工作表里同一个 ``(sample_id, ion)`` 出现在多个单元格时，本模块**不选任何一条**：
:meth:`TraceTable.query` 抛 :class:`DuplicateSampleError`（含全部冲突坐标与 trace_id），
并可通过 ``detection_report`` 登记为人工确认项。确认由用户通过
:meth:`TraceTable.resolve_duplicates` 显式给出选择；未确认前 ``blocking_reasons``
非空，阶段2的一致性验证与 CBE 入口会拒绝执行。

与阶段1的衔接
------------
阶段1的 ``compute_cbe(..., source=..., source_units=...)`` 会把每个离子的
"原始浓度 + 原始单位"写进 ``cbe_trace``。阶段2 额外需要 sheet/行列/原始文本/公式，
这些不塞进阶段1（冻结），而是放在本模块的 :class:`TraceTable` 里，
用 **``(sample_id, ion)``** 与 ``explain_cbe()`` 的逐离子明细连接。

解析边界
--------
只做"文本 → 数字"的最小解析：数值单元格、可转 float 的文本、公式取缓存值。
``<0.05``、ND、``—`` 属于 2b 的检出限处理，这里一律 ``parse_status="non_numeric"``
并保留原文，不猜、不置 0。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional, Sequence

import pandas as pd

from io_excel import SheetRecord

__all__ = [
    "CellTrace",
    "TraceTable",
    "ParsedTraceId",
    "DuplicateSampleError",
    "DuplicateResolution",
    "TraceIdFormatError",
    "TRACE_COLUMNS",
    "parse_numeric",
    "parse_trace_id",
    "trace_id_for",
    "build_traces",
]

#: to_dataframe() 的固定列顺序（后续导出/审计直接复用）
TRACE_COLUMNS = (
    "trace_id",
    "sample_id",
    "ion",
    "sheet",
    "excel_row",
    "excel_column",
    "excel_column_letter",
    "cell_address",
    "raw_text",
    "parsed_value",
    "parse_status",
    "raw_unit",
    "mapping_source",
    "mapping_method",
    "formula",
    "cached_value",
)

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_PREFIX_RE = re.compile(r"^[0-9a-f]{12}$")
_ADDRESS_RE = re.compile(r"^[A-Z]{1,3}[1-9][0-9]*$")


class TraceIdFormatError(ValueError):
    """trace_id 格式不合法（不得静默解析）。"""


@dataclass(frozen=True)
class ParsedTraceId:
    """``parse_trace_id`` 的结果。"""

    file_sha256_prefix: str
    sheet: str
    address: str

    def to_dict(self) -> dict:
        return {
            "file_sha256_prefix": self.file_sha256_prefix,
            "sheet": self.sheet,
            "address": self.address,
        }


def trace_id_for(file_sha256: str, sheet: str, address: str) -> str:
    """生成跨文件唯一的 trace_id。

    ``file_sha256`` 必须是 :func:`io_excel.read_workbook` 已经算好的完整 SHA256
    （64 位十六进制），本函数不读文件、不重复哈希。
    """
    if not isinstance(file_sha256, str) or not _SHA256_RE.match(file_sha256):
        raise TraceIdFormatError(
            f"file_sha256 必须是 64 位十六进制 SHA256，收到 {file_sha256!r}；"
            "请使用 read_workbook() 的结果，不要用文件名/路径/修改时间代替"
        )
    if not isinstance(sheet, str) or not sheet.strip():
        raise TraceIdFormatError(f"sheet 不能为空，收到 {sheet!r}")
    if not isinstance(address, str) or not _ADDRESS_RE.match(address):
        raise TraceIdFormatError(
            f"单元格地址不合法：{address!r}（应形如 B5、AA12）"
        )
    return f"{file_sha256[:12].lower()}:{sheet}!{address}"


def parse_trace_id(trace_id: str) -> ParsedTraceId:
    """反解 trace_id；格式不合法抛 :class:`TraceIdFormatError`。"""
    if not isinstance(trace_id, str) or not trace_id.strip():
        raise TraceIdFormatError(f"trace_id 必须是非空字符串，收到 {trace_id!r}")
    if ":" not in trace_id:
        raise TraceIdFormatError(
            f"trace_id 缺少 SHA256 前缀（应形如 a1b2c3d4e5f6:Sheet1!B5）：{trace_id!r}"
        )
    prefix, remainder = trace_id.split(":", 1)
    if not _PREFIX_RE.match(prefix):
        raise TraceIdFormatError(
            f"trace_id 的 SHA256 前缀应为 12 位小写十六进制，收到 {prefix!r}"
        )
    if "!" not in remainder:
        raise TraceIdFormatError(
            f"trace_id 缺少工作表分隔符 '!'（应形如 Sheet1!B5）：{trace_id!r}"
        )
    sheet, address = remainder.rsplit("!", 1)
    if not sheet:
        raise TraceIdFormatError(f"trace_id 中工作表名为空：{trace_id!r}")
    if not _ADDRESS_RE.match(address):
        raise TraceIdFormatError(f"trace_id 中单元格地址不合法：{address!r}")
    return ParsedTraceId(file_sha256_prefix=prefix, sheet=sheet, address=address)


# =====================================================================
# 重复样品 / 人工确认
# =====================================================================
class DuplicateSampleError(Exception):
    """同一工作表里同一个 (sample_id, ion) 对应多个单元格。"""

    error_type = "DUPLICATE_SAMPLE_ION"
    severity = "error"
    requires_manual_confirmation = True

    def __init__(
        self,
        *,
        sheet: str,
        sample_id: str,
        ion: str,
        conflicting_cells: Sequence[str],
        conflicting_trace_ids: Sequence[str],
    ) -> None:
        self.sheet = sheet
        self.sample_id = str(sample_id)
        self.ion = ion
        self.conflicting_cells = tuple(conflicting_cells)
        self.conflicting_trace_ids = tuple(conflicting_trace_ids)
        self.message = (
            f"工作表 {sheet!r} 中样品 {self.sample_id!r} 的 {ion} 对应 "
            f"{len(self.conflicting_cells)} 个单元格："
            f"{'、'.join(self.conflicting_cells)}；"
            "不得自动选择其中任何一个，需人工确认后再计算"
        )
        super().__init__(self.message)

    def to_dict(self) -> dict:
        return {
            "error_type": self.error_type,
            "severity": self.severity,
            "sheet": self.sheet,
            "sample_id": self.sample_id,
            "ion": self.ion,
            "conflicting_cells": list(self.conflicting_cells),
            "conflicting_trace_ids": list(self.conflicting_trace_ids),
            "message": self.message,
            "requires_manual_confirmation": self.requires_manual_confirmation,
        }


@dataclass(frozen=True)
class DuplicateResolution:
    """用户对一组重复记录的显式决定。"""

    sample_id: str
    ion: str
    selected_trace_id: Optional[str]
    confirmed_by: str
    note: str = ""
    confirmed_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))

    def __post_init__(self) -> None:
        if not self.confirmed_by or not str(self.confirmed_by).strip():
            raise ValueError("重复记录必须由用户确认：confirmed_by 不能为空，程序不得自动确认")
        if self.selected_trace_id is not None and not isinstance(self.selected_trace_id, str):
            raise ValueError("selected_trace_id 必须是 trace_id 字符串或 None")


# =====================================================================
# 单条 trace
# =====================================================================
@dataclass(frozen=True)
class CellTrace:
    trace_id: str
    sample_id: str
    ion: str
    sheet: str
    excel_row: int
    excel_column: int
    excel_column_letter: str
    cell_address: str
    raw_text: str
    parsed_value: Optional[float]
    parse_status: str
    raw_unit: Optional[str]
    mapping_source: str
    mapping_method: Optional[str]
    formula: Optional[str]
    cached_value: Any

    @property
    def is_formula(self) -> bool:
        return self.formula is not None

    def to_dict(self) -> dict:
        data = {column: getattr(self, column) for column in TRACE_COLUMNS}
        data["is_formula"] = self.is_formula
        return data


@dataclass(frozen=True)
class TraceTable:
    """一张工作表的全部 trace + 重复检测结果 + 用户确认结果。"""

    records: tuple
    duplicates: tuple = ()
    resolutions: tuple = ()
    file_sha256: Optional[str] = None

    # ---- 查询 ----
    def query_all(self, sample_id: object, ion: str) -> tuple:
        """返回全部匹配记录（不去重、不覆盖、保留各自坐标与公式）。"""
        return tuple(
            record
            for record in self.records
            if record.sample_id == str(sample_id) and record.ion == ion
        )

    def _resolution(self, sample_id: object, ion: str) -> Optional[DuplicateResolution]:
        for resolution in self.resolutions:
            if resolution.sample_id == str(sample_id) and resolution.ion == ion:
                return resolution
        return None

    def _duplicate(self, sample_id: object, ion: str) -> Optional[DuplicateSampleError]:
        for duplicate in self.duplicates:
            if duplicate.sample_id == str(sample_id) and duplicate.ion == ion:
                return duplicate
        return None

    def query(self, sample_id: object, ion: str) -> Optional[CellTrace]:
        """唯一匹配返回记录；无匹配返回 None；多个匹配且未确认 → 抛异常。

        已由用户确认的重复组，按确认结果返回选中的记录（``selected_trace_id=None``
        表示用户确认该 (样品, 离子) 不参与计算，返回 None）。
        """
        matches = self.query_all(sample_id, ion)
        if not matches:
            return None
        if len(matches) == 1:
            return matches[0]
        resolution = self._resolution(sample_id, ion)
        if resolution is not None:
            if resolution.selected_trace_id is None:
                return None
            for record in matches:
                if record.trace_id == resolution.selected_trace_id:
                    return record
            raise TraceIdFormatError(
                f"确认记录中的 trace_id {resolution.selected_trace_id!r} 不在冲突列表中："
                f"{[record.trace_id for record in matches]}"
            )
        duplicate = self._duplicate(sample_id, ion)
        if duplicate is None:  # pragma: no cover - 理论上不会发生
            raise DuplicateSampleError(
                sheet=matches[0].sheet,
                sample_id=str(sample_id),
                ion=ion,
                conflicting_cells=[record.cell_address for record in matches],
                conflicting_trace_ids=[record.trace_id for record in matches],
            )
        raise duplicate

    def by_sample(self, sample_id: object) -> tuple:
        return tuple(record for record in self.records if record.sample_id == str(sample_id))

    def ions_of(self, sample_id: object) -> tuple:
        return tuple(record.ion for record in self.by_sample(sample_id))

    def __len__(self) -> int:
        return len(self.records)

    # ---- 状态与确认 ----
    @property
    def unresolved_duplicates(self) -> tuple:
        resolved_keys = {(item.sample_id, item.ion) for item in self.resolutions}
        return tuple(
            item for item in self.duplicates if (item.sample_id, item.ion) not in resolved_keys
        )

    @property
    def blocking_reasons(self) -> tuple:
        """未确认的重复问题（供一致性验证/CBE 入口拒绝执行）。"""
        return tuple(duplicate.message for duplicate in self.unresolved_duplicates)

    @property
    def is_ready_for_computation(self) -> bool:
        return not self.blocking_reasons

    def resolve_duplicates(
        self,
        resolutions: Iterable[DuplicateResolution],
        *,
        detection_report=None,
    ) -> "TraceTable":
        """由用户逐组确认重复项，返回新的 TraceTable（原表不变）。

        每组重复都必须给出决定；缺少任何一组都会报错，不会默认选择。
        ``detection_report`` 传入时会把对应确认项标记为已解决。
        """
        provided = list(resolutions)
        keys = {(item.sample_id, item.ion) for item in self.duplicates}
        missing = keys - {(item.sample_id, item.ion) for item in provided}
        if missing:
            raise ValueError(
                f"以下重复组尚未给出人工选择，不能继续：{sorted(missing)}"
            )
        extra = {(item.sample_id, item.ion) for item in provided} - keys
        if extra:
            raise ValueError(f"确认项不属于任何重复组：{sorted(extra)}")

        for resolution in provided:
            duplicate = self._duplicate(resolution.sample_id, resolution.ion)
            if duplicate is None:  # pragma: no cover - 已被上面的校验覆盖
                continue
            if (
                resolution.selected_trace_id is not None
                and resolution.selected_trace_id not in duplicate.conflicting_trace_ids
            ):
                raise ValueError(
                    f"样品 {resolution.sample_id!r} / {resolution.ion} 选择的 "
                    f"{resolution.selected_trace_id!r} 不在冲突列表 "
                    f"{list(duplicate.conflicting_trace_ids)} 中"
                )

        resolved = replace(self, resolutions=tuple(provided) + tuple(self.resolutions))
        if detection_report is not None:
            for resolution in provided:
                duplicate = self._duplicate(resolution.sample_id, resolution.ion)
                detection_report.mark_resolved(
                    sheet=duplicate.sheet if duplicate is not None else None,
                    sample_id=resolution.sample_id,
                    ion=resolution.ion,
                    confirmed_by=resolution.confirmed_by,
                    note=resolution.note,
                )
        return resolved

    # ---- 输出 ----
    def to_dataframe(self) -> pd.DataFrame:
        if not self.records:
            return pd.DataFrame(columns=list(TRACE_COLUMNS))
        return pd.DataFrame([record.to_dict() for record in self.records], columns=list(TRACE_COLUMNS))


def parse_numeric(value: Any, *, is_formula: bool = False, cached_value: Any = None):
    """最小数值解析：返回 ``(parsed_value, status)``。

    status: ``ok`` / ``empty`` / ``non_numeric`` / ``formula`` / ``formula_no_cache``。
    不处理 "<0.05" 之类的检出限写法（2b），不做去噪以外的改写。
    """
    source = cached_value if is_formula else value
    if is_formula and source is None:
        return None, "formula_no_cache"
    if source is None:
        return None, "empty"
    if isinstance(source, bool):
        return None, "non_numeric"
    if isinstance(source, (int, float)):
        numeric = float(source)
        if math.isnan(numeric) or math.isinf(numeric):
            return None, "non_numeric"
        return numeric, ("formula" if is_formula else "ok")
    if isinstance(source, str):
        text = source.strip()
        if not text:
            return None, "empty"
        try:
            numeric = float(text)
        except ValueError:
            return None, "non_numeric"
        if math.isnan(numeric) or math.isinf(numeric):
            return None, "non_numeric"
        return numeric, ("formula" if is_formula else "ok")
    return None, "non_numeric"


def build_traces(
    sheet: SheetRecord,
    *,
    file_sha256: str,
    ion_columns: Mapping[int, str],
    header_texts: Mapping[int, str],
    mapping_methods: Mapping[int, Optional[str]],
    sample_ids: Mapping[int, str],
    unit_by_column: Optional[Mapping[int, Optional[str]]] = None,
    detection_report=None,
) -> TraceTable:
    """为数据区的每个"样品 × 离子"格子生成 :class:`CellTrace`。

    Parameters
    ----------
    sheet : SheetRecord
        原始工作表（只读）。
    file_sha256 : str
        该工作簿的 SHA256（来自 ``read_workbook()``，**不要重复计算**）。
    ion_columns : Mapping[int, str]
        列号 → 标准离子键（必须来自人工确认/映射结果，本函数不猜）。
    header_texts, mapping_methods : Mapping
        列号 → 原始列名 / 映射方式。
    sample_ids : Mapping[int, str]
        Excel 行号 → 样品编号。
    unit_by_column : Mapping[int, str | None] | None
        列号 → 原始单位；缺失记 None。
    detection_report : DetectionReport | None
        传入时把重复样品问题登记为人工确认项（不自动确认）。

    Raises
    ------
    TraceIdFormatError
        ``file_sha256`` 不合法（不会退回用文件名代替）。
    """
    if not ion_columns:
        return TraceTable(records=(), file_sha256=file_sha256)
    if not isinstance(file_sha256, str):  # 提前给出明确错误，而不是拼出坏 ID
        raise TraceIdFormatError(
            "build_traces 必须接收 read_workbook() 计算好的 file_sha256"
        )
    unit_by_column = unit_by_column or {}
    records: list = []
    for row in sorted(sample_ids):
        sample_id = str(sample_ids[row])
        for column in sorted(ion_columns):
            ion = ion_columns[column]
            record = sheet.cell(row, column)
            if record is None:
                continue
            parsed, status = parse_numeric(
                record.value, is_formula=record.is_formula, cached_value=record.cached_value
            )
            records.append(
                CellTrace(
                    trace_id=trace_id_for(file_sha256, sheet.name, record.address),
                    sample_id=sample_id,
                    ion=ion,
                    sheet=sheet.name,
                    excel_row=row,
                    excel_column=column,
                    excel_column_letter=record.letter,
                    cell_address=record.address,
                    raw_text=record.raw_text,
                    parsed_value=parsed,
                    parse_status=status,
                    raw_unit=unit_by_column.get(column),
                    mapping_source=header_texts.get(column, ""),
                    mapping_method=mapping_methods.get(column),
                    formula=record.formula,
                    cached_value=record.cached_value,
                )
            )

    groups: dict = {}
    for record in records:
        groups.setdefault((record.sheet, record.sample_id, record.ion), []).append(record)
    duplicates = []
    for (sheet_name, sample_id, ion), items in groups.items():
        if len(items) < 2:
            continue
        duplicates.append(
            DuplicateSampleError(
                sheet=sheet_name,
                sample_id=sample_id,
                ion=ion,
                conflicting_cells=[item.cell_address for item in items],
                conflicting_trace_ids=[item.trace_id for item in items],
            )
        )
    if detection_report is not None:
        for duplicate in duplicates:
            detection_report.add(duplicate)

    return TraceTable(
        records=tuple(records),
        duplicates=tuple(duplicates),
        file_sha256=file_sha256,
    )