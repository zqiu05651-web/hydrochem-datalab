"""Generate the deterministic Stage 2b-2 workbook fixture."""

from __future__ import annotations

import argparse
import posixpath
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import Workbook


ION_HEADERS = ["Na+", "K+", "Ca2+", "Mg2+", "HCO3-", "CO3 2-", "Cl-", "SO4 2-", "NO3-", "F-"]
UNITS = ["mg/L"] * len(ION_HEADERS)
SHEETS = (
    ("地下水", "原始地下水"),
    ("修正后地下水", "修正后地下水"),
    ("地表水", "原始地表水"),
    ("修正后地表水", "修正后地表水"),
)
_FIXED_MODIFIED_TIMESTAMP = "2026-01-01T00:00:00Z"


def _rows(title: str, corrected: bool):
    headers = ["样品编号", *ION_HEADERS, "K+Na", "实验室备注"]
    units = [None, *UNITS, "mg/L", None]
    baseline = [100, 5, 60, 20, 300, 0, 90, 80, 10, 1, "K+Na合并列待确认", "保留"]
    records = [
        ["D01", *baseline],
        ["D02", 109, 6, 61, 21, 310, 0, 91, 81, 10.5, 1.05, "", "与空格编号归一化冲突"],
        [" D02 ", 110, 6, 62, 21, "<0.05", 0, 92, 82, 11, 1.1, "", "含空格编号"],
        ["D001", 120, 7, 64, 22, "<检出限", 0, 94, 84, 12, 1.2, "", "不可并入D01"],
        ["D03", 130, 8, 66, 23, "ND", 0, 96, 86, 13, 1.3, "", "ND保留原文"],
        ["D04", 140, 9, 68, 24, 320, 0, 98, 88, 14, 1.4, "", ""],
        ["D05", 150, 10, 70, 25, 330, 0, 100, 90, 15, 1.5, "", "缺失值样例"],
        ["D05", 151, 10, 70, 25, 330, 0, 100, 90, 15, 1.5, "", "重复样品编号"],
        ["D08", 0, 4, 40, 15, 200, 0, 60, 55, 8, 0.8, "", "原始Na为零"],
    ]
    if corrected:
        # Formula sources point to the corresponding raw workbook cells.
        records[0][1] = "='地下水'!B6*1.4" if "地下水" in title else "='地表水'!B6*1.4"
        records[0][2] = "='地下水'!C6/1.25" if "地下水" in title else "='地表水'!C6/1.25"
        records[0][3] = "='地下水'!D6*1.6/1.27" if "地下水" in title else "='地表水'!D6*1.6/1.27"
        records[0][4] = "=('地下水'!E6*1.2)" if "地下水" in title else "=('地表水'!E6*1.2)"
        records[0][5] = "=SUM('地下水'!F6)*1.1" if "地下水" in title else "=SUM('地表水'!F6)*1.1"
        records[0][6] = "='地下水'!G6*1.1" if "地下水" in title else "='地表水'!G6*1.1"
        records[0][7] = "='地下水'!H6*1.1" if "地下水" in title else "='地表水'!H6*1.1"
        records[0][8] = "='地下水'!I6*1.1" if "地下水" in title else "='地表水'!I6*1.1"
        records[0][9] = "='地下水'!J6*1.1" if "地下水" in title else "='地表水'!J6*1.1"
        records[0][10] = "='地下水'!K6*1.1" if "地下水" in title else "='地表水'!K6*1.1"
        records[3][1] = "='地下水'!B9*1.5" if "地下水" in title else "='地表水'!B9*1.5"
        records[5][1] = "='地下水'!B11*1.5" if "地下水" in title else "='地表水'!B11*1.5"
        # A corrected-only sample exercises unmatched corrected records.
        records.append(["D99", 160, 11, 72, 26, 340, 0, 102, 92, 16, 1.6, "", "修正表多余样品"])
        records.append(["D06", 170, 12, 74, 27, 350, 0, 104, 94, 17, 1.7, "", "原始表缺少该样品"])
    else:
        records.append(["D07", 180, 13, 76, 28, 360, 0, 106, 96, 18, 1.8, "", "修正表缺少该样品"])
    # Actual blank cell, not a textual or numeric zero.
    records[5][5] = None
    rows = [[title], ["皇甫川流域水化学检测模拟数据"], ["仅作流程验收，不代表实测结果"], headers, units]
    rows.extend(records)
    rows.append(["平均值", None, None, None, None, None, None, None, None, None, None, None, "汇总行"])
    if corrected:
        # Formula examples live outside the mapped data table and reference real cells.
        rows[5].extend([
            "=B6*1.4", "=C7/1.25", "=D8*1.6/1.27", "=$B$6*1.4",
            "=(B6*1.4)", "=SUM(B6)*1.4", "=B7*1.4",
        ])
    return rows


