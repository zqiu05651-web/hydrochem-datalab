"""Batch 1 only: synthetic values are not a substitute for original-file acceptance."""
import copy
import json
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

from application import ProjectService, storage
from application import importing
from application.errors import ValidationError, PublicationError, StaleRevisionError
from audit_trail.adapter import AuditAdapter
from audit_trail.store import AuditStore, verify_full_export
from tests.test_stage4_foundations import runtime, service, command


HEADERS = ["名称", "TDS", "F-", "氟", "Cl-", "氯", "NO3-", "硝酸", "HCO3-", "碳酸", "SO42-", "硫酸",
           "Na+", "钠", "K+", "钾", "Mg2+", "镁", "Ca2+", "钙", "计算TDS", "阳离子", "阴离子", "误差"]


@pytest.fixture
def imported(service, runtime):
    path = runtime / "真实结构 合成中文.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "地下水"
    sheet.append(HEADERS)
    fields = {"F": (3, 4), "Cl": (5, 6), "Na": (13, 14), "K": (15, 16), "Mg": (17, 18), "Ca": (19, 20)}
    for i in range(4):
        values = [f"S{i+1}", 600, 1, 0, 40, 0, 3, .05, 150, 2.5, 50, 1, 30, 0, 3, 0, 12, 0, 20, 0,
                  580, 5.1, 5.2, -0.0123]
        for field, (a, b) in fields.items():
            values[a-1] *= i+1
            ion = importing.IONS[field]
            values[b-1] = values[a-1] * ion.charge / ion.molar_mass
        sheet.append(values)
    sheet.append([None, None, 1, None, 250, None, 20, None, None, None, 250, None, 200, None, None, None, 30, None, 300])
    sheet.append(["平均值", 400])
    book.copy_worksheet(sheet).title = "备选工作表"
    book.save(path)
    initial_hash = storage.file_sha256(path)
    service.register_source(path, command_id=command(), expected_revision=service.get_project_view().revision_id)
    batch = next(iter(service.get_project_view().state["batches"]))
    service.parse_source(batch, "地下水", command_id=command(), expected_revision=service.get_project_view().revision_id)
    assert storage.file_sha256(path) == initial_hash
    settings = dict(header_row=1, data_start_row=2, data_end_row=7, sample_column=1, unit_row=None)
    return service, batch, settings


def candidate(imported):
    svc, batch, settings = imported
    proposal = svc.preview_mapping(batch, settings)
    choices = {g["field"]: g["columns"][0] for g in proposal["conflicts"]}
    decisions = dict(proposal_id=proposal["proposal_id"], mapping_confirmed=True, exclusions_confirmed=True,
        units_confirmed=True, reason="合成测试明确选择", basis_type="用户核对",
        conflict_selections=choices,
        units={str(c["column"]): "mg/L" for c in proposal["columns"]
               if c["field"] and (c["field"] not in choices or choices[c["field"]] == c["column"])}, extra_excluded_rows=[])
    return proposal, decisions


def submit(imported, proposal=None, decisions=None, **kwargs):
    svc, batch, settings = imported
    if proposal is None:
        proposal, default = candidate(imported)
        decisions = decisions or default
    return svc.confirm_mapping(batch, settings, proposal["column_fields"], decisions,
        command_id=kwargs.get("command_id", command()),
        expected_revision=kwargs.get("expected_revision", svc.get_project_view().revision_id))


def test_six_conflicts_have_evidence_but_no_automatic_selection(imported):
    svc, batch, _ = imported
    p, _ = candidate(imported)
    assert {g["field"] for g in p["conflicts"]} == {"F", "Cl", "Na", "K", "Mg", "Ca"}
    assert p["all_units_missing"]
    for group in p["conflicts"]:
        assert len(group["suggestions"]) == 1
        hint = group["suggestions"][0]
        assert hint["pairs"] == 4
        assert hint["median_ratio"] == pytest.approx(hint["expected_ratio"])
        assert hint["possible_meq_column"] == group["columns"][1]
        assert "必须逐组明确选择" in hint["message"]
    assert svc.get_import_view(batch)["mapping"] is None


@pytest.mark.parametrize("field", ["F", "Cl", "Na", "K", "Mg", "Ca"])
def test_every_conflict_requires_explicit_choice(imported, field):
    p, d = candidate(imported)
    del d["conflict_selections"][field]
    with pytest.raises(ValidationError, match="每一组冲突"):
        submit(imported, p, d)


