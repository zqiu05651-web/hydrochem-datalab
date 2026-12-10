"""浓度单位换算：mg/L ⇄ mmol/L ⇄ meq/L。

公式（常数全部来自 :mod:`core.constants`，不得在此硬编码摩尔质量）
------------------------------------------------------------------
    meq/L = mg/L × |z| / M
    meq/L = mmol/L × |z|
    mmol/L = mg/L / M
其中 M 为摩尔质量（g/mol），|z| 为电荷数（Ion.charge）。

三条硬性约定
------------
1. **三种单位严格区分**：质量浓度(mg/L)、摩尔浓度(mmol/L)、当量浓度(meq/L)
   互不相同，任何跨单位换算都必须给出离子（否则不知道 M 与 |z|）。
2. **未知单位一律抛 :class:`UnknownUnitError`**，不做"差不多就行"的猜测；
   只接受本文件 ``_RAW_UNIT_ALIASES`` 列出的写法（大小写、上下标、全角可容忍）。
3. 只做换算：不裁剪、不取整、不修改 NaN（NaN 进 → NaN 出），负值原样通过
   （负值是否算错由 cleaning/qc_rules 判断，本模块不隐身改数）。
"""

from __future__ import annotations

import math
import unicodedata
from types import MappingProxyType
from typing import Dict, Mapping, Tuple

import numpy as np
import pandas as pd

from core.constants import Ion, get_ion, ion_label, try_ion_key

__all__ = [
    "UNIT_MG_L",
    "UNIT_MMOL_L",
    "UNIT_MEQ_L",
    "SUPPORTED_UNITS",
    "KIND_MASS",
    "KIND_AMOUNT",
    "KIND_EQUIVALENT",
    "UNIT_KINDS",
    "UnitError",
    "UnknownUnitError",
    "MissingIonError",
    "NonFiniteValueError",
    "MissingColumnError",
    "normalize_unit",
    "canonical_unit",
    "unit_kind",
    "convert",
    "convert_concentration",
    "convert_dataframe",
    "mg_to_meq",
    "meq_to_mg",
    "mg_to_mmol",
    "mmol_to_mg",
    "mmol_to_meq",
    "meq_to_mmol",
    "equivalent_weight",
]

# =====================================================================
# 1. 单位定义
# =====================================================================
UNIT_MG_L = "mg/L"
UNIT_MMOL_L = "mmol/L"
UNIT_MEQ_L = "meq/L"

KIND_MASS = "mass"          # 质量浓度
KIND_AMOUNT = "amount"      # 摩尔浓度
KIND_EQUIVALENT = "equivalent"  # 当量浓度

UNIT_KINDS: Mapping[str, str] = MappingProxyType(
    {UNIT_MG_L: KIND_MASS, UNIT_MMOL_L: KIND_AMOUNT, UNIT_MEQ_L: KIND_EQUIVALENT}
)
KIND_LABELS: Mapping[str, str] = MappingProxyType(
    {KIND_MASS: "质量浓度", KIND_AMOUNT: "摩尔浓度", KIND_EQUIVALENT: "当量浓度"}
)
SUPPORTED_UNITS: Tuple[str, ...] = (UNIT_MG_L, UNIT_MMOL_L, UNIT_MEQ_L)

#: 可接受的书写变体 → 规范单位（导入时归一化并检查冲突）
_RAW_UNIT_ALIASES: Dict[str, str] = {
    # 质量浓度
    "mg/L": UNIT_MG_L,
    "mg/l": UNIT_MG_L,
    "mg L-1": UNIT_MG_L,
    "mg·L⁻¹": UNIT_MG_L,
    "mg l^-1": UNIT_MG_L,
    "mg/liter": UNIT_MG_L,
    "milligram per liter": UNIT_MG_L,
    "毫克/升": UNIT_MG_L,
    "毫克每升": UNIT_MG_L,
    # 摩尔浓度
    "mmol/L": UNIT_MMOL_L,
    "mmol/l": UNIT_MMOL_L,
    "mmol L-1": UNIT_MMOL_L,
    "mmol·L⁻¹": UNIT_MMOL_L,
    "mmol/liter": UNIT_MMOL_L,
    "millimole per liter": UNIT_MMOL_L,
    "毫摩尔/升": UNIT_MMOL_L,
    # 当量浓度
    "meq/L": UNIT_MEQ_L,
    "mEq/L": UNIT_MEQ_L,
    "meq/l": UNIT_MEQ_L,
    "meq L-1": UNIT_MEQ_L,
    "meq·L⁻¹": UNIT_MEQ_L,
    "meq/liter": UNIT_MEQ_L,
    "milliequivalent per liter": UNIT_MEQ_L,
    "毫当量/升": UNIT_MEQ_L,
}