def _write_cached_values(path: Path, formulas: dict[tuple[str, str], float]) -> None:
    ns = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "office": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "package": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    ET.register_namespace("", ns["main"])
    with zipfile.ZipFile(path, "r") as source:
        parts = {item.filename: source.read(item.filename) for item in source.infolist()}
    core_properties = ET.fromstring(parts["docProps/core.xml"])
    modified = core_properties.find(
        "{http://purl.org/dc/terms/}modified"
    )
    if modified is None or modified.text is None:
        raise ValueError("工作簿缺少 docProps/core.xml 的 dcterms:modified")
    previous_timestamp = modified.text.encode("utf-8")
    if parts["docProps/core.xml"].count(previous_timestamp) != 1:
        raise ValueError("无法唯一定位 docProps/core.xml 的 dcterms:modified 值")
    parts["docProps/core.xml"] = parts["docProps/core.xml"].replace(
        previous_timestamp,
        _FIXED_MODIFIED_TIMESTAMP.encode("utf-8"),
        1,
    )
    wb = ET.fromstring(parts["xl/workbook.xml"])
    rel_id_by_name = {
        sheet.attrib["name"]: sheet.attrib["{" + ns["office"] + "}id"]
        for sheet in wb.findall("main:sheets/main:sheet", ns)
    }
    rels = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    target_by_id = {item.attrib["Id"]: item.attrib["Target"] for item in rels.findall("package:Relationship", ns)}
    sheet_path_by_name = {
        name: posixpath.normpath(target_by_id[rel_id].lstrip("/"))
        for name, rel_id in rel_id_by_name.items()
    }
    for (sheet_name, address), value in formulas.items():
        part = sheet_path_by_name[sheet_name]
        root = ET.fromstring(parts[part])
        cell = next(node for node in root.findall(".//main:c", ns) if node.attrib.get("r") == address)
        if cell.find("main:f", ns) is None:
            continue
        cached = cell.find("main:v", ns)
        if cached is None:
            cached = ET.SubElement(cell, "{" + ns["main"] + "}v")
        cached.text = str(value)
        parts[part] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for name, data in parts.items():
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                target.writestr(info, data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def make_sample_xlsx(destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet_name, title in SHEETS:
        ws = workbook.create_sheet(sheet_name)
        for row in _rows(title, sheet_name.startswith("修正后")):
            ws.append(row)
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    workbook.calculation.calcMode = "auto"
    workbook.properties.created = datetime(2026, 1, 1)
    workbook.properties.modified = datetime(2026, 1, 1)
    workbook.save(destination)
    cache_values = {}
    for sheet_name, _ in SHEETS:
        if sheet_name.startswith("修正后"):
            raw_sheet = "地下水" if "地下水" in sheet_name else "地表水"
            for col, multiplier in zip("BCDEFGHIJK", (1.4, 0.8, 1.6 / 1.27, 1.2, 1.1, 1.1, 1.1, 1.1, 1.1, 1.1)):
                raw_value = workbook[raw_sheet][f"{col}6"].value
                cache_values[(sheet_name, f"{col}6")] = float(raw_value) * multiplier
            for address, source, multiplier in (
                ("N6", "B6", 1.4), ("O6", "C7", 1 / 1.25),
                ("P6", "D8", 1.6 / 1.27), ("Q6", "B6", 1.4), ("R6", "B6", 1.4),
            ):
                source_value = cache_values.get((sheet_name, source), workbook[sheet_name][source].value)
                cache_values[(sheet_name, address)] = float(source_value) * multiplier
            cache_values[(sheet_name, "B9")] = 168.0
    _write_cached_values(destination, cache_values)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", type=Path, default=Path("tests/fixtures/sample_hydrochem.xlsx"))
    args = parser.parse_args()
    print(make_sample_xlsx(args.destination))


if __name__ == "__main__":
    main()