@pytest.mark.parametrize("change,match", [
    ({"units_confirmed": False}, "单位"), ({"units": {}}, "单位"),
    ({"exclusions_confirmed": False}, "排除"), ({"mapping_confirmed": False}, "映射"),
    ({"reason": "短"}, "5字"), ({"basis_type": None}, "依据"),
    ({"proposal_id": "old"}, "候选已变化"),
    ({"extra_excluded_rows": [999]}, "排除行"),
])
def test_invalid_confirmation_never_writes_audit_or_intent(imported, change, match):
    svc, _, _ = imported
    p, d = candidate(imported)
    before = svc.get_project_view()
    events = svc.query_audit()
    d.update(change)
    with pytest.raises(ValidationError, match=match):
        submit(imported, p, d)
    assert svc.get_project_view() == before
    assert svc.query_audit() == events


def test_reference_columns_and_non_sample_rows_retained_without_value_conversion(imported):
    svc, batch, _ = imported
    p, d = candidate(imported)
    assert p["included_rows"] == [2, 3, 4, 5]
    assert [r["row"] for r in p["excluded_rows"]] == [6, 7]
    assert "疑似非样品行" in p["excluded_rows"][0]["reason"]
    snapshot_before = svc.get_import_view(batch)["snapshot"]
    submit(imported, p, d)
    view = svc.get_import_view(batch)
    assert view["snapshot"] == snapshot_before
    m = view["mapping"]
    assert m["included_rows"] == [2, 3, 4, 5]
    assert m["columns"][3]["role"] == "用户参考列(疑似meq/L)"
    assert m["columns"][3]["selected_field"] is None
    assert m["columns"][23]["confirmed_unit"] is None
    assert m["columns"][23]["reference_note"].startswith("误差为小数形式")
    assert snapshot_before["cells"][1][23]["value"] == pytest.approx(-0.0123)
    assert set(m["effective_columns"].values()).isdisjoint({4, 6, 8, 10, 12, 14, 16, 18, 20, 21, 22, 23, 24})
    assert all(s == "not_implemented" for key, s in svc.get_project_view().state["batches"][batch]["steps"].items()
               if key not in ("import_parse", "mapping"))


def test_unit_ratio_is_only_suggestion_no_evidence_for_strings_zeros_or_small_groups(imported):
    svc, batch, _ = imported
    snapshot = svc.get_import_view(batch)["snapshot"]
    for row in snapshot["cells"][1:5]:
        row[3]["value"] = "<0.05"
    assert not importing.ratio_suggestions(snapshot, "F", [3, 4], [2, 3, 4, 5])
    for row in snapshot["cells"][1:5]:
        row[3]["value"] = 0
    assert not importing.ratio_suggestions(snapshot, "F", [3, 4], [2, 3, 4, 5])
    snapshot = svc.get_import_view(batch)["snapshot"]
    assert not importing.ratio_suggestions(snapshot, "F", [3, 4], [2, 3])


def test_manual_sample_column_required_and_noid_cannot_be_included(imported):
    svc, batch, settings = imported
    p = svc.preview_mapping(batch, {**settings, "sample_column": None})
    assert p["blockers"] and p["included_rows"] == []
    p, d = candidate(imported)
    d["extra_excluded_rows"] = [6]
    with pytest.raises(ValidationError, match="额外排除"):
        submit(imported, p, d)


def test_cannot_bypass_conflict_by_manual_mapping_or_use_computed_tds(imported):
    svc, batch, settings = imported
    p, _ = candidate(imported)
    fields = dict(p["column_fields"])
    fields["4"] = None
    with pytest.raises(ValidationError, match="冲突必须"):
        svc.preview_mapping(batch, settings, column_fields=fields)
    fields = dict(p["column_fields"])
    fields["21"] = "TDS"
    with pytest.raises(ValidationError, match="仅作用户参考"):
        svc.preview_mapping(batch, settings, column_fields=fields)


def test_confirmation_idempotency_reopen_and_audit_sample_isolation(imported):
    svc, batch, _ = imported
    p, d = candidate(imported)
    revision = svc.get_project_view().revision_id
    cmd = command()
    result = submit(imported, p, d, command_id=cmd)
    events = svc.query_audit()
    again = submit(imported, p, d, command_id=cmd, expected_revision=revision)
    assert again.reused and again.revision_id == result.revision_id
    assert submit(imported, p, d).reused
    assert svc.query_audit() == events
    reopened = ProjectService.open_project(svc.get_project_view().path, actor="重新打开")
    assert reopened.get_import_view(batch) == svc.get_import_view(batch)
    for e in events:
        assert e["project_id"] == svc.get_project_view().project_id
        if e["details"].get("scope") == "import_mapping":
            assert set(e["sample_ids"]) == {"S1", "S2", "S3", "S4"}
            assert e["batch_id"] == batch and e["object_id"] == result.object_id
        else:
            assert not e["sample_ids"]
    assert all(e["details"].get("formal_gate_affected") is False
               for e in events if e["details"].get("scope") == "import_mapping")


