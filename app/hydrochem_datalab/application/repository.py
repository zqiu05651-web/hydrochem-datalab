"""Intent -> immutable candidate -> explicit completion audit -> current pointer.

This is deliberately not a distributed transaction or a recovery engine. Any
unclosed intent or inconsistent evidence blocks writes; evidence is preserved.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from uuid import uuid4

from . import storage
from .audit_facade import adapter_for, checked_store
from .errors import (ProjectBlockedError, PublicationError, StaleRevisionError, ValidationError)
from .locking import project_lock
from .models import CommandResult, ProjectView, SCHEMA_VERSION, SOFTWARE_VERSION

SOURCE_ROOT = Path(__file__).resolve().parents[1]


def software_identity():
    paths = list((SOURCE_ROOT / "application").glob("*.py"))
    paths.append(SOURCE_ROOT / "requirements-stage4-batch1.lock.txt")
    for baseline in SOURCE_ROOT.glob("BASELINE_*.json"):
        if baseline.name == "BASELINE_STAGE4.json":
            continue
        paths.append(baseline)
        data = storage.read_json(baseline)
        for key in ("files", "sha256", "stage1_sha256", "stage2a_sha256", "cross_stage_sha256"):
            paths.extend(SOURCE_ROOT / name for name in data.get(key, {}))
    return storage.digest_bytes(storage.canonical_bytes({
        path.relative_to(SOURCE_ROOT).as_posix(): storage.file_sha256(path)
        for path in sorted(set(paths))}))


class ProjectRepository:
    def __init__(self, path, actor):
        self.root = storage.local_path(path)
        if self.root.is_relative_to(SOURCE_ROOT) or SOURCE_ROOT.is_relative_to(self.root):
            raise ValidationError("运行项目必须位于源码目录之外，且不得包含源码目录")
        # Do not start a write that may hit legacy Windows MAX_PATH mid-publication.
        longest = self.root / "revisions" / ("0" * 36) / "raw" / (("0" * 64) + ".xlsm")
        if os.name == "nt" and len(str(longest).encode("utf-16-le")) // 2 >= 260:
            raise ValidationError("项目路径过长，请选择较短的本机目录，例如 C:\\HydroProjects\\皇甫川")
        if not isinstance(actor, str) or not actor.strip():
            raise ValidationError("请填写实际操作者")
        self.actor = actor.strip()
        self._fault = None

    @property
    def database_path(self):
        return self.root / "audit" / "audit.sqlite"

    def lock(self):
        return project_lock(self.root / ".write.lock")

    def _read_manifest(self, revision, expected_hash):
        storage.uuid_text(revision)
        path = self.root / "revisions" / revision / "manifest.json"
        if storage.file_sha256(path) != expected_hash:
            raise ProjectBlockedError("快照摘要不匹配")
        data = storage.read_json(path)
        if data["schema_version"] != SCHEMA_VERSION or data["revision_id"] != revision:
            raise ProjectBlockedError("快照 schema 或版本编号不匹配")
        return data

    def inspect(self):
        blockers, state, revision, project_id = [], None, None, None
        if self._fault:
            blockers.append(self._fault)
        try:
            if (self.root / ".write_blocked.json").exists():
                blockers.append("上次写入失败，需人工核查；不提供自动修复")
            if any(self.root.glob(".*.tmp")) or any((self.root / "intents").glob(".*.tmp")):
                blockers.append("发现未完成的临时记录，需人工核查")
            project = storage.read_json(self.root / "project.json")
            project_id = storage.uuid_text(project["project_id"])
            storage.uuid_text(project["audit_run_id"])
            if project["schema_version"] != SCHEMA_VERSION:
                raise ProjectBlockedError("未知项目 schema；禁止自动迁移")
            if project["software_identity"] != software_identity():
                raise ProjectBlockedError("项目所用代码身份已变化；只读核查，禁止静默重算")
            store = checked_store(self.database_path)
            events = {event.event_id: event for event in store.query_events()}
            if any(event.project_id != project_id or event.audit_run_id != project["audit_run_id"]
                   for event in events.values()):
                raise ProjectBlockedError("审计项目/运行身份不匹配")
            if any(event.event_type == "run_completed" for event in events.values()):
                blockers.append("审计运行已结束；批次1不提供重建运行功能")
            pointer = storage.read_json(self.root / "current.json")
            revision = pointer["revision_id"]
            if pointer["schema_version"] != SCHEMA_VERSION:
                raise ProjectBlockedError("未知指针 schema")
            cursor, expected = revision, pointer["manifest_sha256"]
            manifests, intent_ids = {}, set()
            while cursor is not None:
                if cursor in manifests:
                    raise ProjectBlockedError("快照父版本出现环")
                manifest = self._read_manifest(cursor, expected)
                manifests[cursor] = manifest
                if manifest["project_id"] != project_id:
                    raise ProjectBlockedError("快照项目身份不匹配")
                command = storage.uuid_text(manifest["command_id"])
                intent = storage.read_json(self.root / "intents" / (command + ".json"))
                for key in ("command_id", "project_id", "revision_id", "parent_revision_id",
                            "fingerprint", "terminal_event_id", "batch_id", "object_id"):
                    if manifest[key] != intent[key]:
                        raise ProjectBlockedError("意图与候选快照不一致：" + key)
                event = events[manifest["terminal_event_id"]]
                for key in ("command_id", "revision_id", "fingerprint"):
                    if event.details.get(key) != manifest[key]:
                        raise ProjectBlockedError("终结审计与快照不一致：" + key)
                if (event.details.get("manifest_sha256") != expected or event.status != "success" or
                        event.event_type != intent["terminal_type"] or
                        event.batch_id != intent["batch_id"] or event.object_id != intent["object_id"] or
                        tuple(event.sample_ids) != tuple(intent["sample_ids"])):
                    raise ProjectBlockedError("终结审计与候选摘要/业务上下文不一致")
                start = events[event.parent_event_id]
                if (start.event_type != intent["started_type"] or
                        start.details.get("command_id") != command):
                    raise ProjectBlockedError("开始审计与意图不一致")
                if cursor == revision and (pointer["terminal_event_id"] != event.event_id or
                                            pointer["terminal_event_hash"] != event.event_hash):
                    raise ProjectBlockedError("当前指针与审计终结证据不一致")
                for source in manifest["state"]["batches"].values():
                    path = storage.relative_file(self.root, source["source"]["path"])
                    if (storage.file_sha256(path) != source["source"]["sha256"] or
                            path.stat().st_size != source["source"]["size"]):
                        raise ProjectBlockedError("原件副本 SHA256/大小已变化")
                intent_ids.add(command)
                cursor, expected = manifest["parent_revision_id"], manifest["parent_manifest_sha256"]
            # Only validated current state becomes visible; unrelated orphan evidence blocks writes.
            state = copy.deepcopy(manifests[revision]["state"])
            disk_intents = {p.stem for p in (self.root / "intents").glob("*.json")}
            if disk_intents != intent_ids:
                blockers.append("存在未发布/未闭合意图，禁止所有写操作，请核查 intents 目录")
            revision_dirs = {p.name for p in (self.root / "revisions").iterdir() if p.is_dir()}
            if revision_dirs != set(manifests):
                blockers.append("存在未发布候选版本，禁止所有写操作")
        except Exception as exc:
            blockers.append(f"项目证据校验失败：{type(exc).__name__}：{exc}")
        return ProjectView(str(self.root), project_id, revision, not blockers,
                           tuple(blockers), state)

    def require_writable(self):
        view = self.inspect()
        if not view.writes_allowed:
            raise ProjectBlockedError("；".join(view.blockers))
        return view

    def _block(self, phase, error, business_error=None):
        self._fault = "写入失败，当前项目已锁写：" + phase
        lock_error = None
        try:
            marker = self.root / ".write_blocked.json"
            if not marker.exists():
                storage.write_new_json(marker, {"phase": phase, "error_type": type(error).__name__})
        except Exception as exc:
            lock_error = exc
        return PublicationError(phase, error, business_error=business_error, lock_error=lock_error)

    def publish(self, *, project, command_id, fingerprint, batch_id, object_id,
                started_type, terminal_type, build_state, expected_revision, initial=False,
                sample_ids=(), audit_details=None):
        """Caller holds the OS lock. No public API for arbitrary audited business calls."""
        command_id = storage.uuid_text(command_id)
        if initial:
            previous, parent_hash = None, None
            state = {"batches": {}}
        else:
            view = self.require_writable()
            old_intent = self.root / "intents" / (command_id + ".json")
            if old_intent.exists():
                intent = storage.read_json(old_intent)
                if intent["fingerprint"] != fingerprint:
                    raise ValidationError("同一 command_id 不得用于不同输入")
                return CommandResult(intent["revision_id"], command_id, intent["object_id"],
                                     (intent["terminal_event_id"],), reused=True)
            if expected_revision != view.revision_id:
                raise StaleRevisionError("页面版本已变化，请重新读取后提交")
            previous, state = view.revision_id, copy.deepcopy(view.state)
            parent_hash = storage.read_json(self.root / "current.json")["manifest_sha256"]
        revision, terminal_id = str(uuid4()), str(uuid4())
        participants = sorted(set(sample_ids))
        context_details = dict(audit_details or {})
        intent = dict(schema_version=SCHEMA_VERSION, command_id=command_id,
                      project_id=project["project_id"], revision_id=revision,
                      parent_revision_id=previous, fingerprint=fingerprint,
                      terminal_event_id=terminal_id, batch_id=batch_id, object_id=object_id,
                      sample_ids=participants, started_type=started_type, terminal_type=terminal_type)
        phase, business_error = "intent", None
        try:
            storage.atomic_json(self.root / "intents" / (command_id + ".json"), intent)
            phase = "audit_start"
            if initial:
                from audit_trail.store import AuditStore
                store = AuditStore(self.database_path)
            else:
                store = checked_store(self.database_path)
            adapter = adapter_for(store, project, self.actor, batch_id)
            start = adapter.record(started_type, status="started", object_type="command",
                                   object_id=object_id, sample_ids=participants,
                                   details={**context_details, "command_id": command_id,
                                            "phase": context_details.get("scope", "source_copy_only")})
            phase = "candidate"
            directory = self.root / "revisions" / revision
            directory.mkdir()
            try:
                state = build_state(state, directory, batch_id)
            except Exception as exc:
                business_error = exc
                phase = "business_failure_audit"
                adapter.record("operation_failed", status="failed", parent_event_id=start.event_id,
                               object_id=object_id, object_type="command", sample_ids=participants,
                               details={"command_id": command_id}, error={"category": type(exc).__name__})
                raise exc
            manifest = {**{k: intent[k] for k in (
                "schema_version", "project_id", "revision_id", "parent_revision_id", "command_id",
                "fingerprint", "terminal_event_id", "batch_id", "object_id")},
                "parent_manifest_sha256": parent_hash, "state": state}
            storage.write_new_json(directory / "manifest.json", manifest)
            manifest_hash = storage.file_sha256(directory / "manifest.json")
            phase = "audit_completion"
            terminal = adapter.record(terminal_type, parent_event_id=start.event_id,
                event_id=terminal_id, object_type="project" if initial else "source_workbook",
                object_id=object_id, sample_ids=participants,
                details={"scope": "project_creation" if initial else "source_copy_only",
                         "workbook_parsed": False, **context_details,
                         "command_id": command_id, "revision_id": revision,
                         "fingerprint": fingerprint, "manifest_sha256": manifest_hash,
                         })
            phase = "pointer"
            pointer = dict(schema_version=SCHEMA_VERSION, revision_id=revision,
                           manifest_sha256=manifest_hash, terminal_event_id=terminal.event_id,
                           terminal_event_hash=terminal.event_hash)
            storage.atomic_json(self.root / "current.json", pointer)
            return CommandResult(revision, command_id, object_id, (start.event_id, terminal.event_id))
        except Exception as exc:
            raise self._block(phase, exc, business_error) from exc
