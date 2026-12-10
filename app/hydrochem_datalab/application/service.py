"""Batch 1 project, read-only Excel import and explicit application mapping only."""
from __future__ import annotations

import copy
import os
from pathlib import Path
import shutil
import stat
from uuid import uuid4

from . import storage
from .audit_facade import checked_store
from .errors import ValidationError
from .models import PENDING_STEPS, SCHEMA_VERSION, SOFTWARE_VERSION
from .repository import ProjectRepository, software_identity
from . import importing
from .errors import StaleRevisionError, ProjectBlockedError


class ProjectService:
    def __init__(self, path, *, actor):
        self.repository = ProjectRepository(path, actor)

    @classmethod
    def create_project(cls, path, *, actor, command_id):
        storage.uuid_text(command_id)
        service = cls(path, actor=actor)
        root = service.repository.root
        if root.exists() and any(root.iterdir()):
            raise ValidationError("新项目目录必须为空；已有项目请用 open_project")
        root.mkdir(parents=True, exist_ok=True)
        with service.repository.lock():
            # A second creator may have passed the pre-lock empty check.
            if any(p.name != ".write.lock" for p in root.iterdir()):
                raise ValidationError("目录已被另一个创建操作使用")
            for name in ("intents", "revisions", "audit"):
                (root / name).mkdir()
            project = dict(schema_version=SCHEMA_VERSION, project_id=str(uuid4()),
                           audit_run_id=str(uuid4()), software_version=SOFTWARE_VERSION,
                           software_identity=software_identity(), created_by=actor.strip())
            try:
                storage.write_new_json(root / "project.json", project)
            except Exception as exc:
                raise service.repository._block("project_metadata", exc) from exc
            fingerprint = storage.digest_bytes(storage.canonical_bytes({"operation": "create_project"}))
            service.repository.publish(project=project, command_id=command_id, fingerprint=fingerprint,
                batch_id=None, object_id=project["project_id"], started_type="run_started",
                terminal_type="project_created", expected_revision=None, initial=True,
                build_state=lambda state, directory, batch: {
                    "batches": {}, "steps": {step: "not_implemented" for step in PENDING_STEPS}})
        return service

    @classmethod
    def open_project(cls, path, *, actor):
        # Does not create directories, missing databases or migrate old schemas.
        return cls(path, actor=actor)

    def get_project_view(self):
        return self.repository.inspect()

    def register_source(self, source_path, *, command_id, expected_revision, batch_id=None):
        """Preserve original bytes, not a claim that Excel parsing/import has passed.

        No layout detection, column mapping, cleaning, confirmation or calculation
        is wired in this pre-header part of batch 1.
        """
        source = storage.local_path(source_path)
        storage.uuid_text(command_id)
        if not source.is_file() or source.suffix.lower() not in (".xlsx", ".xlsm", ".xls"):
            raise ValidationError("请选择存在的 .xlsx/.xlsm/.xls 文件；本步仅保存原件副本")
        if source.is_relative_to(self.repository.root):
            raise ValidationError("请选择项目外原始文件，不重复导入项目内部副本")
        if batch_id is not None:
            storage.uuid_text(batch_id)
        source_hash, source_size = storage.file_sha256(source), source.stat().st_size
        fingerprint = storage.digest_bytes(storage.canonical_bytes(dict(
            operation="register_source", file_sha256=source_hash, filename=source.name,
            size=source_size, explicit_batch_id=batch_id)))
        with self.repository.lock():
            view = self.repository.require_writable()
            # The same command is checked by publish before stale revision detection.
            if not (self.repository.root / "intents" / (command_id + ".json")).exists():
                if view.revision_id != expected_revision:
                    from .errors import StaleRevisionError
                    raise StaleRevisionError("页面版本已变化，请重新读取后提交")
                if batch_id is None:
                    for batch in view.state["batches"].values():
                        if batch["source_fingerprint"] == fingerprint:
                            from .models import CommandResult
                            return CommandResult(view.revision_id, batch["registration_command_id"],
                                batch["source"]["sha256"], (batch["terminal_event_id"],), reused=True)
                elif batch_id in view.state["batches"]:
                    raise ValidationError("批次编号已存在；不得覆盖已有批次")
            actual_batch = batch_id or str(uuid4())
            project = storage.read_json(self.repository.root / "project.json")

            def build(state, directory, batch):
                raw = directory / "raw"
                raw.mkdir()
                target = raw / (source_hash + source.suffix.lower())
                with source.open("rb") as inp, target.open("xb") as out:
                    shutil.copyfileobj(inp, out)
                    out.flush()
                    os.fsync(out.fileno())
                if (storage.file_sha256(target) != source_hash or
                        storage.file_sha256(source) != source_hash or target.stat().st_size != source_size):
                    raise ValidationError("复制期间原文件变化或副本摘要不一致，未发布")
                target.chmod(stat.S_IREAD)
                intent = storage.read_json(self.repository.root / "intents" / (command_id + ".json"))
                state["batches"][batch] = {
                    "batch_id": batch, "source_fingerprint": fingerprint,
                    "registration_command_id": command_id, "terminal_event_id": intent["terminal_event_id"],
                    "source": {"path": target.relative_to(self.repository.root).as_posix(),
                               "filename": source.name, "sha256": source_hash, "size": source_size},
                    "source_registration_status": "source_registered_not_parsed",
                    "steps": {step: "not_implemented" for step in PENDING_STEPS}}
                return state

            return self.repository.publish(project=project, command_id=command_id, fingerprint=fingerprint,
                batch_id=actual_batch, object_id=source_hash, started_type="file_import_started",
                terminal_type="data_batch_registered", expected_revision=expected_revision,
                build_state=build)

    def query_audit(self, *, batch_id=None, sample_id=None, object_id=None):
        project = storage.read_json(self.repository.root / "project.json")
        events = checked_store(self.repository.database_path).query_events(
            project_id=project["project_id"], batch_id=batch_id, sample_id=sample_id)
        # Object filtering precedes any future pagination; no invented SQL argument.
        return tuple(copy.deepcopy(event.to_dict()) for event in events
                     if object_id is None or event.object_id == object_id)

    def _batch(self, batch_id, *, writable=False):
        view = self.repository.require_writable() if writable else self.get_project_view()
        if view.state is None:
            raise ProjectBlockedError("项目证据校验失败，无法读取批次：" + "；".join(view.blockers))
        if batch_id not in view.state["batches"]:
            raise ValidationError("批次不存在，请刷新页面重新选择")
        return view, view.state["batches"][batch_id]

    def list_source_sheets(self, batch_id):
        """Read-only preview; no automatic audit writes on Streamlit rerun."""
        from io_excel import read_workbook, ExcelReadError
        _, batch = self._batch(batch_id)
        path = storage.relative_file(self.repository.root, batch["source"]["path"])
        try:
            return read_workbook(path).sheet_names
        except ExcelReadError as exc:
            raise ValidationError(f"不能读取Excel：{exc}") from exc

    def parse_source(self, batch_id, sheet_name, *, command_id, expected_revision):
        storage.uuid_text(command_id)
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            fingerprint = storage.digest_bytes(storage.canonical_bytes({"operation": "parse_source_v1",
                "file": batch["source"]["sha256"], "batch_id": batch_id, "sheet": sheet_name}))
            prior = batch.get("import_parse")
            same_command = self.repository.root / "intents" / (command_id + ".json")
            if not same_command.exists():
                if view.revision_id != expected_revision:
                    raise StaleRevisionError("页面版本已变化，请刷新后再解析")
                if prior and prior["fingerprint"] == fingerprint:
                    from .models import CommandResult
                    return CommandResult(view.revision_id, prior["command_id"], fingerprint,
                                         (prior["terminal_event_id"],), reused=True)
                # Validate a user sheet selection before creating a write intent.
                if sheet_name not in self.list_source_sheets(batch_id):
                    raise ValidationError("工作表不存在；请从列表中明确选择")
            project = storage.read_json(self.repository.root / "project.json")
            def build(state, directory, actual_batch):
                item = state["batches"][actual_batch]
                snapshot = importing.read_snapshot(
                    storage.relative_file(self.repository.root, item["source"]["path"]),
                    sheet_name, filename=item["source"]["filename"])
                if snapshot["file_sha256"] != item["source"]["sha256"]:
                    raise ValidationError("读取时源副本摘要发生变化，未发布")
                intent = storage.read_json(self.repository.root / "intents" / (command_id + ".json"))
                item["import_parse"] = {"fingerprint": fingerprint, "command_id": command_id,
                    "terminal_event_id": intent["terminal_event_id"], "snapshot": snapshot}
                item["steps"]["import_parse"] = "completed"
                item["steps"]["mapping"] = "awaiting_confirmation"
                if "import_mapping" in item:
                    item["invalidated_mapping"] = item.pop("import_mapping")
                    item["invalidated_mapping"]["status"] = "invalidated"
                return state
            return self.repository.publish(project=project, command_id=command_id,
                fingerprint=fingerprint, batch_id=batch_id, object_id=fingerprint,
                started_type="file_import_started", terminal_type="file_imported",
                expected_revision=expected_revision, build_state=build,
                audit_details={"scope": "import_parse", "sheet": sheet_name,
                               "workbook_parsed": True, "samples": "not_yet_manually_mapped"})

    def get_import_view(self, batch_id):
        view, batch = self._batch(batch_id)
        if "import_parse" not in batch:
            raise ValidationError("请先明确选择工作表并解析")
        return {"revision_id": view.revision_id, "snapshot": batch["import_parse"]["snapshot"],
                "mapping": batch.get("import_mapping")}

    @staticmethod
    def get_import_options():
        return {"fields": importing.FIELDS, "reference_headers": importing.REFERENCE_HEADERS,
                "bulk_units": ("mg/L", "mmol/L", "meq/L"),
                "basis_types": ("原始检测记录", "实验室说明", "用户核对")}

    def preview_mapping(self, batch_id, settings, *, column_fields=None):
        return importing.propose(self.get_import_view(batch_id)["snapshot"], settings,
                                 column_fields=column_fields)

    def check_mapping(self, batch_id, settings, column_fields, decisions):
        data = self.get_import_view(batch_id)
        proposal = importing.propose(data["snapshot"], settings, column_fields=column_fields)
        return importing.confirm(data["snapshot"], proposal, decisions, actor=self.repository.actor)

    def confirm_mapping(self, batch_id, settings, column_fields, decisions, *, command_id, expected_revision):
        storage.uuid_text(command_id)
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            # Rebuild from authoritative snapshot, never trust a browser-supplied report.
            mapping = self.check_mapping(batch_id, settings, column_fields, decisions)
            fingerprint = storage.digest_bytes(storage.canonical_bytes({"operation": "confirm_import_mapping_v1",
                "batch_id": batch_id, "parse": batch["import_parse"]["fingerprint"], "mapping": mapping}))
            prior = batch.get("import_mapping")
            if not (self.repository.root / "intents" / (command_id + ".json")).exists():
                if expected_revision != view.revision_id:
                    raise StaleRevisionError("页面版本已变化，请刷新后重新确认")
                if prior and prior["fingerprint"] == fingerprint:
                    from .models import CommandResult
                    return CommandResult(view.revision_id, prior["command_id"], fingerprint,
                                         (prior["terminal_event_id"],), reused=True)
            project = storage.read_json(self.repository.root / "project.json")
            def build(state, directory, actual_batch):
                intent = storage.read_json(self.repository.root / "intents" / (command_id + ".json"))
                state["batches"][actual_batch]["import_mapping"] = {**mapping,
                    "fingerprint": fingerprint, "command_id": command_id,
                    "terminal_event_id": intent["terminal_event_id"]}
                state["batches"][actual_batch]["steps"]["mapping"] = "completed"
                return state
            return self.repository.publish(project=project, command_id=command_id,
                fingerprint=fingerprint, batch_id=batch_id, object_id=fingerprint,
                started_type="manual_confirmation_started", terminal_type="manual_confirmation_recorded",
                expected_revision=expected_revision, build_state=build, sample_ids=mapping["sample_ids"],
                audit_details={"scope": "import_mapping", "confirmation_type": "import_mapping_only",
                    "reason": decisions["reason"], "basis_type": decisions["basis_type"],
                    "sheet": batch["import_parse"]["snapshot"]["sheet"],
                    "workbook_parsed": True, "formal_gate_affected": False,
                    "included_row_count": len(mapping["included_rows"]),
                    "distinct_sample_id_count": len(mapping["sample_ids"]),
                    "duplicate_sample_ids": mapping["duplicate_sample_ids"],
                    "excluded_row_count": len(mapping["excluded_rows"])})

    def get_cell_details(self, batch_id, row, column):
        data = self.get_import_view(batch_id)
        snapshot = data["snapshot"]
        importing._integer(row, "行", snapshot["max_row"])
        importing._integer(column, "列", snapshot["max_column"])
        cell = snapshot["cells"][row-1][column-1]
        return {**cell, "file": snapshot["filename"], "file_sha256": snapshot["file_sha256"],
                "sheet": snapshot["sheet"], "trace_id": None,
                "source_ref": f"{snapshot['file_sha256'][:12]}:{snapshot['sheet']}!{cell['address']}",
                "trace_status": "仅原始坐标；正式TraceTable属于未批准的批次2",
                "bdl_status": "本批未解析BDL，保留原始文本",
                "audit_event_ids_scope": "批次上下文事件，非当前单元格专属完整审计",
                "audit_event_ids": [e["event_id"] for e in self.query_audit(batch_id=batch_id)]}
