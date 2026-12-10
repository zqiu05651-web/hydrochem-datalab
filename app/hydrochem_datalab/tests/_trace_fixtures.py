"""测试用追溯表构造：为给定的 meq 表生成"全覆盖"的合成 TraceTable。

只用于测试；坐标按顺序生成（Sheet1!A2、B2…），不对应真实 Excel 文件，
但结构、trace_id、唯一性规则与真实 TraceTable 一致。
"""

from __future__ import annotations

import math

from core.constants import try_ion_key
from io_excel import column_letter
from trace import CellTrace, TraceTable, trace_id_for

DEFAULT_SHA = "a" * 64


def _letter(index: int) -> str:
    return column_letter(index)


def covering_trace_table(
    df_meq,
    *,
    sheet: str = "Sheet1",
    file_sha256: str = DEFAULT_SHA,
    drop: set | None = None,
    duplicate: set | None = None,
) -> TraceTable:
    """为 df_meq 的每个 (样品, 离子) 生成一条 trace；可指定丢弃/重复某些组合。"""
    drop = drop or set()
    duplicate = duplicate or set()
    records = []
    row = 1
    for sample in df_meq.index:
        sample_id = str(sample)
        for column in df_meq.columns:
            ion = try_ion_key(column)
            if ion is None:
                continue
            key = (sample_id, ion)
            if key in drop:
                continue
            record = _make_record(
                df_meq, sample, sample_id, ion, column, sheet, file_sha256, row
            )
            records.append(record)
            row += 1
            if key in duplicate:
                records.append(
                    _make_record(
                        df_meq, sample, sample_id, ion, column, sheet, file_sha256, row
                    )
                )
                row += 1
    return TraceTable(records=tuple(records), file_sha256=file_sha256)


def _make_record(
    df_meq, sample, sample_id: str, ion: str, column, sheet: str, file_sha256: str, row: int
) -> CellTrace:
    value = df_meq.loc[sample, column]
    numeric = None
    status = "empty"
    if value is not None:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = None
        else:
            status = "non_numeric" if math.isnan(numeric) else "ok"
    column_index = list(df_meq.columns).index(column) + 2
    letter = _letter(column_index)
    address = f"{letter}{row}"
    return CellTrace(
        trace_id=trace_id_for(file_sha256, sheet, address),
        sample_id=sample_id,
        ion=ion,
        sheet=sheet,
        excel_row=row,
        excel_column=column_index,
        excel_column_letter=letter,
        cell_address=address,
        raw_text="" if value is None else str(value),
        parsed_value=numeric,
        parse_status=status,
        raw_unit="mg/L",
        mapping_source=str(column),
        mapping_method="exact",
        formula=None,
        cached_value=None,
    )