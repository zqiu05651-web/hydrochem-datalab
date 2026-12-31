"""Read-only reference projections layered on the frozen calculation service."""
from __future__ import annotations

import hashlib

from core.constants import IONS

from . import storage
from .calculation_service import CalculationService
from .errors import StaleRevisionError, ValidationError


class ReferenceCalculationService(CalculationService):
    """Add read-only non-ion views; inherit every existing write command."""

    _REFERENCE_METRICS = {"TDS", "pH", "EC", "TEMP"}

    @staticmethod
    def get_reference_unit_options(metric):
        if metric in IONS:
            return tuple(CalculationService.get_preparation_options()["units"])
        options = {
            "TDS": ("mg/L",),
            "pH": ("无量纲",),
            "EC": ("µS/cm", "mS/cm"),
            "TEMP": ("°C",),
        }
        if metric not in options:
            raise ValidationError("指标未映射或不受支持；请先在结构与字段步骤中明确指定指标")
        return options[metric]

    def get_non_ion_reference_view(self, batch_id, *, expected_revision):
        view, batch = self._batch(batch_id)
        if view.revision_id != expected_revision:
            raise StaleRevisionError("数据版本已变化，请重新读取非离子参考数据")
        if view.state is None:
            raise ValidationError("当前项目证据不可核验，不能展示为当前参考数据")
        source = batch.get("source", {})
        imported = batch.get("import_parse", {})
        if not imported:
            self._assert_same_revision(expected_revision)
            return {"project_id": view.project_id, "batch_id": batch_id, "revision_id": view.revision_id,
                    "source_sha256": source.get("sha256"), "status": "not_prepared",
                    "notice": "尚未解析工作表；请先完成结构与字段。", "records": [], "audit_context": []}
        snapshot = imported.get("snapshot", {})
        if (not source.get("sha256") or snapshot.get("file_sha256") != source.get("sha256")
                or not snapshot.get("sheet") or not imported.get("fingerprint")):
            raise ValidationError("原件或工作表身份与已解析快照不一致")

        prep_view = self.get_preparation_view(batch_id)
        if prep_view["revision_id"] != expected_revision:
            raise StaleRevisionError("读取期间项目版本发生变化，请重新打开此页")
        prep = prep_view["preparation"]
        mapping = prep.get("mapping")
        if not mapping:
            result = {"project_id": view.project_id, "batch_id": batch_id,
                      "revision_id": view.revision_id, "source_sha256": source["sha256"],
                      "sheet": snapshot.get("sheet"), "status": "not_prepared",
                      "notice": "尚无字段映射；非离子列不会按表头自动认定。", "records": [],
                      "audit_context": []}
            self._assert_same_revision(expected_revision)
            return result

        included = set(mapping.get("included_rows", []))
        excluded = {item.get("row"): item.get("reason") for item in mapping.get("excluded_rows", [])}
        settings = mapping.get("settings", {})
        sample_column = settings.get("sample_column")
        declarations = prep_view["preparation"].get("input_declarations", [])
        reviews = prep.get("review_records", [])
        review_by_id = {item["review_id"]: item for item in reviews}
        reference_declarations = [item for item in declarations
                                  if item.get("metric_selection") in self._REFERENCE_METRICS]
        records = []
        for declaration in reference_declarations:
            column = declaration["column_index"]
            if (declaration.get("source_file_sha256") != source["sha256"]
                    or declaration.get("sheet") != snapshot["sheet"]
                    or declaration.get("parse_fingerprint") != imported["fingerprint"]
                    or declaration.get("row_scope") != mapping.get("included_rows")
                    or declaration.get("header_row") != settings.get("header_row")
                    or not 1 <= column <= snapshot["max_column"]
                    or mapping.get("effective_columns", {}).get(declaration["metric_selection"]) != column):
                raise ValidationError("非离子声明的来源、范围或解析代次不一致；不能显示为当前记录")
            for row_number in range(settings.get("data_start_row", 1), settings.get("data_end_row", snapshot["max_row"]) + 1):
                if row_number > snapshot["max_row"] or column > snapshot["max_column"]:
                    continue
                cell = snapshot["cells"][row_number - 1][column - 1]
                sample_cell = (snapshot["cells"][row_number - 1][sample_column - 1]
                               if sample_column and 1 <= sample_column <= snapshot["max_column"] else None)
                sample_id = sample_cell["raw_text"].strip() if sample_cell and sample_cell["raw_text"].strip() else None
                payload = {"source_sha256": source["sha256"], "sheet": snapshot["sheet"],
                           "cell": cell["address"]}
                reference_id = hashlib.sha256(storage.canonical_bytes(payload)).hexdigest()
                axis_reviews = declaration.get("axis_reviews", {})
                review_records = {axis: (review_by_id.get(axis_reviews.get(axis)) if axis_reviews.get(axis) else None)
                                  for axis in ("metric", "unit", "source_nature")}
                effective = declaration.get("effective", {})
                # 批 06 五轴：声明/核实/授权/独立性/采用值分开呈现；
                # EC 规范化 µS/cm 与原值原单位并列（B01）。
                _nature = effective.get("source_nature")
                _verified = (review_records["source_nature"] or {}).get("review_state") == "user_confirmed"
                _label = ("实测" if _nature == "measured" and _verified else
                          "声明为实测·未核实" if _nature == "measured" else
                          "公式派生" if _nature == "formula_derived" else "未核实")
                _corr = next((c for c in prep.get("corrections", [])
                              if c.get("active") and str(c.get("sample_id")) == str(sample_id)
                              and c.get("ion") == declaration.get("metric_selection")), None)
                _orig = cell.get("cached_value") if cell.get("is_formula") else cell.get("value")
                _adopted = _corr.get("corrected_value") if _corr else _orig
                _unit = effective.get("unit")
                _ec_us = None
                if declaration.get("metric_selection") == "EC" and type(_adopted) in (float, int):
                    if _unit == "mS/cm":
                        _ec_us = _adopted * 1000.0
                    elif _unit in ("µS/cm", "μS/cm", "uS/cm"):
                        _ec_us = float(_adopted)
                records.append({
                    "declared_source_nature": _nature,
                    "source_verification_state": "formal_review" if _verified else "declared_unverified",
                    "source_label": _label,
                    "independence": ("independent" if _label == "实测" else
                                     "nonindependent_derived" if _label == "公式派生" else "unknown"),
                    "original_value": _orig, "adopted_value": _adopted,
                    "correction": _corr, "normalized_us_cm": _ec_us,
                    "project_id": view.project_id, "batch_id": batch_id, "revision_id": view.revision_id,
                    "reference_id": reference_id, "declaration_id": declaration["declaration_id"],
                    "metric": declaration.get("metric_selection"),
                    "metric_review_state": (review_records["metric"] or {}).get("review_state", "unreviewed"),
                    "unit_selection": declaration.get("unit_selection"),
                    "effective_unit": effective.get("unit"),
                    "unit_review_state": (review_records["unit"] or {}).get("review_state", "unreviewed"),
                    "raw_unit_evidence": declaration.get("raw_unit_evidence", []),
                    "source_nature_selection": declaration.get("source_nature_selection"),
                    "effective_source_nature": effective.get("source_nature"),
                    "source_nature_review_state": (review_records["source_nature"] or {}).get("review_state", "unreviewed"),
                    "review_records": review_records,
                    "evidence_records": [e for e in prep.get("evidence_records", []) if e["evidence_id"] in
                        {ref["evidence_id"] for review in review_records.values() if review
                         for ref in review.get("evidence_refs", [])}],
                    "sample_id": sample_id, "sample_cell": sample_cell["address"] if sample_cell else None,
                    "excel_row": row_number,
                    "excel_column": column, "excel_column_letter": declaration.get("column_letter"),
                    "cell": cell["address"], "raw_text": cell.get("raw_text"),
                    "original_value": cell.get("value"), "data_type": cell.get("data_type"),
                    "is_formula": cell.get("is_formula"), "formula": cell.get("formula"),
                    "cached_value": cell.get("cached_value"),
                    "formulas_available": snapshot.get("formulas_available"),
                    "source_filename": source.get("filename"), "source_sha256": source["sha256"],
                    "parse_fingerprint": imported.get("fingerprint"), "sheet": snapshot["sheet"],
                    "row_included": row_number in included,
                    "exclusion_reason": excluded.get(row_number),
                    "trace_id": None, "participates_in_equivalent_conversion": False,
                    "participates_in_cbe": False,
                })

        command_objects = {item.get("object_id") for item in prep.get("commands", {}).values() if item.get("object_id")}
        command_events = {item.get("terminal_event_id") for item in prep.get("commands", {}).values()
                          if item.get("terminal_event_id")}
        audit_context = []
        sample_ids = sorted({record["sample_id"] for record in records if record["sample_id"]})
        events = self.query_audit(batch_id=batch_id)
        for event in events:
            if event.get("object_id") in command_objects or event.get("event_id") in command_events:
                audit_context.append({"event_id": event["event_id"], "event_type": event["event_type"],
                                      "object_id": event["object_id"], "sample_ids": event.get("sample_ids", []),
                                      "scope": "batch_preparation_context"})
            elif not event.get("sample_ids") and event.get("event_type") in ("data_batch_registered", "file_imported"):
                audit_context.append({"event_id": event["event_id"], "event_type": event["event_type"],
                                      "object_id": event["object_id"], "sample_ids": [],
                                      "scope": "file_batch_context_not_cell_confirmation"})
        result = {"project_id": view.project_id, "batch_id": batch_id,
                  "revision_id": view.revision_id, "source_sha256": source["sha256"],
                  "source_filename": source.get("filename"), "sheet": snapshot["sheet"],
                  "status": "ready" if reference_declarations else "no_non_ion_declarations",
                  "notice": "非离子参考指标仅展示原始记录；不进入离子当量换算或CBE。",
                  "records": records, "audit_context": audit_context,
                  "sample_ids_with_records": sample_ids}
        self._assert_same_revision(expected_revision)
        return result

    def get_non_ion_reference_details(self, batch_id, reference_id, *, expected_revision):
        if not isinstance(reference_id, str) or not reference_id:
            raise ValidationError("请选择当前项目中的非离子参考单元格")
        view = self.get_non_ion_reference_view(batch_id, expected_revision=expected_revision)
        matches = [item for item in view["records"] if item["reference_id"] == reference_id]
        if len(matches) != 1:
            raise ValidationError("参考单元格缺失或不唯一；请从当前批次重新选择")
        record = matches[0]
        events = []
        for event in view["audit_context"]:
            if event["scope"] != "file_batch_context_not_cell_confirmation" and (
                    not record["sample_id"] or record["sample_id"] not in event.get("sample_ids", [])):
                continue
            events.append(event)
        return {"record": record, "audit_events": events,
                "audit_scope": "关联到批次准备对象与样品范围；不宣称事件仅属于该单元格"}

    def _assert_same_revision(self, expected_revision):
        current = self.get_project_view()
        if current.state is None:
            raise ValidationError("读取期间项目证据变得不可核验；不能展示为当前参考数据")
        if current.revision_id != expected_revision:
            raise StaleRevisionError("读取期间项目版本发生变化，请重新读取")
