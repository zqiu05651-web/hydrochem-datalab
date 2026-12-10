"""column_mapper.py 测试：离子/属性同义词、单位、冲突、未知列、危险写法。"""

from __future__ import annotations

import pytest

from column_mapper import (
    ColumnMappingReport,
    extract_unit,
    identify_header,
    map_headers,
    normalize_header,
)


@pytest.mark.parametrize(
    "header, field",
    [
        ("Na", "Na"),
        ("Na⁺", "Na"),
        ("钠", "Na"),
        ("钠离子", "Na"),
        ("Sodium", "Na"),
        ("K⁺", "K"),
        ("钾", "K"),
        ("Ca2+", "Ca"),
        ("钙离子", "Ca"),
        ("Ca²⁺", "Ca"),
        ("Mg", "Mg"),
        ("镁", "Mg"),
        ("HCO3-", "HCO3"),
        ("HCO₃⁻", "HCO3"),
        ("碳酸氢根", "HCO3"),
        ("重碳酸盐", "HCO3"),
        ("CO3 2-", "CO3"),
        ("碳酸根", "CO3"),
        ("Cl-", "Cl"),
        ("氯离子", "Cl"),
        ("氯化物", "Cl"),
        ("SO4 2-", "SO4"),
        ("硫酸盐", "SO4"),
        ("NO3-", "NO3"),
        ("硝酸盐", "NO3"),
        ("F-", "F"),
        ("氟化物", "F"),
        ("NH4+", "NH4"),
        ("铵根", "NH4"),
        ("NO2-", "NO2"),
        ("亚硝酸盐", "NO2"),
        ("样品编号", "sample_id"),
        ("pH", "pH"),
        ("TDS", "TDS"),
        ("总溶解固体", "TDS"),
        ("电导率", "EC"),
        ("EC", "EC"),
        ("水温", "TEMP"),
    ],
)
def test_identify_header_fields(header, field):
    match = identify_header(header)
    assert match.field == field
    assert match.confidence in ("high", "medium", "low")


def test_ion_and_property_kinds_are_distinguished():
    assert identify_header("Na⁺").kind == "ion"
    assert identify_header("样品编号").kind == "property"
    assert identify_header("采样时间").kind == "unknown"


def test_normalize_header_handles_fullwidth_and_subscripts():
    assert normalize_header("Ｎａ⁺（mg/L）") == "na+"
    assert normalize_header("SO₄²⁻") == "so42-"
    assert normalize_header(" 钙 （mg/L） ") == "钙"


# =====================================================================
# 单位
# =====================================================================
@pytest.mark.parametrize(
    "text, canonical, supported",
    [
        ("Na⁺ (mg/L)", "mg/L", True),
        ("SO4²⁻ (meq/L)", "meq/L", True),
        ("Ca (mmol/L)", "mmol/L", True),
        ("Ca (μg/L)", None, False),
        ("Ca (ug/L)", None, False),
        ("Ca (g/L)", None, False),
        ("电导率 (µS/cm)", None, False),
        ("电导率 (mS/cm)", None, False),
    ],
)
def test_extract_unit_supported_flags(text, canonical, supported):
    unit = extract_unit(text)
    assert unit is not None
    assert unit.canonical == canonical
    assert unit.supported is supported


def test_extract_unit_returns_none_without_unit():
    assert extract_unit("Na⁺") is None
    assert extract_unit("Na (ppm)") is None  # ppm 不是受支持单位，不识别为浓度单位


def test_header_unit_is_carried_but_not_converted():
    match = identify_header("Na⁺ (mg/L)")
    assert match.unit == "mg/L"
    assert match.unit_supported is True
    # μg/L 保留原文，不擅自换算
    low = identify_header("Ca²⁺ (μg/L)")
    assert low.unit_text == "μg/L"
    assert low.unit is None
    assert low.unit_supported is False
    assert low.needs_confirmation is True


