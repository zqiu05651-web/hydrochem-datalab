"""core.units 测试：三种单位严格区分、公式正确、异常明确、NaN/Series 行为。"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from core.constants import ION_KEYS, IONS, UnknownIonError
from core.units import (
    KIND_AMOUNT,
    KIND_EQUIVALENT,
    KIND_MASS,
    SUPPORTED_UNITS,
    UNIT_MEQ_L,
    UNIT_MG_L,
    UNIT_MMOL_L,
    MissingColumnError,
    MissingIonError,
    NonFiniteValueError,
    UnitError,
    UnknownUnitError,
    canonical_unit,
    convert,
    convert_concentration,
    convert_dataframe,
    equivalent_weight,
    meq_to_mg,
    meq_to_mmol,
    mg_to_meq,
    mg_to_mmol,
    mmol_to_meq,
    mmol_to_mg,
    normalize_unit,
    unit_kind,
)


def test_supported_units_are_exactly_three():
    assert SUPPORTED_UNITS == (UNIT_MG_L, UNIT_MMOL_L, UNIT_MEQ_L)
    assert UNIT_MG_L == "mg/L"
    assert UNIT_MMOL_L == "mmol/L"
    assert UNIT_MEQ_L == "meq/L"


ION_MASS_CA = IONS["Ca"].molar_mass


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mg/L", UNIT_MG_L),
        ("MG/L", UNIT_MG_L),
        ("mg l-1", UNIT_MG_L),
        ("mg·L⁻¹", UNIT_MG_L),
        ("毫克/升", UNIT_MG_L),
        ("mmol/L", UNIT_MMOL_L),
        ("mmol L-1", UNIT_MMOL_L),
        ("毫摩尔/升", UNIT_MMOL_L),
        ("meq/L", UNIT_MEQ_L),
        ("mEq/L", UNIT_MEQ_L),
        ("meq·L⁻¹", UNIT_MEQ_L),
        ("毫当量/升", UNIT_MEQ_L),
    ],
)
def test_canonical_unit_accepts_documented_variants(text, expected):
    assert canonical_unit(text) == expected


def test_normalize_unit_is_only_a_lookup_key():
    assert normalize_unit("mg·L⁻¹") == "mgl-1"
    assert normalize_unit(" MEQ/L ") == "meq/l"


@pytest.mark.parametrize("bad", ["µg/L", "g/L", "mg/kg", "mol/L", "ppm", "", None])
def test_unknown_unit_raises_with_clear_message(bad):
    with pytest.raises(UnknownUnitError) as excinfo:
        canonical_unit(bad)
    message = str(excinfo.value)
    assert "mg/L" in message and "meq/L" in message


def test_unit_kinds_are_distinct():
    assert unit_kind(UNIT_MG_L) == KIND_MASS
    assert unit_kind(UNIT_MMOL_L) == KIND_AMOUNT
    assert unit_kind(UNIT_MEQ_L) == KIND_EQUIVALENT


def test_mg_to_meq_uses_charge_and_molar_mass():
    # meq/L = mg/L × |z| / M
    assert mg_to_meq(100.0, "Na") == pytest.approx(100.0 * 1 / 22.990, rel=1e-12)
    assert mg_to_meq(60.0, "Ca") == pytest.approx(60.0 * 2 / 40.078, rel=1e-12)
    assert mg_to_meq(300.0, "HCO3") == pytest.approx(300.0 * 1 / 61.017, rel=1e-12)
    assert mg_to_meq(80.0, "SO4") == pytest.approx(80.0 * 2 / 96.06, rel=1e-12)


@pytest.mark.parametrize(
    "mg_value, ion, expected_meq",
    [
        (100.0, "Na", 4.3497173),
        (5.0, "K", 0.1278838),
        (60.0, "Ca", 2.9941614),
        (20.0, "Mg", 1.6457519),
        (300.0, "HCO3", 4.9166626),
        (90.0, "Cl", 2.5387870),
        (80.0, "SO4", 1.6656257),
        (10.0, "NO3", 0.1612799),
        (1.0, "F", 0.0526371),
    ],
)
def test_mg_to_meq_golden_values(mg_value, ion, expected_meq):
    """黄金样品 A 的逐离子 meq（规格书 ΣC≈9.117、ΣA≈9.335 的来源）。"""
    assert mg_to_meq(mg_value, ion) == pytest.approx(expected_meq, abs=1e-6)


def test_mmol_to_meq_is_charge_times_amount():
    assert mmol_to_meq(1.0, "Ca") == pytest.approx(2.0)
    assert mmol_to_meq(1.0, "Na") == pytest.approx(1.0)
    assert mmol_to_meq(1.0, "SO4") == pytest.approx(2.0)


def test_meq_to_mmol_and_mg_to_mmol():
    assert meq_to_mmol(2.0, "SO4") == pytest.approx(1.0)
    assert mg_to_mmol(ION_MASS_CA, "Ca") == pytest.approx(1.0)
    assert mmol_to_mg(1.0, "Ca") == pytest.approx(ION_MASS_CA)
    assert meq_to_mg(1.0, "Ca") == pytest.approx(ION_MASS_CA / 2.0)
    assert meq_to_mg(1.0, "HCO3") == pytest.approx(61.017)


@pytest.mark.parametrize("ion", ION_KEYS)
def test_round_trip_mg_meq_mg(ion):
    original = 123.456
    assert meq_to_mg(mg_to_meq(original, ion), ion) == pytest.approx(original, rel=1e-12)


@pytest.mark.parametrize("ion", ION_KEYS)
def test_round_trip_mg_mmol_mg(ion):
    original = 7.89
    assert mmol_to_mg(mg_to_mmol(original, ion), ion) == pytest.approx(original, rel=1e-12)


def test_cross_unit_conversion_requires_ion():
    with pytest.raises(MissingIonError):
        convert(1.0, UNIT_MG_L, UNIT_MEQ_L)
    with pytest.raises(MissingIonError):
        convert(1.0, UNIT_MMOL_L, UNIT_MEQ_L)
    with pytest.raises(MissingIonError):
        mg_to_meq(1.0, None)


def test_same_unit_needs_no_ion_and_rejects_unknown_unit():
    assert convert(2.5, UNIT_MG_L, "mg/l") == pytest.approx(2.5)
    with pytest.raises(UnknownUnitError):
        convert(2.5, UNIT_MG_L, "µg/L")


def test_unknown_ion_raises():
    with pytest.raises(UnknownIonError):
        mg_to_meq(1.0, "Fe")


def test_non_numeric_values_raise_unit_error():
    with pytest.raises(UnitError):
        convert(["abc"], UNIT_MG_L, UNIT_MEQ_L, ion="Na")
    with pytest.raises(UnitError):
        convert(None, UNIT_MG_L, UNIT_MEQ_L, ion="Na")


def test_series_in_series_out_preserves_metadata():
    series = pd.Series([100.0, np.nan], index=["S1", "S2"], name="Na")
    result = mg_to_meq(series, "Na")
    assert isinstance(result, pd.Series)
    assert result.index.tolist() == ["S1", "S2"]
    assert result.name == "Na"
    assert result.iloc[0] == pytest.approx(4.3497173, abs=1e-6)
    assert pd.isna(result.iloc[1])


def test_scalar_in_float_out_and_sequence_in_array_out():
    assert isinstance(mg_to_meq(100.0, "Na"), float)
    array_result = mg_to_meq([100.0, 200.0], "Na")
    assert isinstance(array_result, np.ndarray)
    assert array_result[1] == pytest.approx(2 * 4.3497173, abs=1e-6)


def test_negative_values_pass_through_unchanged():
    # 单位换算不负责判断负值是否合理，只忠实地换算
    assert mg_to_meq(-10.0, "Na") == pytest.approx(-10.0 / 22.990)


def test_equivalent_weight_helper_delegates_to_constants():
    assert equivalent_weight("Ca") == pytest.approx(20.039)
    assert equivalent_weight("so4") == pytest.approx(48.03)
    for ion in ION_KEYS:
        assert equivalent_weight(ion) == pytest.approx(IONS[ion].molar_mass / IONS[ion].charge)


# =====================================================================
# convert_concentration：单值严格换算入口
# =====================================================================
def test_convert_concentration_mg_to_meq():
    assert convert_concentration(100.0, "Na", "mg/L", "meq/L") == pytest.approx(
        4.3497173, abs=1e-6
    )
    assert convert_concentration(60.0, "Ca", "mg/L", "meq/L") == pytest.approx(
        2.9941614, abs=1e-6
    )


def test_convert_concentration_mmol_to_meq():
    assert convert_concentration(1.0, "Ca", "mmol/L", "meq/L") == pytest.approx(2.0)
    assert convert_concentration(3.0, "SO4", "mmol/L", "meq/L") == pytest.approx(6.0)


def test_convert_concentration_meq_to_mg():
    assert convert_concentration(1.0, "Ca", "meq/L", "mg/L") == pytest.approx(20.039)
    assert convert_concentration(2.0, "HCO3", "meq/L", "mg/L") == pytest.approx(122.034)


def test_convert_concentration_nan_returns_nan():
    assert math.isnan(convert_concentration(float("nan"), "Na", "mg/L", "meq/L"))
    assert math.isnan(convert_concentration(np.nan, "Ca", "meq/L", "mg/L"))


def test_convert_concentration_unknown_ion():
    with pytest.raises(UnknownIonError):
        convert_concentration(1.0, "Fe", "mg/L", "meq/L")


def test_convert_concentration_unknown_unit():
    with pytest.raises(UnknownUnitError) as excinfo:
        convert_concentration(1.0, "Na", "µg/L", "meq/L")
    assert isinstance(excinfo.value, UnitError)


@pytest.mark.parametrize("infinite", [float("inf"), float("-inf")])
def test_convert_concentration_rejects_infinite(infinite):
    with pytest.raises(NonFiniteValueError) as excinfo:
        convert_concentration(infinite, "Na", "mg/L", "meq/L")
    assert isinstance(excinfo.value, UnitError)


@pytest.mark.parametrize("bad", [None, "100", True, [100.0], pd.Series([100.0])])
def test_convert_concentration_rejects_non_scalar(bad):
    with pytest.raises(UnitError):
        convert_concentration(bad, "Na", "mg/L", "meq/L")


def test_convert_concentration_reuses_convert_formula():
    for ion in ION_KEYS:
        for value in (0.5, 12.3, 999.0):
            assert convert_concentration(value, ion, "mg/L", "meq/L") == pytest.approx(
                mg_to_meq(value, ion), rel=1e-12
            )
            assert convert_concentration(value, ion, "mmol/L", "meq/L") == pytest.approx(
                mmol_to_meq(value, ion), rel=1e-12
            )


# =====================================================================
# convert_dataframe：整表严格换算
# =====================================================================
def _raw_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Na": [100.0, np.nan],
            "Ca": [60.0, 40.0],
            "Cl": [90.0, 35.45],
            "备注": ["S1", "S2"],
        },
        index=["S1", "S2"],
    )


def test_convert_dataframe_multiple_columns():
    df = _raw_frame()
    out = convert_dataframe(df, {"Na": "mg/L", "Ca": "mg/L", "Cl": "mg/L"}, "meq/L")
    assert out.loc["S1", "Na"] == pytest.approx(4.3497173, abs=1e-6)
    assert out.loc["S1", "Ca"] == pytest.approx(2.9941614, abs=1e-6)
    assert out.loc["S1", "Cl"] == pytest.approx(2.5387870, abs=1e-6)
    assert math.isnan(out.loc["S2", "Na"])  # NaN 保留
    assert list(out.columns) == list(df.columns)
    assert out.index.equals(df.index)


def test_convert_dataframe_does_not_modify_input():
    df = _raw_frame()
    snapshot = df.copy(deep=True)
    convert_dataframe(df, {"Na": "mg/L", "Ca": "mg/L"}, "meq/L")
    pd.testing.assert_frame_equal(df, snapshot)


def test_convert_dataframe_keeps_unmapped_columns_untouched():
    df = _raw_frame()
    out = convert_dataframe(df, {"Ca": "mg/L"}, "meq/L")
    assert out["Na"].tolist()[0] == 100.0
    assert out["Cl"].equals(df["Cl"])
    assert out["备注"].tolist() == ["S1", "S2"]
    assert out["Na"].dtype == df["Na"].dtype
    assert out["备注"].dtype == df["备注"].dtype


def test_convert_dataframe_missing_mapped_column_raises():
    with pytest.raises(MissingColumnError):
        convert_dataframe(_raw_frame(), {"SO4": "mg/L"}, "meq/L")


def test_convert_dataframe_unknown_ion_and_unit():
    with pytest.raises(UnknownIonError):
        convert_dataframe(_raw_frame(), {"Fe": "mg/L"}, "meq/L")
    with pytest.raises(UnknownUnitError):
        convert_dataframe(_raw_frame(), {"Na": "g/L"}, "meq/L")


def test_convert_dataframe_rejects_infinite_column():
    df = _raw_frame()
    df.loc["S1", "Na"] = np.inf
    with pytest.raises(NonFiniteValueError):
        convert_dataframe(df, {"Na": "mg/L"}, "meq/L")


def test_convert_dataframe_empty_map_returns_independent_copy():
    df = _raw_frame()
    out = convert_dataframe(df, {}, "meq/L")
    pd.testing.assert_frame_equal(out, df)
    assert out is not df


def test_convert_dataframe_matches_by_symbol_column_name():
    df = pd.DataFrame({"Ca2+": [40.078]})
    out = convert_dataframe(df, {"Ca": "mg/L"}, "mmol/L")
    assert out.loc[0, "Ca2+"] == pytest.approx(1.0)


def test_convert_dataframe_to_mmol_and_back():
    df = pd.DataFrame({"Ca": [40.078]})
    out = convert_dataframe(df, {"Ca": "mg/L"}, "mmol/L")
    assert out.loc[0, "Ca"] == pytest.approx(1.0)
    back = convert_dataframe(out, {"Ca": "mmol/L"}, "mg/L")
    assert back.loc[0, "Ca"] == pytest.approx(40.078)