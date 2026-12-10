"""Shared duplicate matching and event-specific confirmation helpers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Iterable, Sequence

__all__ = [
    "MultipleMatchError",
    "DuplicateEventResolution",
    "duplicate_event_id",
    "match_all",
    "ensure_unique",
    "resolve_duplicate_events",
]


class MultipleMatchError(ValueError):
    """同一 ``(sample_id, ion)`` 命中多条记录，不能静默取第一条。"""

    def __init__(self, sample_id: object, ion: str, count: int, matches: Sequence | None = None):
        self.sample_id = str(sample_id)
        self.ion = ion
        self.count = count
        self.matches = tuple(matches or ())
        super().__init__(
            f"样品 {self.sample_id!r} 的 {ion} 命中 {count} 条记录；"
            "不得静默选择其中一条，请先处理重复/冲突来源"
        )


@dataclass(frozen=True)
class DuplicateEventResolution:
    """One user decision bound to a specific source duplicate event."""

    event_id: str
    sample_id: str
    ion: str
    selected_trace_id: str | None
    confirmed_by: str
    note: str = ""
    confirmed_at: str = ""

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("重复事件确认必须提供 event_id")
        if not self.confirmed_by or not str(self.confirmed_by).strip():
            raise ValueError("重复记录必须由用户确认：confirmed_by 不能为空")
        if self.selected_trace_id is not None and not isinstance(self.selected_trace_id, str):
            raise ValueError("selected_trace_id 必须是 trace_id 字符串或 None")
        if not self.confirmed_at:
            object.__setattr__(
                self,
                "confirmed_at",
                datetime.now().astimezone().isoformat(timespec="seconds"),
            )


def duplicate_event_id(
    sheet: str,
    sample_id: object,
    ion: str,
    conflicting_trace_ids: Iterable[str] = (),
    *,
    file_sha256: str | None = None,
) -> str:
    """Return a stable identity for one duplicate group, including its source."""
    trace_ids = tuple(sorted(str(item) for item in conflicting_trace_ids))
    source_hashes = tuple(sorted({item.split(":", 1)[0].lower() for item in trace_ids if ":" in item}))
    payload = {
        "source_hashes": source_hashes or ((file_sha256.lower(),) if file_sha256 else ()),
        "sheet": str(sheet),
        "sample_id": str(sample_id),
        "ion": str(ion),
        "conflicting_trace_ids": trace_ids,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "dup-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _event_id_for_table(trace_table, duplicate) -> str:
    return duplicate_event_id(
        duplicate.sheet,
        duplicate.sample_id,
        duplicate.ion,
        duplicate.conflicting_trace_ids,
        file_sha256=getattr(trace_table, "file_sha256", None),
    )


def match_all(records: Iterable, sample_id: object, ion: str) -> list:
    """返回指定 ``(sample_id, ion)`` 的全部记录。"""
    target = str(sample_id)
    return [
        record
        for record in records
        if str(getattr(record, "sample_id", None)) == target
        and getattr(record, "ion", None) == ion
    ]


def ensure_unique(matches: Sequence, sample_id: object, ion: str):
    """0 条→None；1 条→记录；多条→:class:`MultipleMatchError`。"""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    raise MultipleMatchError(sample_id, ion, len(matches), matches)


def _normalise_tables(trace_tables):
    if isinstance(trace_tables, Mapping):
        return "mapping", list(trace_tables.items())
    if isinstance(trace_tables, (tuple, list)):
        return "sequence", list(enumerate(trace_tables))
    return "single", [(None, trace_tables)]


def _resolution_events(event_records, resolutions):
    selected = {}
    for resolution in resolutions:
        event_id = getattr(resolution, "event_id", None)
        if event_id is not None:
            if event_id not in event_records:
                raise ValueError(f"确认项 event_id 不属于输入重复事件：{event_id!r}")
            duplicate, table_key, table = event_records[event_id]
        else:
            candidates = [
                (key, duplicate, table_key, table)
                for key, (duplicate, table_key, table) in event_records.items()
                if str(getattr(resolution, "sample_id", None)) == str(duplicate.sample_id)
                and getattr(resolution, "ion", None) == duplicate.ion
                and (
                    getattr(resolution, "sheet", None) is None
                    or getattr(resolution, "sheet") == duplicate.sheet
                )
                and (
                    getattr(resolution, "source_id", None) is None
                    or getattr(resolution, "source_id") == getattr(table, "file_sha256", None)
                )
            ]
            if len(candidates) != 1:
                raise ValueError(
                    "旧式重复确认无法唯一定位事件；请使用 DuplicateEventResolution(event_id=...)"
                )
            event_id, duplicate, table_key, table = candidates[0]

        if event_id in selected:
            raise ValueError(f"重复事件 {event_id!r} 被确认了多次")
        if str(getattr(resolution, "sample_id", None)) != str(duplicate.sample_id):
            raise ValueError(f"event_id {event_id!r} 与确认中的 sample_id 不匹配")
        if getattr(resolution, "ion", None) != duplicate.ion:
            raise ValueError(f"event_id {event_id!r} 与确认中的 ion 不匹配")
        chosen = getattr(resolution, "selected_trace_id", None)
        if chosen is not None and chosen not in duplicate.conflicting_trace_ids:
            raise ValueError(
                f"event_id {event_id!r} 选择的 trace_id {chosen!r} 不在冲突来源中"
            )
        selected[event_id] = (resolution, duplicate, table_key, table)
    return selected


def _apply_one_event(table, duplicate, resolution):
    """Use the frozen TraceTable API on a one-event view, preserving its records."""
    event_view = replace(table, duplicates=(duplicate,), resolutions=())
    resolved_view = event_view.resolve_duplicates([resolution], detection_report=None)
    return replace(
        table,
        resolutions=tuple(resolved_view.resolutions) + tuple(table.resolutions),
    )


def resolve_duplicate_events(trace_table, resolutions, detection_report=None):
    """Resolve only explicitly named events across one or more source tables.

    A mapping or sequence of TraceTables is useful when identical sample/ion keys
    occur on different sheets or in different workbooks. Legacy resolutions are
    accepted only when their sample/ion identifies exactly one event.
    """
    kind, table_items = _normalise_tables(trace_table)
    event_records = {}
    for table_key, table in table_items:
        for duplicate in getattr(table, "duplicates", ()):
            event_id = _event_id_for_table(table, duplicate)
            if event_id in event_records:
                raise ValueError(f"重复事件 event_id 冲突：{event_id!r}")
            event_records[event_id] = (duplicate, table_key, table)

    selected = _resolution_events(event_records, list(resolutions))
    updated_tables = {key: table for key, table in table_items}
    for event_id, (resolution, duplicate, table_key, table) in selected.items():
        updated_tables[table_key] = _apply_one_event(
            updated_tables[table_key], duplicate, resolution
        )
        if detection_report is not None:
            for error_type in ("DUPLICATE_SAMPLE_ION", "DUPLICATE_SAMPLE_ID"):
                detection_report.mark_resolved(
                    sheet=duplicate.sheet,
                    sample_id=duplicate.sample_id,
                    ion=duplicate.ion,
                    error_type=error_type,
                    confirmed_by=resolution.confirmed_by,
                    note=resolution.note,
                    event_id=event_id,
                )

    if kind == "single":
        return updated_tables[None]
    if kind == "mapping":
        return {key: updated_tables[key] for key, _ in table_items}
    return tuple(updated_tables[index] for index, _ in table_items)