_UNIT_STRIP = str.maketrans(
    {
        "·": "",
        "•": "",
        "×": "",
        "*": "",
        "^": "",
        " ": "",
        # NFKC 会把上标负号 ⁻(U+207B) 变成减号 −(U+2212)，这里统一成 ASCII 连字符
        "−": "-",
        "–": "-",
        "—": "-",
        "⁻": "-",
        "⁺": "+",
    }
)


class UnitError(ValueError):
    """单位/换算相关的基类异常。"""


class UnknownUnitError(UnitError):
    """单位无法识别（含空值）。"""


class MissingIonError(UnitError):
    """跨单位换算必须指定离子，但没有指定。"""


class NonFiniteValueError(UnitError):
    """浓度值为正/负无穷（或换算溢出），不能当作正常浓度参与计算。"""


class MissingColumnError(UnitError):
    """``units_map`` 指定的离子列在 DataFrame 中不存在。"""


def normalize_unit(unit: object) -> str:
    """把单位写法归一化为查表键：全角→半角、去空格与 ``·``、小写。

    仅用于查表，不是"猜测"；查不到仍然报错。
    """
    if unit is None:
        raise UnknownUnitError("单位为空：无法换算，请显式指定 mg/L、mmol/L 或 meq/L")
    text = unicodedata.normalize("NFKC", str(unit)).strip()
    if not text:
        raise UnknownUnitError("单位为空字符串：无法换算，请显式指定 mg/L、mmol/L 或 meq/L")
    return text.lower().translate(_UNIT_STRIP)


def _build_unit_aliases() -> Mapping[str, str]:
    """归一化别名表；同一个键指向不同规范单位时报错（表写错了要立刻发现）。"""
    table: dict = {}
    for raw, canonical in _RAW_UNIT_ALIASES.items():
        key = normalize_unit(raw)
        if key in table and table[key] != canonical:
            raise RuntimeError(
                f"单位别名归一化后冲突：{key!r} 同时指向 {table[key]} 与 {canonical}"
            )
        table[key] = canonical
    return MappingProxyType(table)


_UNIT_ALIASES: Mapping[str, str] = _build_unit_aliases()


def canonical_unit(unit: object) -> str:
    """返回规范单位名（``"mg/L"``/``"mmol/L"``/``"meq/L"``），未知单位抛异常。"""
    key = normalize_unit(unit)
    try:
        return _UNIT_ALIASES[key]
    except KeyError as exc:
        raise UnknownUnitError(
            f"无法识别的单位：{unit!r}。只支持 {', '.join(SUPPORTED_UNITS)}"
            "（mg/L 与 mmol/L、meq/L 不可混用；µg/L、g/L、mg/kg 等需先自行换算并说明依据）"
        ) from exc


def unit_kind(unit: object) -> str:
    """返回单位类别：``"mass"`` / ``"amount"`` / ``"equivalent"``。"""
    return UNIT_KINDS[canonical_unit(unit)]


def equivalent_weight(ion: object) -> float:
    """当量质量 g/eq = M / |z|（委托 :class:`core.constants.Ion`，不另存数值）。"""
    return get_ion(ion).equivalent_weight


# =====================================================================
# 2. 数值容器处理
# =====================================================================
def _as_float_array(values: object) -> np.ndarray:
    if values is None:
        raise UnitError("数值为空（None）")
    try:
        arr = np.asarray(values, dtype="float64")
    except (TypeError, ValueError) as exc:
        raise UnitError(f"数值无法转换为浮点数：{exc}") from exc
    return arr


def _wrap(result: np.ndarray, like: object):
    """按输入形态返回：标量→float，Series→Series（保留 index/name），其余→ndarray。"""
    if isinstance(like, pd.Series):
        return pd.Series(result, index=like.index, name=like.name)
    if np.isscalar(like) or (isinstance(like, np.ndarray) and like.ndim == 0):
        return float(result)
    return result


def _require_ion(ion: object, from_unit: str, to_unit: str) -> Ion:
    if ion is None:
        raise MissingIonError(
            f"从 {from_unit} 换算到 {to_unit} 必须指定离子："
            "需要摩尔质量 M 与电荷数 |z|（核心常数见 core.constants）"
        )
    return get_ion(ion)


