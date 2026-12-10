"""core.constants 测试：离子表、当量质量推导、阈值、名称识别、不可变性。"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from core.constants import (
    CBE_PASS_LIMIT_PCT,
    CBE_WARN_LIMIT_PCT,
    CONSTANTS_VERSION,
    DEFAULT_ANIONS,
    DEFAULT_CATIONS,
    DEFAULT_CBE_THRESHOLDS,
    ION_KEYS,
    IONS,
    OPTIONAL_IONS,
    REQUIRED_IONS,
    STATUS_FAIL,
    STATUS_NOT_COMPUTABLE,
    STATUS_PASS,
    STATUS_WARNING,
    CBEThresholds,
    UnknownIonError,
    canonical_ion_key,
    get_ion,
    ion_label,
    ion_labels,
    normalize_ion_text,
    try_ion_key,
)

CORE_DIR = Path(__file__).resolve().parents[1] / "core"


def test_ion_table_covers_required_ions():
    assert set(ION_KEYS) == {
        "Na", "K", "Ca", "Mg", "HCO3", "CO3", "Cl", "SO4", "NO3", "F", "NH4", "NO2",
    }
    assert len(ION_KEYS) == len(set(ION_KEYS)) == 12


@pytest.mark.parametrize(
    "key, molar_mass, charge, category",
    [
        ("Na", 22.990, 1, "cation"),
        ("K", 39.098, 1, "cation"),
        ("Ca", 40.078, 2, "cation"),
        ("Mg", 24.305, 2, "cation"),
        ("HCO3", 61.017, 1, "anion"),
        ("CO3", 60.009, 2, "anion"),
        ("Cl", 35.45, 1, "anion"),
        ("SO4", 96.06, 2, "anion"),
        ("NO3", 62.004, 1, "anion"),
        ("F", 18.998, 1, "anion"),
        ("NH4", 18.039, 1, "cation"),
        ("NO2", 46.005, 1, "anion"),
    ],
)
def test_ion_molar_mass_and_charge(key, molar_mass, charge, category):
    ion = IONS[key]
    assert ion.molar_mass == pytest.approx(molar_mass, rel=1e-12)
    assert ion.charge == charge
    assert ion.category == category
    assert ion.signed_charge == (charge if category == "cation" else -charge)


@pytest.mark.parametrize("key", ION_KEYS)
def test_equivalent_weight_is_derived_not_hardcoded(key):
    """当量质量必须 == M/|z|，不允许表里另存一个四舍五入值。"""
    ion = IONS[key]
    assert ion.equivalent_weight == pytest.approx(ion.molar_mass / ion.charge, rel=1e-15)
    assert ion.equivalent_weight > 0


@pytest.mark.parametrize(
    "key, expected",
    [
        ("Ca", 20.04),
        ("Mg", 12.15),
        ("SO4", 48.03),
        ("Na", 22.99),
        ("HCO3", 61.017),
        ("CO3", 30.0045),
        ("NH4", 18.039),
    ],
)
def test_equivalent_weight_expected_values(key, expected):
    assert IONS[key].equivalent_weight == pytest.approx(expected, abs=0.005)


@pytest.mark.parametrize("key", ["Ca", "Mg", "CO3", "SO4"])
def test_divalent_equivalent_weight_differs_from_molar_mass(key):
    """若有人把 M 误当 M/|z|，这条会炸。"""
    ion = IONS[key]
    assert abs(ion.equivalent_weight - ion.molar_mass) > 1.0


def test_required_ions_are_the_six_documented_ones():
    assert REQUIRED_IONS == ("Na", "Ca", "Mg", "HCO3", "Cl", "SO4")


def test_required_ions_are_all_counted_in_default_sides():
    assert set(REQUIRED_IONS) <= set(DEFAULT_CATIONS) | set(DEFAULT_ANIONS)
    for ion in REQUIRED_IONS:
        side = DEFAULT_CATIONS if IONS[ion].category == "cation" else DEFAULT_ANIONS
        assert ion in side


def test_default_sides_split_by_charge():
    assert DEFAULT_CATIONS == ("Na", "K", "Ca", "Mg")
    assert DEFAULT_ANIONS == ("HCO3", "CO3", "Cl", "SO4", "NO3", "F")
    for ion in DEFAULT_CATIONS:
        assert IONS[ion].category == "cation"
    for ion in DEFAULT_ANIONS:
        assert IONS[ion].category == "anion"


def test_optional_ions_are_excluded_from_default_cbe():
    assert OPTIONAL_IONS == ("NH4", "NO2")
    for ion in OPTIONAL_IONS:
        assert IONS[ion].default_in_cbe is False
        assert ion not in DEFAULT_CATIONS
        assert ion not in DEFAULT_ANIONS


def test_ion_table_is_read_only():
    with pytest.raises(TypeError):
        IONS["Na"] = IONS["K"]  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        IONS["Na"].molar_mass = 1.0  # type: ignore[misc]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Na", "Na"),
        ("Na+", "Na"),
        ("Na⁺", "Na"),
        ("na", "Na"),
        ("Ｎａ", "Na"),
        ("Ca2+", "Ca"),
        ("Ca²⁺", "Ca"),
        ("Mg2+", "Mg"),
        ("K+", "K"),
        ("SO4", "SO4"),
        ("SO₄²⁻", "SO4"),
        ("SO42-", "SO4"),
        ("SO4 2-", "SO4"),
        ("SO4--", "SO4"),
        ("HCO3-", "HCO3"),
        ("ＨＣＯ₃⁻", "HCO3"),
        ("CO3 2-", "CO3"),
        ("CO₃²⁻", "CO3"),
        ("cl-", "Cl"),
        ("NO3⁻", "NO3"),
        ("NO₃⁻", "NO3"),
        ("NH4+", "NH4"),
        ("NH₄⁺", "NH4"),
        ("F⁻", "F"),
        ("NO2-", "NO2"),
    ],
)
def test_ion_alias_recognition(text, expected):
    assert try_ion_key(text) == expected
    assert canonical_ion_key(text) == expected


def test_normalize_ion_text_examples():
    assert normalize_ion_text("ＨＣＯ₃⁻") == "HCO3-"
    assert normalize_ion_text("SO₄²⁻") == "SO42-"
    assert normalize_ion_text(" ca 2+ ") == "CA2+"


def test_unknown_ion_is_rejected_not_guessed():
    assert try_ion_key("Fe") is None
    assert try_ion_key("Na (mg/L)") is None  # 带单位的列名不由本模块猜
    assert try_ion_key(None) is None
    assert try_ion_key("") is None
    with pytest.raises(UnknownIonError):
        canonical_ion_key("Fe")
    with pytest.raises(UnknownIonError):
        get_ion("Zn2+")


def test_ion_label_helpers():
    assert ion_label("Ca") == "Ca²⁺"
    assert ion_label("ca2+") == "Ca²⁺"
    assert ion_label("Ca", with_name=True) == "Ca²⁺(钙)"
    assert ion_labels(("Na", "Cl")) == "Na⁺、Cl⁻"


def test_cbe_thresholds_defaults_and_status_literals():
    assert DEFAULT_CBE_THRESHOLDS.pass_limit_pct == pytest.approx(CBE_PASS_LIMIT_PCT)
    assert DEFAULT_CBE_THRESHOLDS.warn_limit_pct == pytest.approx(CBE_WARN_LIMIT_PCT)
    assert (STATUS_PASS, STATUS_WARNING, STATUS_FAIL, STATUS_NOT_COMPUTABLE) == (
        "合格", "警告", "不合格", "不可计算",
    )


def test_cbe_thresholds_validation():
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit_pct=10.0, warn_limit_pct=5.0)
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit_pct=5.0, warn_limit_pct=5.0)
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit_pct=-1.0, warn_limit_pct=5.0)
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit_pct=float("nan"), warn_limit_pct=5.0)
    assert CBEThresholds().as_dict() == {"pass_limit_pct": 5.0, "warn_limit_pct": 10.0}


# =====================================================================
# 常数版本与阈值参数别名（2026-11-23 复核后新增）
# =====================================================================
def test_constants_version_is_stable_and_defined_once():
    assert isinstance(CONSTANTS_VERSION, str)
    assert re.fullmatch(r"\d+\.\d+\.\d+", CONSTANTS_VERSION) is not None
    pattern = re.compile(r"^CONSTANTS_VERSION\s*=", re.MULTILINE)
    owners = [
        path.name
        for path in sorted(CORE_DIR.glob("*.py"))
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert owners == ["constants.py"], f"版本号被多处定义：{owners}"


def test_threshold_alias_fields_match_legacy_fields():
    thr = CBEThresholds(pass_limit=2.0, warn_limit=6.0)
    assert thr.pass_limit_pct == 2.0
    assert thr.pass_limit == 2.0
    assert thr.warn_limit_pct == 6.0
    assert thr.warn_limit == 6.0
    assert thr.as_dict() == {"pass_limit_pct": 2.0, "warn_limit_pct": 6.0}


def test_threshold_legacy_names_still_work():
    thr = CBEThresholds(pass_limit_pct=3.0, warn_limit_pct=7.0)
    assert thr.as_dict() == {"pass_limit_pct": 3.0, "warn_limit_pct": 7.0}
    assert CBEThresholds(2.0, 6.0).as_dict() == {"pass_limit_pct": 2.0, "warn_limit_pct": 6.0}
    assert CBEThresholds().as_dict() == {
        "pass_limit_pct": CBE_PASS_LIMIT_PCT,
        "warn_limit_pct": CBE_WARN_LIMIT_PCT,
    }


def test_threshold_alias_defaults_fill_the_other_limit():
    thr = CBEThresholds(pass_limit=2.0)
    assert thr.pass_limit == 2.0
    assert thr.warn_limit_pct == CBE_WARN_LIMIT_PCT
    thr = CBEThresholds(warn_limit=6.0)
    assert thr.pass_limit_pct == CBE_PASS_LIMIT_PCT
    assert thr.warn_limit == 6.0


def test_threshold_alias_conflict_is_rejected_not_silently_chosen():
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit_pct=5.0, pass_limit=2.0)
    with pytest.raises(ValueError):
        CBEThresholds(warn_limit_pct=10.0, warn_limit=6.0)
    # 数值相同时允许（迁移期写法）
    assert CBEThresholds(pass_limit_pct=2.0, pass_limit=2.0).pass_limit_pct == 2.0


def test_threshold_alias_validation_is_unchanged():
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit=10.0, warn_limit=5.0)  # pass >= warn
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit=-1.0, warn_limit=5.0)
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit=float("inf"), warn_limit=10.0)
    with pytest.raises(ValueError):
        CBEThresholds(pass_limit="2", warn_limit=6.0)  # 非数值