def test_changed_mapping_is_new_version_old_manifest_unchanged(imported):
    svc, batch, _ = imported
    p, d = candidate(imported)
    submit(imported, p, d)
    old = Path(svc.get_project_view().path) / "revisions" / svc.get_project_view().revision_id / "manifest.json"
    before = old.read_bytes()
    d["conflict_selections"]["F"] = 0
    del d["units"]["3"]
    submit(imported, p, d)
    assert "F" not in svc.get_import_view(batch)["mapping"]["effective_columns"]
    assert old.read_bytes() == before


def test_audit_failure_during_mapping_does_not_publish_and_blocks_writes(imported, monkeypatch):
    svc, _, _ = imported
    p, d = candidate(imported)
    pointer = (svc.repository.root / "current.json").read_bytes()
    record = AuditAdapter.record
    def broken(adapter, event_type, **kwargs):
        if event_type == "manual_confirmation_recorded":
            raise OSError("模拟审计写入失败")
        return record(adapter, event_type, **kwargs)
    monkeypatch.setattr(AuditAdapter, "record", broken)
    with pytest.raises(PublicationError) as exc:
        submit(imported, p, d)
    assert exc.value.phase == "audit_completion"
    assert (svc.repository.root / "current.json").read_bytes() == pointer
    assert not svc.get_project_view().writes_allowed
    assert not ProjectService.open_project(svc.repository.root, actor="重开").get_project_view().writes_allowed


def test_cell_details_raw_reference_only_and_no_color_claim(imported):
    svc, batch, settings = imported
    detail = svc.get_cell_details(batch, 2, 24)
    assert detail["address"] == "X2" and detail["sheet"] == "地下水"
    assert detail["value"] == pytest.approx(-0.0123)
    assert detail["trace_id"] is None and detail["source_ref"].endswith("地下水!X2")
    p = svc.preview_mapping(batch, settings)
    assert "无法自动检测" in p["format_notice"]
    p = svc.preview_mapping(batch, {**settings, "format_marks_reported": True})
    assert "用户报告" in p["format_notice"] and "程序未检查颜色" in p["format_notice"]


def test_no_unsupported_layout_silent_success(imported):
    svc, batch, settings = imported
    with pytest.raises(ValidationError, match="横向版面"):
        svc.preview_mapping(batch, {**settings, "header_row": 3, "data_start_row": 2})
    p = svc.preview_mapping(batch, {**settings, "sample_column": None})
    assert any("手动指定样品列" in b for b in p["blockers"])


def test_preview_and_reads_do_not_write_audit(imported):
    svc, batch, settings = imported
    before = svc.query_audit()
    for _ in range(3):
        svc.preview_mapping(batch, settings)
        svc.get_cell_details(batch, 2, 3)
        svc.list_source_sheets(batch)
    assert svc.query_audit() == before


def test_parse_repeated_sheet_is_idempotent(imported):
    svc, batch, _ = imported
    before = svc.query_audit()
    assert svc.parse_source(batch, "地下水", command_id=command(), expected_revision=svc.get_project_view().revision_id).reused
    assert svc.query_audit() == before


def test_full_export_and_chain_preserve_sample_links(imported, runtime):
    svc, _, _ = imported
    submit(imported)
    store = AuditStore(svc.repository.database_path)
    assert store.verify_audit_chain().valid
    target = runtime / "审计.jsonl"
    store.export_full_audit(target)
    assert verify_full_export(target).valid


def test_manual_mapping_accepts_unknown_header_only_with_explicit_assignment(imported):
    svc, batch, settings = imported
    p, _ = candidate(imported)
    fields = dict(p["column_fields"])
    fields["8"] = "NO2"
    p2 = svc.preview_mapping(batch, settings, column_fields=fields)
    assert p2["columns"][7]["field"] == "NO2"
    assert p2["columns"][7]["frozen_match"]["field"] is None
    assert p2["proposal_id"] != p["proposal_id"]


