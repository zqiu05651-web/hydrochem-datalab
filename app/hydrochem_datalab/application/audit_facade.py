"""Only explicit public Stage 3C operations; no schema repair on project open."""
import sqlite3

from audit_trail.adapter import AuditAdapter
from audit_trail.store import AuditStore

from .errors import ProjectBlockedError


def checked_store(path):
    if not path.is_file():
        raise ProjectBlockedError("审计库缺失；禁止自动新建替代库")
    # sqlite3.Connection.__exit__ commits/rolls back; it does not close the handle.
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        if row != ("2",):
            raise ProjectBlockedError("审计库版本不匹配；禁止自动迁移")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        if not {"metadata", "events", "event_samples", "checkpoint_receipts"} <= tables or not {
            "one_start", "one_end", "run_lookup", "type_lookup", "time_lookup", "sample_lookup"
        } <= indexes:
            raise ProjectBlockedError("审计库结构不完整；禁止自动修复")
    finally:
        conn.close()
    store = AuditStore(path)
    chain = store.verify_audit_chain()
    if not chain.valid:
        raise ProjectBlockedError(f"审计链验证失败：{chain.error}")
    return store


def adapter_for(store, project, actor, batch_id=None):
    return AuditAdapter(store, project["audit_run_id"], actor=actor,
                        project_id=project["project_id"], batch_id=batch_id)
