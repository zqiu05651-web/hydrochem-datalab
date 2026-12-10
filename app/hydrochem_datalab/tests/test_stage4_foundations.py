"""Batch 1 pre-header foundation regression; import parsing is not claimed."""
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

import pytest
from openpyxl import Workbook

from application import ProjectService
from application import storage
from application.errors import ProjectBlockedError, PublicationError, StaleRevisionError, ValidationError
from application.locking import project_lock
from audit_trail.adapter import AuditAdapter

ROOT = Path(__file__).resolve().parents[1]


def command():
    return str(uuid4())


@pytest.fixture
def runtime():
    # Keep runtime data outside the source project; include Unicode and spaces.
    path = Path(tempfile.mkdtemp(prefix="stage4 中文 空格 ", dir=tempfile.gettempdir()))
    try:
        yield path
    finally:
        for item in path.rglob("*"):
            if item.is_file():
                item.chmod(stat.S_IREAD | stat.S_IWRITE)
        shutil.rmtree(path)


@pytest.fixture
def service(runtime):
    return ProjectService.create_project(runtime / "科研 项目 皇甫川", actor="测试操作者", command_id=command())


@pytest.fixture
def source(runtime):
    path = runtime / "皇甫川 脱敏合成样例.xlsx"
    workbook = Workbook()
    workbook.active.append(["样品编号", "Na", "Cl"])
    workbook.active.append(["合成001", "<检出限", None])
    workbook.active.append(["平均值", "=1+2", -3])
    workbook.save(path)
    return path


def register(service, source, *, command_id=None, expected_revision=None, batch_id=None):
    view = service.get_project_view()
    return service.register_source(source, command_id=command_id or command(),
        expected_revision=expected_revision or view.revision_id, batch_id=batch_id)


def test_create_reopen_detached_state_and_project_events(service):
    view = service.get_project_view()
    assert view.writes_allowed and view.state["batches"] == {}
    assert set(view.state["steps"].values()) == {"not_implemented"}
    view.state["batches"]["not-persisted"] = {}
    before = service.query_audit()
    reopened = ProjectService.open_project(view.path, actor="另一个操作者")
    assert reopened.get_project_view().state["batches"] == {}
    assert reopened.query_audit() == before
    assert [event["event_type"] for event in before] == ["run_started", "project_created"]
    assert all(event["sample_ids"] == [] and event["batch_id"] is None for event in before)


def test_chinese_path_and_filename_raw_copy_is_immutable_and_unparsed(service, source):
    original_sha = storage.file_sha256(source)
    result = register(service, source)
    view = service.get_project_view()
    assert view.writes_allowed
    batch_id, batch = next(iter(view.state["batches"].items()))
    copied = Path(view.path) / batch["source"]["path"]
    assert batch["source"]["filename"] == source.name
    assert storage.file_sha256(copied) == storage.file_sha256(source) == original_sha
    assert not copied.stat().st_mode & stat.S_IWRITE
    assert batch["source_registration_status"] == "source_registered_not_parsed"
    assert set(batch["steps"].values()) == {"not_implemented"}
    events = service.query_audit(batch_id=batch_id)
    assert [event["event_type"] for event in events] == ["file_import_started", "data_batch_registered"]
    assert all(event["object_id"] == original_sha and event["sample_ids"] == [] for event in events)
    assert events[-1]["details"]["workbook_parsed"] is False
    assert result.revision_id == view.revision_id
    assert service.query_audit(sample_id="合成001") == ()


def test_repeat_same_command_or_same_file_does_not_publish_or_audit_again(service, source):
    old_revision = service.get_project_view().revision_id
    cmd = command()
    first = register(service, source, command_id=cmd, expected_revision=old_revision)
    events = service.query_audit()
    same_command = register(service, source, command_id=cmd, expected_revision=old_revision)
    new_command = register(service, source)
    assert same_command.reused and new_command.reused
    assert first.revision_id == same_command.revision_id == new_command.revision_id
    assert service.query_audit() == events
    assert len(service.get_project_view().state["batches"]) == 1