# =====================================================================
# 3. 通用换算
# =====================================================================
def _factor(from_kind: str, to_kind: str, ion: Ion) -> float:
    mass, amount, equiv = KIND_MASS, KIND_AMOUNT, KIND_EQUIVALENT
    z, m = ion.charge, ion.molar_mass
    if from_kind == to_kind:
        return 1.0
    if (from_kind, to_kind) == (mass, amount):
        return 1.0 / m
    if (from_kind, to_kind) == (amount, mass):
        return m
    if (from_kind, to_kind) == (mass, equiv):
        return z / m
    if (from_kind, to_kind) == (equiv, mass):
        return m / z
    if (from_kind, to_kind) == (amount, equiv):
        return float(z)
    if (from_kind, to_kind) == (equiv, amount):
        return 1.0 / z
    raise UnitError(f"不支持的换算方向：{from_kind} → {to_kind}")  # pragma: no cover


def convert(values, from_unit: object, to_unit: object, *, ion: object = None):
    """在三种浓度单位之间换算。

    Parameters
    ----------
    values : float | Sequence[float] | numpy.ndarray | pandas.Series
        待换算数值，NaN 原样传播。
    from_unit, to_unit : str
        单位，必须是 mg/L、mmol/L、meq/L 之一（容忍大小写/上下标写法）。
    ion : str | Ion
        离子键或写法（如 ``"Ca"``、``"Ca2+"``）。跨单位换算时必填。

    Returns
    -------
    与输入同形态：标量→float；Series→Series（index/name 保留）；其余→ndarray。

    Raises
    ------
    UnknownUnitError
        单位无法识别。
    MissingIonError
        跨单位换算未给离子。
    UnitError
        数值不是数字。
    """
    source = canonical_unit(from_unit)
    target = canonical_unit(to_unit)
    arr = _as_float_array(values)
    if source == target:
        return _wrap(arr.astype("float64", copy=True), values)

    ion_obj = _require_ion(ion, source, target)
    factor = _factor(UNIT_KINDS[source], UNIT_KINDS[target], ion_obj)
    return _wrap(arr * factor, values)


# =====================================================================
# 4. 显式命名的六个换算函数（界面/脚本里优先用它们，语义更清楚）
# =====================================================================
def mg_to_meq(values, ion: object):
    """mg/L → meq/L：``c × |z| / M``。"""
    return convert(values, UNIT_MG_L, UNIT_MEQ_L, ion=ion)


def meq_to_mg(values, ion: object):
    """meq/L → mg/L：``c × M / |z|``。"""
    return convert(values, UNIT_MEQ_L, UNIT_MG_L, ion=ion)


def mg_to_mmol(values, ion: object):
    """mg/L → mmol/L：``c / M``。"""
    return convert(values, UNIT_MG_L, UNIT_MMOL_L, ion=ion)


def mmol_to_mg(values, ion: object):
    """mmol/L → mg/L：``c × M``。"""
    return convert(values, UNIT_MMOL_L, UNIT_MG_L, ion=ion)


def mmol_to_meq(values, ion: object):
    """mmol/L → meq/L：``c × |z|``。"""
    return convert(values, UNIT_MMOL_L, UNIT_MEQ_L, ion=ion)


def meq_to_mmol(values, ion: object):
    """meq/L → mmol/L：``c / |z|``。"""
    return convert(values, UNIT_MEQ_L, UNIT_MMOL_L, ion=ion)


# =====================================================================
# 5. 面向单个浓度 / 整张表的严格入口（阶段1 复核后补充）
# =====================================================================
def convert_concentration(value, ion: object, from_unit: object, to_unit: object) -> float:
    """换算**单个**浓度值，严格校验离子、单位与数值有限性。

    与 :func:`convert` 的分工：``convert`` 是纯数学换算（只做乘除，NaN 原样传播）；
    本函数是"浓度"语义入口，额外规定：

    * 只接受数值标量（``int`` / ``float`` / ``numpy`` 标量）；``bool``、字符串、
      Series、数组一律 ``UnitError``；
    * 离子未知 → :class:`core.constants.UnknownIonError`；
    * 单位未知或为空 → :class:`UnknownUnitError`（``UnitError`` 子类）；
    * ``NaN`` → 原样返回 ``NaN``（缺失值不是错误）；
    * ``+inf`` / ``-inf`` → :class:`NonFiniteValueError`（不得当正常浓度）；
    * 换算结果溢出成 inf → :class:`NonFiniteValueError`。

    Parameters
    ----------
    value : float
        待换算数值。
    ion : str | Ion
        离子键或写法（``"Ca"``、``"Ca2+"`` 均可）。
    from_unit, to_unit : str
        ``mg/L`` / ``mmol/L`` / ``meq/L``。

    Returns
    -------
    float
        换算后的浓度；``NaN`` 输入返回 ``NaN``。
    """
    if isinstance(value, bool) or isinstance(value, str) or not np.isscalar(value):
        raise UnitError(
            f"value 必须是数值标量（int/float/numpy 标量），收到 {type(value).__name__}；"
            "整列换算请用 convert_dataframe"
        )
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise UnitError(f"value 无法转换为浮点数：{value!r}") from exc

    ion_obj = get_ion(ion)  # 未知离子 → UnknownIonError
    source = canonical_unit(from_unit)  # 未知单位 → UnknownUnitError
    target = canonical_unit(to_unit)

    if math.isnan(numeric):
        return float("nan")
    if math.isinf(numeric):
        raise NonFiniteValueError(
            f"{ion_label(ion_obj)} 的浓度为 {'+inf' if numeric > 0 else '-inf'}，"
            "不能当作正常浓度参与换算"
        )

    result = float(convert(numeric, source, target, ion=ion_obj))
    if not math.isfinite(result):
        raise NonFiniteValueError(
            f"{ion_label(ion_obj)} 从 {source} 换算到 {target} 溢出为非有限值 {result!r}"
        )
    return result


