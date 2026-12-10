"""Validated immutable audit input and storage envelopes; no business dependencies."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from collections.abc import Mapping
from types import MappingProxyType
from uuid import UUID, uuid4

GENESIS = "0" * 64
STATUSES = frozenset({"started", "success", "failed", "blocked"})
EVENT_TYPES = frozenset({
    "run_started", "run_completed", "project_created", "file_import_started",
    "file_imported", "file_import_failed", "data_batch_created", "data_batch_registered",
    "data_cleaning_started", "data_cleaning_completed", "data_cleaning_failed",
    "bdl_handling_recorded", "manual_confirmation_recorded", "data_pairing_started",
    "data_pairing_completed", "cbe_computation_started", "cbe_computation_completed",
    "cbe_computation_blocked", "quality_control_started", "quality_control_completed",
    "diagnostics_started", "diagnostics_completed", "report_export_started",
    "manual_confirmation_started",
    "report_exported", "audit_exported", "operation_failed", "layout_mapping_started",
    "layout_mapping_completed", "trace_build_started", "trace_build_completed",
})


class AuditOperationError(Exception):
    """Base error; callers must not downgrade to unaudited success."""


class AuditValidationError(AuditOperationError, ValueError): pass
class DuplicateAuditEventError(AuditOperationError): pass
class AuditEventNotFound(AuditOperationError, LookupError): pass
class AuditWriteError(AuditOperationError): pass
class AuditQueryError(AuditOperationError): pass
class AuditIntegrityError(AuditOperationError): pass


class AuditCommitAfterSuccessError(AuditOperationError):
    def __init__(self, audit_error):
        super().__init__("Business result exists, but audit completion was not committed")
        self.audit_error = audit_error


class AuditCommitAfterFailureError(AuditOperationError):
    def __init__(self, business_error, audit_error):
        super().__init__("Business operation and audit failure recording both failed")
        self.business_error, self.audit_error = business_error, audit_error


class AuditCheckpointError(AuditWriteError):
    def __init__(self, original_error, recovery_error=None):
        self.original_error, self.recovery_error = original_error, recovery_error
        self.state_uncertain = recovery_error is not None
        super().__init__("Checkpoint state uncertain; recovery failed" if self.state_uncertain
                         else "Checkpoint creation failed; prior state preserved")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def uuid_text(value):
    if not isinstance(value, str):
        raise AuditValidationError("UUID must be text")
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise AuditValidationError("Invalid UUID") from exc


def timestamp_text(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
    ):
        raise AuditValidationError("Timestamp must be UTC RFC3339")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat(
            timespec="microseconds").replace("+00:00", "Z")
    except ValueError as exc:
        raise AuditValidationError("Invalid timestamp") from exc


def hash_text(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
        raise AuditValidationError("Expected complete SHA256")
    return value.lower()


def _text(value, *, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > 4096 or (required and not value.strip()):
        raise AuditValidationError("Invalid/empty/overlong text")
    return value


_SECRET_KEY = re.compile(r"password|passwd|secret|apikey|accesstoken|refreshtoken|authorization|cookie|credential", re.I)
_SECRET_VALUE = re.compile(r"(?:sk-[A-Za-z0-9_-]{16,}|Bearer\s+\S+|-----BEGIN .*PRIVATE KEY-----)", re.I)


def _freeze(value, depth=0):
    if depth > 8:
        raise AuditValidationError("JSON depth exceeds 8")
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            _text(key, required=True)
            if _SECRET_KEY.search(re.sub(r"[^a-zA-Z0-9]", "", key)):
                raise AuditValidationError("Sensitive field refused")
            result[key] = _freeze(item, depth + 1)
        return MappingProxyType(result)
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(x, depth + 1) for x in value)
    if isinstance(value, str):
        _text(value)
        if _SECRET_VALUE.search(value):
            raise AuditValidationError("Credential-like value refused")
        return value
    if value is None or type(value) in (bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise AuditValidationError("Only finite structured JSON values are supported")


def plain(value):
    if isinstance(value, Mapping): return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)): return [plain(v) for v in value]
    return value


def canonical(value):
    try:
        return json.dumps(plain(value), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise AuditValidationError("Invalid JSON") from exc


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, kw_only=True)
class AuditEvent:
    audit_run_id: str
    event_type: str
    actor: str
    action: str
    status: str
    event_id: str = field(default_factory=lambda: str(uuid4()))
    timestamp: str = field(default_factory=utc_now)
    project_id: str | None = None
    batch_id: str | None = None
    sample_ids: tuple[str, ...] = ()
    object_type: str | None = None
    object_id: str | None = None
    parent_event_id: str | None = None
    input_hashes: Mapping = field(default_factory=dict)
    output_hashes: Mapping = field(default_factory=dict)
    software_version: str | None = None
    rule_versions: Mapping = field(default_factory=dict)
    quality_report_run_id: str | None = None
    diagnostic_report_run_id: str | None = None
    details: Mapping = field(default_factory=dict)
    error: Mapping | None = None

    def __post_init__(self):
        for name in ("event_id", "audit_run_id"):
            object.__setattr__(self, name, uuid_text(getattr(self, name)))
        if self.parent_event_id is not None:
            object.__setattr__(self, "parent_event_id", uuid_text(self.parent_event_id))
        object.__setattr__(self, "timestamp", timestamp_text(self.timestamp))
        if self.event_type not in EVENT_TYPES or self.status not in STATUSES:
            raise AuditValidationError("Unknown event type or status")
        expected = ("started" if self.event_type.endswith("_started") else
                    "blocked" if self.event_type.endswith("_blocked") else
                    "failed" if self.event_type.endswith("_failed") else None)
        if expected and self.status != expected:
            raise AuditValidationError("Event type/status conflict")
        if self.event_type == "run_completed" and self.status == "started":
            raise AuditValidationError("Run completion requires a final status")
        if not expected and self.event_type != "run_completed" and self.status != "success":
            raise AuditValidationError("Recorded/completed events require success status")
        for name in ("actor", "action"):
            _text(getattr(self, name), required=True)
        for name in ("project_id", "batch_id", "object_type", "object_id", "software_version",
                     "quality_report_run_id", "diagnostic_report_run_id"):
            _text(getattr(self, name))
        if not isinstance(self.sample_ids, (list, tuple)):
            raise AuditValidationError("sample_ids must be a list/tuple")
        for sample in self.sample_ids: _text(sample, required=True)
        object.__setattr__(self, "sample_ids", tuple(sorted(set(self.sample_ids))))
        for name in ("details", "error", "input_hashes", "output_hashes", "rule_versions"):
            value = getattr(self, name)
            if name == "error" and value is None: continue
            if not isinstance(value, Mapping): raise AuditValidationError("Expected JSON object")
            if name.endswith("hashes"):
                value = {k: hash_text(v) for k, v in value.items()}
            value = _freeze(value)
            if name in ("details", "error") and len(canonical(value).encode("utf-8")) > (8192 if name == "error" else 65536):
                raise AuditValidationError("JSON field exceeds byte limit")
            object.__setattr__(self, name, value)
        # Apply credential checks to all strings, not only details.
        _freeze(self.to_dict(), depth=-1)

    def to_dict(self):
        return {f.name: plain(getattr(self, f.name)) for f in fields(AuditEvent)}

    @classmethod
    def from_dict(cls, value):
        allowed = {f.name for f in fields(AuditEvent)}
        if not isinstance(value, Mapping) or set(value) - allowed:
            raise AuditValidationError("Unknown or caller-forged storage fields")
        try: return cls(**value)
        except TypeError as exc: raise AuditValidationError("Missing event fields") from exc


@dataclass(frozen=True)
class StoredAuditEvent:
    event: AuditEvent
    sequence: int
    previous_event_hash: str
    event_hash: str

    def to_dict(self):
        return {**self.event.to_dict(), "sequence": self.sequence,
                "previous_event_hash": self.previous_event_hash, "event_hash": self.event_hash}

    def __getattr__(self, name):
        return getattr(self.event, name)


@dataclass(frozen=True)
class AuditVerificationResult:
    valid: bool
    event_count: int
    head_hash: str
    sequence: int | None = None
    event_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class AuditCheckpoint:
    checkpoint_id: str
    database_id: str
    sequence: int
    event_count: int
    head_hash: str
    timestamp: str
    full_export_sha256: str | None = None

    def to_dict(self): return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True)
class CheckpointVerificationResult:
    status: str
    checkpoint: AuditCheckpoint
    chain: AuditVerificationResult
    export_status: str = 'not_supplied'


@dataclass(frozen=True)
class FullAuditExportResult:
    path: str
    event_count: int
    head_hash: str
    sha256: str
    partial: bool = False


@dataclass(frozen=True)
class AuditExcerptResult:
    path: str
    event_count: int
    sha256: str
    partial: bool = True
    full_chain_verified: bool = False