def test_same_command_different_input_is_rejected(service, source):
    cmd = command()
    register(service, source, command_id=cmd)
    source.write_bytes(source.read_bytes() + b"different")
    events = service.query_audit()
    with pytest.raises(ValidationError, match="不同输入"):
        register(service, source, command_id=cmd)
    assert service.query_audit() == events and service.get_project_view().writes_allowed


def test_stale_page_is_rejected_without_side_effects(service, source):
    old_revision = service.get_project_view().revision_id
    register(service, source)
    count = len(service.query_audit())
    with pytest.raises(StaleRevisionError):
        service.register_source(source, command_id=command(), expected_revision=old_revision)
    assert len(service.query_audit()) == count and service.get_project_view().writes_allowed


def test_explicit_batches_are_isolated_for_same_file(service, source):
    batch_ids = (command(), command())
    for batch_id in batch_ids:
        register(service, source, batch_id=batch_id)
    assert set(service.get_project_view().state["batches"]) == set(batch_ids)
    for batch_id in batch_ids:
        events = service.query_audit(batch_id=batch_id)
        assert len(events) == 2 and {event["batch_id"] for event in events} == {batch_id}
        assert all(event["sample_ids"] == [] for event in events)


def test_pointer_short_locks_retry_and_then_publish(service, source, monkeypatch):
    original = storage.os.replace
    old_pointer = (service.repository.root / "current.json").read_bytes()
    attempts = 0

    def simulated_lock(src, dst):
        nonlocal attempts
        if Path(dst).name == "current.json":
            attempts += 1
            if attempts < 3:
                assert Path(dst).read_bytes() == old_pointer
                raise PermissionError("模拟 Windows 临时占用")
        return original(src, dst)

    monkeypatch.setattr(storage.os, "replace", simulated_lock)
    result = register(service, source)
    assert attempts == 3 and result.revision_id == service.get_project_view().revision_id
    assert service.get_project_view().writes_allowed


def test_permanent_pointer_lock_preserves_old_pointer_and_locks_reopened_project(service, source, monkeypatch):
    original = storage.os.replace
    root = service.repository.root
    old_pointer = (root / "current.json").read_bytes()
    attempts = 0

    def permanently_occupied(src, dst):
        nonlocal attempts
        if Path(dst).name == "current.json":
            attempts += 1
            raise PermissionError("模拟持续占用")
        return original(src, dst)

    monkeypatch.setattr(storage.os, "replace", permanently_occupied)
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert error.value.phase == "pointer" and attempts == 4
    assert (root / "current.json").read_bytes() == old_pointer
    assert not list(root.glob(".*.tmp"))
    # A committed business event is not a published version.
    assert service.query_audit()[-1]["event_type"] == "data_batch_registered"
    reopened = ProjectService.open_project(root, actor="独立复核")
    assert not reopened.get_project_view().writes_allowed
    events = service.query_audit()
    with pytest.raises(ProjectBlockedError):
        register(reopened, source)
    assert service.query_audit() == events


@pytest.mark.parametrize("failing_type", ["file_import_started", "data_batch_registered"])
def test_audit_failure_never_publishes(failing_type, service, source, monkeypatch):
    old_revision = service.get_project_view().revision_id
    original = AuditAdapter.record

    def fail_one(self, event_type, **kwargs):
        if event_type == failing_type:
            raise OSError("模拟审计不可写")
        return original(self, event_type, **kwargs)

    monkeypatch.setattr(AuditAdapter, "record", fail_one)
    with pytest.raises(PublicationError):
        register(service, source)
    view = service.get_project_view()
    assert view.revision_id == old_revision and not view.writes_allowed
    assert view.state["batches"] == {}