# =====================================================================
# 整行映射：冲突 / 缺单位 / 未知列
# =====================================================================
def test_map_headers_full_row_high_confidence():
    report = map_headers(
        ["样品编号", "Na⁺ (mg/L)", "Ca²⁺ (mg/L)", "Mg²⁺ (mg/L)", "HCO3⁻ (mg/L)"]
    )
    assert isinstance(report, ColumnMappingReport)
    assert report.ion_columns == {
        "Na": "Na⁺ (mg/L)",
        "Ca": "Ca²⁺ (mg/L)",
        "Mg": "Mg²⁺ (mg/L)",
        "HCO3": "HCO3⁻ (mg/L)",
    }
    assert report.conflicts == ()
    assert report.unknown_columns == ()
    assert report.missing_units == ()
    assert report.needs_confirmation is False


def test_missing_unit_is_flagged_not_assumed():
    report = map_headers(["Na⁺", "Ca²⁺ (mg/L)"])
    assert "Na⁺" in report.missing_units
    assert report.needs_confirmation is True
    na_item = report.items[0]
    assert na_item.unit is None
    assert na_item.needs_confirmation is True
    assert any("不默认 mg/L" in note for note in na_item.notes)


def test_duplicate_field_is_conflict_not_merged():
    report = map_headers(["Na⁺", "Na (mg/L)"])
    assert len(report.conflicts) == 1
    conflict = report.conflicts[0]
    assert conflict["field"] == "Na"
    assert conflict["columns"] == ["Na⁺", "Na (mg/L)"]
    assert "Na" not in report.ion_columns
    assert all(item.needs_confirmation for item in report.items)
    assert report.needs_confirmation is True


def test_unknown_columns_are_preserved():
    report = map_headers(["采样时间", "备注", "Na⁺ (mg/L)"])
    assert report.unknown_columns == ("采样时间", "备注")
    assert report.items[0].field is None
    assert report.items[0].kind == "unknown"
    assert report.ion_columns == {"Na": "Na⁺ (mg/L)"}


def test_k_na_merged_column_requires_confirmation():
    match = identify_header("K+Na (mg/L)")
    assert match.field == "Na_K"
    assert match.kind == "ion_group"
    assert match.needs_confirmation is True
    assert any("K+Na" in note for note in match.notes)

    report = map_headers(["样品编号", "K+Na (mg/L)", "Ca²⁺ (mg/L)"])
    assert "Na_K" not in report.ion_columns
    assert report.needs_confirmation is True


def test_nitrogen_basis_is_flagged():
    match = identify_header("NO3-N (mg/L)")
    assert match.field == "NO3"
    assert match.needs_confirmation is True
    assert any("以 N 计" in note for note in match.notes)

    chinese = identify_header("硝酸盐（以N计）(mg/L)")
    assert chinese.field == "NO3"
    assert chinese.needs_confirmation is True


def test_chinese_typo_is_not_fuzzy_matched():
    # 中文差一个字就是另一种离子，禁止模糊匹配
    assert identify_header("硝盐").kind == "unknown"
    assert identify_header("氯化务").kind == "unknown"


def test_ascii_typo_fuzzy_match_is_low_confidence():
    match = identify_header("Calcim (mg/L)")
    assert match.field == "Ca"
    assert match.method == "fuzzy"
    assert match.confidence == "low"
    assert match.needs_confirmation is True


def test_report_to_dict_is_serialisable():
    report = map_headers(["样品编号", "Na⁺ (mg/L)"])
    payload = report.to_dict()
    assert payload["ion_columns"] == {"Na": "Na⁺ (mg/L)"}
    assert payload["items"][0]["original"] == "样品编号"
    assert payload["needs_confirmation"] is False


# =====================================================================
# 独立单位行（多层表头）
# =====================================================================
def test_separate_unit_row_is_used_instead_of_missing_unit():
    report = map_headers(
        ["样品编号", "Na⁺", "Ca²⁺", "Mg²⁺"],
        units=[None, "mg/L", "mg/L", "mg/L"],
    )
    assert report.missing_units == ()
    assert report.needs_confirmation is False
    assert report.items[1].unit == "mg/L"
    assert report.items[1].unit_supported is True


def test_separate_unit_row_with_unsupported_unit():
    report = map_headers(["Na⁺"], units=["μg/L"])
    assert report.items[0].unit_supported is False
    assert report.needs_confirmation is True


def test_units_length_mismatch_raises():
    with pytest.raises(ValueError):
        map_headers(["Na⁺"], units=["mg/L", "mg/L"])