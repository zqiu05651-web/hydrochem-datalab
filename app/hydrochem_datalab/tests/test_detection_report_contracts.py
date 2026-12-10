from __future__ import annotations

from detection_report import ConfirmationItem, DetectionReport


def _item(event_id: str) -> ConfirmationItem:
    return ConfirmationItem(
        error_type="DUPLICATE_SAMPLE_ION",
        message="duplicate source",
        sheet="Sheet1",
        sample_id="D01",
        ion="Na",
        event_id=event_id,
    )


def test_confirmation_item_preserves_legacy_positional_field_order():
    item = ConfirmationItem(
        "DUPLICATE_SAMPLE_ION",
        "duplicate source",
        "error",
        True,
        "Sheet1",
        "D01",
        "Na",
        ("B2", "B3"),
        ("trace-1", "trace-2"),
        True,
        "confirmed previously",
        "reviewer",
    )

    assert item.resolved is True
    assert item.resolution_note == "confirmed previously"
    assert item.confirmed_by == "reviewer"
    assert item.event_id is None


def test_detection_report_deduplicates_by_key_and_event_id():
    report = DetectionReport()
    first = _item("event-1")
    second = _item("event-2")

    assert report.add(first) is first
    assert report.add(_item("event-1")) is first
    report.add(second)

    assert len(report.items) == 2
    assert {item.event_id for item in report.items} == {"event-1", "event-2"}


def test_mark_resolved_returns_false_for_multiple_event_matches():
    report = DetectionReport(items=[_item("event-1"), _item("event-2")])

    resolved = report.mark_resolved(
        sheet="Sheet1",
        sample_id="D01",
        ion="Na",
        confirmed_by="reviewer",
    )

    assert resolved is False
    assert len(report.unresolved_items) == 2