def test_business_and_failure_audit_errors_are_both_preserved(service, source, monkeypatch):
    def fail_audit(self, event_type, **kwargs):
        if event_type == "operation_failed":
            raise OSError("失败审计不可用")
        return original(self, event_type, **kwargs)

    original = AuditAdapter.record
    monkeypatch.setattr(AuditAdapter, "record", fail_audit)
    monkeypatch.setattr("application.service.shutil.copyfileobj",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("原件复制失败")))
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert isinstance(error.value.original_error, OSError)
    assert isinstance(error.value.business_error, ValueError)
    assert not service.get_project_view().writes_allowed


def test_intent_failure_does_not_call_audit_or_publish(service, source, monkeypatch):
    events = service.query_audit()
    original = storage.atomic_json

    def fail_intent(path, value):
        if path.parent.name == "intents":
            raise OSError("意图磁盘写入失败")
        return original(path, value)

    monkeypatch.setattr(storage, "atomic_json", fail_intent)
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert error.value.phase == "intent" and service.query_audit() == events
    assert not ProjectService.open_project(service.repository.root, actor="独立复核").get_project_view().writes_allowed


def test_os_lock_rejects_competing_process_then_releases(service):
    path = service.repository.root / ".write.lock"
    code = ("from pathlib import Path; from application.locking import project_lock; "
            "from application.errors import ProjectBusyError\n"
            "try:\n with project_lock(Path(__import__('sys').argv[1]), timeout=0): pass\n"
            "except ProjectBusyError: raise SystemExit(17)\n")
    with project_lock(path):
        process = subprocess.run([sys.executable, "-c", code, str(path)], cwd=ROOT,
                                 capture_output=True, text=True, timeout=20)
        assert process.returncode == 17, process.stderr
    with project_lock(path, timeout=0):
        pass
    assert path.exists()  # Lock lifetime comes from OS handle, not deleting a stale file.


def test_missing_database_is_not_created_when_opening(service):
    database = service.repository.database_path
    database.unlink()
    view = ProjectService.open_project(service.repository.root, actor="独立复核").get_project_view()
    assert not view.writes_allowed and not database.exists()


def test_old_audit_schema_is_not_migrated_on_open(service):
    conn = sqlite3.connect(service.repository.database_path)
    try:
        conn.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
        conn.commit()
    finally:
        conn.close()
    assert not service.get_project_view().writes_allowed
    conn = sqlite3.connect(service.repository.database_path)
    try:
        assert conn.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone() == ("1",)
    finally:
        conn.close()


def test_snapshot_tamper_does_not_expose_candidate_as_current(service):
    view = service.get_project_view()
    manifest = service.repository.root / "revisions" / view.revision_id / "manifest.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    reopened = service.get_project_view()
    assert not reopened.writes_allowed and reopened.state is None


def test_orphan_intent_blocks_writes(runtime, service):
    storage.write_new_json(service.repository.root / "intents" / (command() + ".json"), {"unclosed": True})
    view = service.get_project_view()
    assert not view.writes_allowed and any("意图" in reason for reason in view.blockers)


def test_source_copy_tamper_detected_but_original_is_unchanged(service, source):
    original_sha = storage.file_sha256(source)
    register(service, source)
    batch = next(iter(service.get_project_view().state["batches"].values()))
    copy_path = service.repository.root / batch["source"]["path"]
    copy_path.chmod(stat.S_IREAD | stat.S_IWRITE)
    copy_path.write_bytes(b"tampered")
    assert not service.get_project_view().writes_allowed
    assert storage.file_sha256(source) == original_sha


def test_outside_paths_and_source_tree_projects_rejected(runtime):
    with pytest.raises(ValidationError):
        storage.relative_file(runtime, "../../outside.json")
    with pytest.raises(ValidationError, match="源码"):
        ProjectService(ROOT / "runtime", actor="测试")
    with pytest.raises(ValidationError, match="操作者"):
        ProjectService(runtime / "project", actor=" ")


def test_replace_retries_bounded_and_rejects_nontransient_errors(runtime, monkeypatch):
    source, target = runtime / "candidate", runtime / "current"
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    count = 0

    def full_disk(*args):
        nonlocal count
        count += 1
        raise OSError(28, "disk full")

    monkeypatch.setattr(storage.os, "replace", full_disk)
    with pytest.raises(OSError):
        storage.replace_file(source, target)
    assert count == 1 and target.read_bytes() == b"old"