def _resolve_ion_column(df: pd.DataFrame, key: object, ion: str) -> object:
    """在 DataFrame 中找到 ``units_map`` 的键所指向的列（不猜）。"""
    if isinstance(key, str) and key in df.columns:
        return key
    matches = [column for column in df.columns if try_ion_key(column) == ion]
    if not matches:
        raise MissingColumnError(
            f"units_map 指定的 {ion_label(ion)} 在表中没有对应列；"
            f"现有列：{list(df.columns)}。未映射列不会被猜测或自动换算"
        )
    if len(matches) > 1:
        raise UnitError(
            f"列 {matches} 都被识别为 {ion_label(ion)}，无法确定换算哪一列"
        )
    return matches[0]


def convert_dataframe(
    df: pd.DataFrame, units_map: Mapping[object, object], to_unit: object
) -> pd.DataFrame:
    """按显式给定的列单位换算整张表，返回**独立副本**（入参不被修改）。

    * ``units_map``：``{离子键或列名: 原始单位}``，只换算这里点名的离子列；
      未映射的列原样保留（含 dtype），不猜单位。
    * 映射里的离子/列在表中不存在 → :class:`MissingColumnError`（不静默跳过）。
    * 未知离子 → ``UnknownIonError``；未知单位 → ``UnknownUnitError``。
    * 列内含 ``NaN`` → 保留 ``NaN``；含 ``±inf`` → :class:`NonFiniteValueError`
      （不会替换成 0）。
    * 不改变索引与列名；被换算的列变为 ``float64``。

    Parameters
    ----------
    df : pandas.DataFrame
    units_map : Mapping[str | object, str]
    to_unit : str
        ``mg/L`` / ``mmol/L`` / ``meq/L``。

    Returns
    -------
    pandas.DataFrame
        新对象；``df`` 本身不变。
    """
    if not isinstance(df, pd.DataFrame):
        raise UnitError(f"df 必须是 pandas.DataFrame，收到 {type(df).__name__}")
    if not isinstance(units_map, Mapping):
        raise UnitError(f"units_map 必须是 Mapping，收到 {type(units_map).__name__}")
    target = canonical_unit(to_unit)

    out = df.copy(deep=True)
    if not units_map:
        return out

    assigned: dict = {}
    for key, unit in units_map.items():
        ion_obj = get_ion(key)  # 未知离子 → UnknownIonError
        source = canonical_unit(unit)  # 未知单位 → UnknownUnitError
        column = _resolve_ion_column(df, key, ion_obj.key)
        if column in assigned:
            raise UnitError(
                f"列 {column!r} 被 units_map 重复指定（{assigned[column]} 与 {ion_obj.key}）"
            )

        series = df[column]
        if not pd.api.types.is_numeric_dtype(series.dtype):
            try:
                series = pd.to_numeric(series, errors="raise")
            except (TypeError, ValueError) as exc:
                raise UnitError(
                    f"列 {column!r}（{ion_label(ion_obj)}）不是数值列，拒绝换算"
                ) from exc
        array = series.to_numpy(dtype="float64")
        if np.isinf(array).any():
            raise NonFiniteValueError(
                f"列 {column!r}（{ion_label(ion_obj)}）含正/负无穷，"
                "不能当作正常浓度换算（不替换为 0 或其它值）"
            )

        converted = convert(series.astype("float64"), source, target, ion=ion_obj)
        out[column] = converted.to_numpy(dtype="float64")
        assigned[column] = ion_obj.key

    return out