def test_formula_and_merge_preserved_without_color_inspection(runtime):
    path = runtime / "公式 合并 合成.xlsx"
    book = Workbook()
    s = book.active
    s.append(["样品编号", "Na(mg/L)"])
    s.append(["合并S1", "=1+2"])
    s.append([None, 10])
    s.merge_cells("A2:A3")
    book.save(path)
    snap = importing.read_snapshot(path, s.title, filename=path.name)
    assert snap["cells"][1][1]["is_formula"] is True
    assert snap["cells"][1][1]["formula"] == "=1+2"
    assert snap["cells"][1][0]["is_merged"] is True
    assert snap["cells"][2][0]["merged_anchor"] == "A2"
    p = importing.propose(snap, dict(header_row=1,data_start_row=2,data_end_row=3,sample_column=1,unit_row=None))
    assert any("合并" in reason for reason in p["blockers"])


def test_same_parsed_sheet_keeps_confirmed_mapping(imported, runtime):
    svc, batch, _ = imported
    submit(imported)
    # Same sheet with identical input is idempotent, not a reason to invalidate.
    before = svc.get_import_view(batch)
    svc.parse_source(batch,"地下水",command_id=command(),expected_revision=svc.get_project_view().revision_id)
    assert svc.get_import_view(batch) == before


def test_different_sheet_parse_invalidates_mapping_but_preserves_history(imported):
    svc,batch,_=imported
    submit(imported)
    old=svc.repository.root/"revisions"/svc.get_project_view().revision_id/"manifest.json"
    content=old.read_bytes()
    svc.parse_source(batch,"备选工作表",command_id=command(),expected_revision=svc.get_project_view().revision_id)
    b=svc.get_project_view().state["batches"][batch]
    assert b["steps"]["mapping"]=="awaiting_confirmation"
    assert "import_mapping" not in b
    assert b["invalidated_mapping"]["status"]=="invalidated"
    assert old.read_bytes()==content


def test_stale_mapping_revision_is_rejected_before_audit(imported):
    svc, _, _ = imported
    p, d = candidate(imported)
    old = svc.get_project_view().revision_id
    submit(imported,p,d)
    d["reason"] = "另外一次明确核对"
    events = svc.query_audit()
    with pytest.raises(StaleRevisionError):
        submit(imported,p,d,expected_revision=old)
    assert svc.query_audit() == events


def test_units_for_reference_or_nonexistent_column_rejected(imported):
    p,d = candidate(imported)
    for col in ("4","99"):
        with pytest.raises(ValidationError,match="未选中列"):
            submit(imported,p,{**d,"units":{**d["units"],col:"mg/L"}})


def test_duplicate_sample_rows_retained_while_audit_ids_remain_unique(imported):
    svc,batch,settings=imported
    snapshot = svc.get_import_view(batch)["snapshot"]
    snapshot["cells"][2][0]["raw_text"] = "S1"
    snapshot["cells"][2][0]["value"] = "S1"
    p=importing.propose(snapshot,settings)
    _,d=candidate(imported)
    d["proposal_id"]=p["proposal_id"]
    mapping=importing.confirm(snapshot,p,d,actor="测试")
    assert mapping["included_rows"] == [2,3,4,5]
    assert mapping["sample_row_count"] == 4 and len(mapping["sample_ids"]) == 3
    assert mapping["duplicate_sample_ids"] == {"S1":2}


def test_xls_unknown_formula_merge_paths_no_false_claim(service,runtime):
    import xlwt
    path=runtime/"中文 合并原表.xls"
    book=xlwt.Workbook()
    s=book.add_sheet("原表")
    s.write(0,0,"名称"); s.write(0,1,"Na+")
    s.write_merge(1,2,0,0,"S1")
    s.write(1,1,23); s.write(2,1,46)
    book.save(str(path))
    before=storage.file_sha256(path)
    service.register_source(path,command_id=command(),expected_revision=service.get_project_view().revision_id)
    batch=next(iter(service.get_project_view().state["batches"]))
    service.parse_source(batch,"原表",command_id=command(),expected_revision=service.get_project_view().revision_id)
    snap=service.get_import_view(batch)["snapshot"]
    assert snap["formulas_available"] is False and snap["merges_available"] is False
    assert snap["cells"][1][0]["is_merged"] is None
    assert snap["cells"][1][1]["is_formula"] is None
    p=service.preview_mapping(batch,dict(header_row=1,data_start_row=2,data_end_row=3,sample_column=1,unit_row=None))
    assert p["included_rows"]==[2]
    assert p["excluded_rows"][0]["row"]==3
    assert any("不暴露公式与合并结构" in x for x in p["warnings"])
    assert storage.file_sha256(path)==before