def test_non_xlsx_extension_rejected_without_audit(service, runtime):
    source = runtime / "皇甫川.txt"
    source.write_text("not a workbook", encoding="utf-8")
    events = service.query_audit()
    with pytest.raises(ValidationError):
        register(service, source)
    assert service.query_audit() == events


def test_long_windows_project_path_rejected_before_any_writes(runtime):
    path = runtime / ("很长的项目名称" * 20)
    with pytest.raises(ValidationError, match="路径过长"):
        ProjectService.create_project(path, actor="测试", command_id=command())
    assert not path.exists()


def test_source_changed_during_copy_never_publishes(service, source, monkeypatch):
    original = shutil.copyfileobj
    old_revision = service.get_project_view().revision_id

    def changed(inp, out):
        original(inp, out)
        # Simulate an external edit during copying; the service never edits this file.
        with source.open("ab") as handle:
            handle.write(b"external-change")

    monkeypatch.setattr("application.service.shutil.copyfileobj", changed)
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert isinstance(error.value.business_error, ValidationError)
    assert service.get_project_view().revision_id == old_revision
    assert not service.get_project_view().writes_allowed


def test_pointer_temp_verification_failure_preserves_current(service, source, monkeypatch):
    root = service.repository.root
    original_pointer = (root / "current.json").read_bytes()
    original = storage.read_json

    def corrupt_only_pointer_temp(path):
        if Path(path).name.startswith(".current.json.") and Path(path).suffix == ".tmp":
            return {"invalid": True}
        return original(path)

    monkeypatch.setattr(storage, "read_json", corrupt_only_pointer_temp)
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert error.value.phase == "pointer"
    assert (root / "current.json").read_bytes() == original_pointer
    assert not list(root.glob(".*.tmp"))
    assert not service.get_project_view().writes_allowed


def test_process_stops_after_completion_before_pointer_requires_manual_review(service, source):
    root = service.repository.root
    pointer_before = (root / "current.json").read_bytes()
    code = (
        "import os,sys; from application import ProjectService; from application import storage; "
        "from uuid import uuid4\n"
        "s=ProjectService.open_project(sys.argv[1],actor='subprocess')\n"
        "original=storage.atomic_json\n"
        "def stop(path,value):\n"
        " if path.name=='current.json': os._exit(23)\n"
        " return original(path,value)\n"
        "storage.atomic_json=stop\n"
        "s.register_source(sys.argv[2],command_id=str(uuid4()),"
        "expected_revision=s.get_project_view().revision_id)\n"
    )
    process = subprocess.run([sys.executable, "-c", code, str(root), str(source)],
                             cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert process.returncode == 23, process.stderr
    assert (root / "current.json").read_bytes() == pointer_before
    assert not (root / ".write_blocked.json").exists()  # Abrupt exit bypassed exception handling.
    view = ProjectService.open_project(root, actor="复查").get_project_view()
    assert not view.writes_allowed and view.state["batches"] == {}
    assert service.query_audit()[-1]["event_type"] == "data_batch_registered"
    with project_lock(root / ".write.lock", timeout=0):
        pass  # OS lock released when the process ended.


def test_manifest_file_write_failure_never_replaces_current(service, source, monkeypatch):
    pointer_before = (service.repository.root / "current.json").read_bytes()
    original = storage.write_new_json

    def disk_failure(path, value):
        if Path(path).name == "manifest.json":
            raise OSError("snapshot disk full")
        return original(path, value)

    monkeypatch.setattr(storage, "write_new_json", disk_failure)
    with pytest.raises(PublicationError) as error:
        register(service, source)
    assert error.value.phase == "candidate"
    assert (service.repository.root / "current.json").read_bytes() == pointer_before
    assert not service.get_project_view().writes_allowed
