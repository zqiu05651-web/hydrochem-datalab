from __future__ import annotations

import json
import posixpath
import xml.etree.ElementTree as ET
import zipfile

import pytest

from _excel_fixtures import write_xlsx
from formula_pairing import identify_formulas, pair_workbook_sheets, parse_formula
from io_excel import read_workbook


def _workbook(tmp_path, formula, *, cached_value=140):
    path = write_xlsx(
        tmp_path / "formula_parser.xlsx",
        [
            ["样品编号", "Na (mg/L)", "Cl (mg/L)", "SO4 (mg/L)"],
            ["D01", 100, 50, 10],
            ["D02", 200, 60, 20],
            ["D03", 300, 70, 30],
        ],
        sheet_name="地下水",
        extra_sheets={
            "修正后地下水": [
                ["样品编号", "Na (mg/L)", "Cl (mg/L)", "SO4 (mg/L)"],
                ["D01", formula, 50, 10],
                ["D02", 200, 60, 20],
                ["D03", 300, 70, 30],
            ],
        },
    )
    if cached_value is not None:
        _set_formula_cache(path, "修正后地下水", "B2", cached_value)
    return read_workbook(path)


def _set_formula_cache(path, sheet_name, address, value):
    ns = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "office": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "package": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    with zipfile.ZipFile(path, "r") as source:
        parts = {item.filename: source.read(item.filename) for item in source.infolist()}
    workbook_xml = ET.fromstring(parts["xl/workbook.xml"])
    relation_id = next(
        sheet.attrib["{" + ns["office"] + "}id"]
        for sheet in workbook_xml.findall("main:sheets/main:sheet", ns)
        if sheet.attrib["name"] == sheet_name
    )
    relations = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    target = next(
        item.attrib["Target"]
        for item in relations.findall("package:Relationship", ns)
        if item.attrib["Id"] == relation_id
    )
    # OOXML relationship targets may be absolute package paths (for example
    # /xl/worksheets/sheet2.xml); ZIP member names never carry that leading slash.
    sheet_path = posixpath.normpath(target.lstrip("/"))
    sheet_xml = ET.fromstring(parts[sheet_path])
    cell = next(
        item for item in sheet_xml.findall(".//main:c", ns)
        if item.attrib.get("r") == address
    )
    assert cell.find("main:f", ns) is not None
    cached = cell.find("main:v", ns)
    if cached is None:
        cached = ET.SubElement(cell, "{" + ns["main"] + "}v")
    cached.text = str(value)
    parts[sheet_path] = ET.tostring(sheet_xml, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as target_zip:
        for name, data in parts.items():
            target_zip.writestr(name, data)


@pytest.mark.parametrize(
    ("formula", "expected_multiplier", "expected_sheet", "expected_cell"),
    [
        ("=B2*1.4", 1.4, "修正后地下水", "B2"),
        ("=C3/1.25", 0.8, "修正后地下水", "C3"),
        ("=D4*1.6/1.27", 1.6 / 1.27, "修正后地下水", "D4"),
        ("=$B$2*1.4", 1.4, "修正后地下水", "B2"),
        ("= 1.4 * B2", 1.4, "修正后地下水", "B2"),
        ("=(B2*1.4)", 1.4, "修正后地下水", "B2"),
        ("=B2*(1.6/1.27)", 1.6 / 1.27, "修正后地下水", "B2"),
        ("='地下水'!B2*1.4", 1.4, "地下水", "B2"),
        ("=地下水!B2/1.25", 0.8, "地下水", "B2"),
    ],
)
def test_formula_parser_allowed_forms(
    tmp_path, formula, expected_multiplier, expected_sheet, expected_cell
):
    workbook = _workbook(tmp_path, formula)
    flag = parse_formula(
        formula,
        sheet="修正后地下水",
        cell="B2",
        workbook=workbook,
    )
    assert flag.status == "parsed"
    assert flag.multiplier == pytest.approx(expected_multiplier)
    assert flag.source_sheet == expected_sheet
    assert flag.source_cell == expected_cell


@pytest.mark.parametrize(
    "formula",
    [
        "=SUM(B2)*1.4",
        "=B2+1",
        "=B2-1",
        "=B2^2",
        "=B2&\"x\"",
        "=B2*C3",
        "=1.4/B2",
        "=B2/0",
    ],
)
def test_formula_parser_never_guesses_unsupported_expressions(tmp_path, formula):
    workbook = _workbook(tmp_path, formula)
    flag = parse_formula(formula, sheet="修正后地下水", cell="B2", workbook=workbook)
    assert flag.status == "含公式，未解析"
    assert flag.multiplier is None


@pytest.mark.parametrize("formula", ["='不存在'!B2*1.4", "=不存在!B2/1.25", "=B9999999*1.4"])
def test_formula_parser_marks_invalid_references(tmp_path, formula):
    workbook = _workbook(tmp_path, formula)
    flag = parse_formula(formula, sheet="修正后地下水", cell="B2", workbook=workbook)
    assert flag.status == "引用无效"
    assert flag.multiplier is None


def test_identify_formulas_preserves_source_and_missing_cache(tmp_path):
    workbook = _workbook(tmp_path, "='地下水'!B2*1.4", cached_value=None)
    flags = identify_formulas(workbook)
    assert len(flags) == 1
    assert flags[0].sheet == "修正后地下水"
    assert flags[0].cell == "B2"
    assert flags[0].formula_text == "='地下水'!B2*1.4"
    assert flags[0].source_sheet == "地下水"
    assert flags[0].source_cell == "B2"
    assert flags[0].cached_value is None


def test_identify_formulas_reads_xml_cached_value(tmp_path):
    workbook = _workbook(tmp_path, "='地下水'!B2*1.4", cached_value=140)
    flags = identify_formulas(workbook)
    assert len(flags) == 1
    assert flags[0].cached_value == pytest.approx(140)


def _pairing_book(tmp_path, corrected_na, *, formula="='地下水'!B3*1.4", raw_rows=None, use_formula=True):
    raw_rows = raw_rows or [
        ["皇甫川 地下水 原始检测", None, None],
        ["样品编号", "Na (mg/L)", "Cl (mg/L)", "SO4 (mg/L)"],
        ["D01", 100, 50, 10],
        ["D02", 200, 60, 20],
    ]
    corrected_rows = [
        ["皇甫川 修正后地下水", None, None],
        ["样品编号", "Na (mg/L)", "Cl (mg/L)", "SO4 (mg/L)"],
        ["D01", formula if use_formula else corrected_na, 70, 10],
        ["D03", 300, 80, 30],
        ["D03", 310, 81, 31],
    ]
    path = write_xlsx(
        tmp_path / "paired.xlsx",
        raw_rows,
        sheet_name="地下水",
        extra_sheets={"修正后地下水": corrected_rows},
    )
    if use_formula:
        _set_formula_cache(path, "修正后地下水", "B3", 140)
    return read_workbook(path)


def test_pairing_reports_ratios_missing_samples_duplicates_and_formula_source(tmp_path):
    report = pair_workbook_sheets(_pairing_book(tmp_path, None))
    statuses = {row.status for row in report.differences}
    assert any(row.sample_id == "D01" and row.ion == "Na" for row in report.differences)
    na = next(row for row in report.differences if row.sample_id == "D01" and row.ion == "Na")
    assert na.ratio == pytest.approx(1.4)
    assert na.formula_multiplier == pytest.approx(1.4)
    assert na.formula_multiplier_matches is True
    assert na.formula_source_matches_pair is True
    codes = {issue.code for issue in report.issues}
    assert "CORRECTED_SAMPLE_MISSING" in codes
    assert "DUPLICATE_SAMPLE_ID" in codes
    assert "FORMULA_DERIVED" in codes
    assert any(flag.cached_value == pytest.approx(140) for flag in report.formula_flags)
    assert "numeric_pair" in statuses
    assert not report.is_ready_for_computation
    json.dumps(report.to_dict(), ensure_ascii=False)


def test_pairing_flags_formula_reference_mismatch(tmp_path):
    report = pair_workbook_sheets(
        _pairing_book(tmp_path, None, formula="='地下水'!B4*1.4")
    )
    na = next(row for row in report.differences if row.sample_id == "D01" and row.ion == "Na")
    assert na.formula_source_matches_pair is False
    assert na.status == "公式来源与配对不一致，需人工确认"
    assert any(issue.code == "FORMULA_SOURCE_MISMATCH" for issue in report.issues)


def test_pairing_numeric_values_report_ratio_without_formula(tmp_path):
    report = pair_workbook_sheets(
        _pairing_book(tmp_path, 140, formula="=B3*1.4", use_formula=False)
    )
    na = next(row for row in report.differences if row.sample_id == "D01" and row.ion == "Na")
    assert na.ratio == pytest.approx(1.4)
    assert na.formula_multiplier is None


def test_pairing_confirmation_is_explicit_serializable_and_clears_only_one_issue(tmp_path):
    report = pair_workbook_sheets(_pairing_book(tmp_path, None))
    issue = next(item for item in report.unresolved_issues if item.code == "CORRECTED_SAMPLE_MISSING")
    confirmation = report.confirm(
        issue.issue_id,
        confirmed_by="reviewer",
        rationale="复核确认该修正样品无原始检测记录",
    )
    assert confirmation.confirmed_at
    payload = report.to_dict()
    assert payload["confirmations"][0]["rationale"]
    assert issue.issue_id not in payload["unresolved_issue_ids"]
    assert not report.is_ready_for_computation


def test_unpaired_formula_still_creates_unresolved_formula_issue(tmp_path):
    raw_rows = [
        ["皇甫川 地下水 原始检测", None, None],
        ["样品编号", "Na (mg/L)", "Cl (mg/L)", "SO4 (mg/L)"],
        ["D02", 200, 60, 20],
    ]
    report = pair_workbook_sheets(
        _pairing_book(tmp_path, None, raw_rows=raw_rows)
    )
    assert not any(row.sample_id == "D01" for row in report.differences)
    assert any(
        issue.code == "FORMULA_DERIVED"
        and issue.sheet == "修正后地下水"
        and "B3" in issue.cells
        for issue in report.unresolved_issues
    )
    assert not report.is_ready_for_computation
