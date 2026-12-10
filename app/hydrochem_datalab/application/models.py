"""Detached read models. No mutable frozen business object crosses this boundary."""
from dataclasses import dataclass

SCHEMA_VERSION = 1
SOFTWARE_VERSION = "stage4-batch1-import-0.2.1"
PENDING_STEPS = ("import_parse", "mapping", "traces", "cleaning", "pairing", "cbe", "qc", "diagnostics")


@dataclass(frozen=True)
class ProjectView:
    path: str
    project_id: str | None
    revision_id: str | None
    writes_allowed: bool
    blockers: tuple[str, ...]
    state: dict | None


@dataclass(frozen=True)
class CommandResult:
    revision_id: str
    command_id: str
    object_id: str
    audit_event_ids: tuple[str, ...]
    reused: bool = False
    outcome: str = "published"
