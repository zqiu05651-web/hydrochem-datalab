"""阶段2的"检测报告"容器：集中登记需要人工确认的问题。

为什么只有这么小
----------------
阶段2a 已有 `LayoutReport`（版面）与 `ColumnMappingReport`（列映射），
但**没有一个跨模块的确认项汇总**。重复样品编号（同表同一样品同一离子对应多个
单元格）必须在进入计算前被人工确认，因此这里只增加一个最小的兼容容器：
``ConfirmationItem`` + ``DetectionReport``，不改动已有两个报告的结构。

状态语义（与阶段2a修复要求一致）
--------------------------------
1. 没有发现问题 → ``blocking_reasons`` 为空，可直接计算；
2. 发现问题、尚未确认 → ``blocking_reasons`` 非空，验证/CBE 入口必须拒绝；
3. 用户确认并完成映射处理后 → 通过 ``mark_resolved()`` 标为已解决，才放行。
本模块不会自动确认任何事项。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from core.duplicate_utils import duplicate_event_id

__all__ = ["ConfirmationItem", "DetectionReport"]


@dataclass(frozen=True)
class ConfirmationItem:
    """一条需要人工确认的问题。"""

    error_type: str
    message: str
    severity: str = "error"
    requires_manual_confirmation: bool = True
    sheet: Optional[str] = None
    sample_id: Optional[str] = None
    ion: Optional[str] = None
    conflicting_cells: tuple[str, ...] = ()
    conflicting_trace_ids: tuple[str, ...] = ()
    resolved: bool = False
    resolution_note: str = ""
    confirmed_by: str = ""
    event_id: Optional[str] = None

    def key(self) -> tuple:
        return (self.sheet, self.sample_id, self.ion, self.error_type)

    def to_dict(self) -> dict:
        return {
            "error_type": self.error_type,
            "severity": self.severity,
            "message": self.message,
            "requires_manual_confirmation": self.requires_manual_confirmation,
            "sheet": self.sheet,
            "sample_id": self.sample_id,
            "ion": self.ion,
            "conflicting_cells": list(self.conflicting_cells),
            "conflicting_trace_ids": list(self.conflicting_trace_ids),
            "event_id": self.event_id,
            "resolved": self.resolved,
            "resolution_note": self.resolution_note,
            "confirmed_by": self.confirmed_by,
        }

    @classmethod
    def from_issue(cls, issue: Any) -> "ConfirmationItem":
        """把结构化问题对象（如 ``DuplicateSampleError``）转成确认项。"""
        if isinstance(issue, ConfirmationItem):
            return issue
        data = issue.to_dict() if hasattr(issue, "to_dict") else {}
        return cls(
            error_type=str(
                data.get("error_type")
                or getattr(issue, "error_type", type(issue).__name__)
            ),
            message=str(data.get("message") or getattr(issue, "message", str(issue))),
            severity=str(data.get("severity") or getattr(issue, "severity", "error")),
            requires_manual_confirmation=bool(
                data.get(
                    "requires_manual_confirmation",
                    getattr(issue, "requires_manual_confirmation", True),
                )
            ),
            sheet=data.get("sheet", getattr(issue, "sheet", None)),
            sample_id=data.get("sample_id", getattr(issue, "sample_id", None)),
            ion=data.get("ion", getattr(issue, "ion", None)),
            conflicting_cells=tuple(
                data.get("conflicting_cells")
                or getattr(issue, "conflicting_cells", ())
                or ()
            ),
            conflicting_trace_ids=tuple(
                data.get("conflicting_trace_ids")
                or getattr(issue, "conflicting_trace_ids", ())
                or ()
            ),
            event_id=(
                data.get("event_id")
                or getattr(issue, "event_id", None)
                or (
                    duplicate_event_id(
                        data.get("sheet", getattr(issue, "sheet", None)) or "",
                        data.get("sample_id", getattr(issue, "sample_id", None)) or "",
                        data.get("ion", getattr(issue, "ion", None)) or "",
                        data.get("conflicting_trace_ids")
                        or getattr(issue, "conflicting_trace_ids", ())
                        or (),
                    )
                    if str(
                        data.get("error_type")
                        or getattr(issue, "error_type", type(issue).__name__)
                    ).startswith("DUPLICATE_SAMPLE_")
                    and (
                        data.get("conflicting_trace_ids")
                        or getattr(issue, "conflicting_trace_ids", ())
                    )
                    else None
                )
            ),
        )


@dataclass
class DetectionReport:
    """确认项汇总。"""

    items: list = field(default_factory=list)

    def add(self, issue: Any) -> ConfirmationItem:
        """登记一个问题；重复登记同一个 key 时保留第一条。"""
        item = ConfirmationItem.from_issue(issue)
        if any(
            existing.key() == item.key() and existing.event_id == item.event_id
            for existing in self.items
        ):
            return next(
                existing
                for existing in self.items
                if existing.key() == item.key() and existing.event_id == item.event_id
            )
        self.items.append(item)
        return item

    def extend(self, issues: Iterable[Any]) -> None:
        for issue in issues:
            self.add(issue)

    def mark_resolved(
        self,
        *,
        sheet: Optional[str],
        sample_id: Optional[str],
        ion: Optional[str],
        error_type: str = "DUPLICATE_SAMPLE_ION",
        confirmed_by: str,
        note: str = "",
        event_id: Optional[str] = None,
    ) -> bool:
        """由用户确认后调用；返回是否找到对应确认项（找不到返回 False，不新建）。"""
        if not confirmed_by or not str(confirmed_by).strip():
            raise ValueError("mark_resolved 必须给出确认人 confirmed_by，不能自动确认")
        key = (sheet, sample_id, ion, error_type)
        matches = [
            index
            for index, item in enumerate(self.items)
            if item.key() == key and (event_id is None or item.event_id == event_id)
        ]
        if not matches and event_id is not None:
            matches = [
                index
                for index, item in enumerate(self.items)
                if item.key() == key and item.event_id is None
            ]
        if len(matches) != 1:
            return False
        index = matches[0]
        item = self.items[index]
        self.items[index] = ConfirmationItem(
            **{
                **item.__dict__,
                "resolved": True,
                "confirmed_by": confirmed_by,
                "resolution_note": note,
                "event_id": item.event_id or event_id,
            }
        )
        return True

    @property
    def unresolved_items(self) -> tuple[ConfirmationItem, ...]:
        return tuple(item for item in self.items if not item.resolved)

    @property
    def blocking_reasons(self) -> tuple[str, ...]:
        """仍未解决、且 severity=error 的确认项（这些会阻止计算）。"""
        return tuple(
            f"[{item.error_type}] {item.message}"
            for item in self.unresolved_items
            if item.severity == "error" and item.requires_manual_confirmation
        )

    @property
    def requires_manual_confirmation(self) -> bool:
        return bool(self.blocking_reasons)

    @property
    def is_ready_for_computation(self) -> bool:
        return not self.requires_manual_confirmation

    def to_dict(self) -> dict:
        return {
            "items": [item.to_dict() for item in self.items],
            "unresolved_count": len(self.unresolved_items),
            "requires_manual_confirmation": self.requires_manual_confirmation,
            "blocking_reasons": list(self.blocking_reasons),
        }
