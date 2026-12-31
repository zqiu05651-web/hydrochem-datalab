"""CBE（电荷平衡误差 / Charge Balance Error）计算与逐项解释。

公式（常数与阈值全部来自 :mod:`core.constants`）
------------------------------------------------
    ΣC   = Σ(阳离子 meq/L)
    ΣA   = Σ(阴离子 meq/L)
    CBE% = (ΣC − ΣA) / (ΣC + ΣA) × 100
判定：|CBE| ≤ 5 合格；5 < |CBE| ≤ 10 警告；> 10 不合格（阈值可配置）。

硬性约束
--------
* 不修改任何离子的当量浓度、不删行、不填值；结果写进**新** DataFrame，
  输入对象保持原样（上游 raw 才能真正常量）。
* 必需离子（Na、Ca、Mg、HCO3、Cl、SO4）**缺列**或**该行有缺失值**时，
  对应结果一律置 NaN 并给"不可计算"及原因；**绝不把 NaN 当 0**。
* ΣC+ΣA = 0 时 CBE 返回 NaN（不抛 ZeroDivisionError，也不假装合格）。
* ±inf 不是浓度：参与求和的离子出现 ±inf 时该行"不可计算"，
  不得替换成 0 或其它数值，也不得继续参与求和。

设计决定（2026-11-23 与用户确认；后续阶段不得擅自更改）
------------------------------------------------------
1. 默认纳入 CBE 的离子：阳离子 Na⁺、K⁺、Ca²⁺、Mg²⁺；阴离子
   HCO₃⁻、CO₃²⁻、Cl⁻、SO₄²⁻、NO₃⁻、F⁻。NH₄⁺、NO₂⁻ 默认不纳入
   （需要时显式传入 ``cations`` / ``anions``）。
2. **缺列 ≠ 缺值**，两者分开提示：
   - 离子列整列不存在 → 写入 ``DataFrame.attrs["cbe_notes"]``（整表提示）；
     若该离子在 ``required`` 里，则整表"不可计算"。
   - 列存在、但某个样品该值为空 → 该样品"不可计算"（不以 0 代替），
     行级原因写 ``status_detail``，并在 ``missing_ions`` / ``missing_type`` 标注。
3. CO₃²⁻ 缺列只做**整表提示**，不逐样品重复；本模块不做 pH / 碳酸形态判断
   （那是阶段3 diagnosis 的事，不得混入计算内核）。
4. 阈值：|CBE| ≤ 5 合格；5 < |CBE| ≤ 10 警告；> 10 不合格。
   恰好 5.000 记"合格"，恰好 10.000 记"警告"。

本阶段补充（2026-11-23 复核后，均为增量）
----------------------------------------
* ``ions_used`` / ``ions_excluded``：逐样品记录实际参与求和的离子与未参与原因
  （``COLUMN_ABSENT`` / ``VALUE_MISSING`` / ``NON_FINITE`` /
  ``OPTIONAL_DEFAULT_EXCLUDED`` / ``EXCLUDED_BY_CONFIG``）。
* ``cbe_trace``：逐样品保存的明细字典（每个参与离子的 meq、原始浓度、原始单位、
  换算系数、类别 + 阈值 + 常数版本），供 :func:`explain_cbe` **只读**使用。
  它不参与 CBE 计算，也不回写任何浓度。
* ``compute_cbe`` 新增可选参数 ``source`` / ``source_units``：把**原始浓度表**
  与列单位一并传入，trace 才有"原始值 + 原始单位"；不传则 explain 明确报缺失，
  绝不按 meq 反推原始值。
* 阈值参数名新增 ``pass_limit`` / ``warn_limit``（旧名继续有效，冲突则报错）。

已知限制 / 留待后续阶段（不得遗忘）
--------------------------------
* **TODO(阶段2 必做)**：``source``（原始浓度）换算结果与 ``df_meq`` 是否一致尚未校验。
  当前只如实记录原始值与单位，不反推、不回写；阶段2 接入原始 Excel 后必须补上该校验。
* ``cbe_trace`` 是 object 列，**保留在结果表中**作为逐样品解释来源；
  阶段5 导出时再展平为独立追溯工作表，不得提前丢弃。
* ``ions_excluded`` 保持 ``"ion:CODE;..."`` 字符串展示形式；**结构化记录**在
  ``cbe_trace["excluded"]``（``{ion: {"code","text"}}``），阶段3 筛选/统计用它，
  不得改成只保留字符串。
"""

from __future__ import annotations

from typing import Iterable, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.constants import (
    CBE_ATTR_NOTES,
    CBE_ATTR_THRESHOLDS,
    CBE_COL_CBE_PCT,
    CBE_COL_IONS_EXCLUDED,
    CBE_COL_IONS_USED,
    CBE_COL_MISSING_IONS,
    CBE_COL_MISSING_TYPE,
    CBE_COL_STATUS,
    CBE_COL_STATUS_DETAIL,
    CBE_COL_SUM_ANION,
    CBE_COL_SUM_CATION,
    CBE_COL_TRACE,
    CBE_OUTPUT_COLUMNS,
    CONSTANTS_VERSION,
    DEFAULT_ANIONS,
    DEFAULT_CATIONS,
    EXCLUSION_BY_CONFIG,
    EXCLUSION_COLUMN_ABSENT,
    EXCLUSION_NON_FINITE,
    EXCLUSION_OPTIONAL_DEFAULT,
    EXCLUSION_REASON_TEXT,
    EXCLUSION_VALUE_MISSING,
    OPTIONAL_IONS,
    REQUIRED_IONS,
    STATUS_FAIL,
    STATUS_NOT_COMPUTABLE,
    STATUS_PASS,
    STATUS_WARNING,
    CBE_BOUNDARY_TOL_PCT,
    CBE_NEAR_THRESHOLD_PP,
    CBEThresholds,
    get_ion,
    ion_label,
    try_ion_key,
)
from core.units import UNIT_MEQ_L, canonical_unit, convert

__all__ = [
    "CBE_COL_SUM_CATION",
    "CBE_COL_SUM_ANION",
    "CBE_COL_CBE_PCT",
    "CBE_COL_STATUS",
    "CBE_COL_STATUS_DETAIL",
    "CBE_COL_MISSING_IONS",
    "CBE_COL_MISSING_TYPE",
    "CBE_COL_IONS_USED",
    "CBE_COL_IONS_EXCLUDED",
    "CBE_COL_TRACE",
    "CBE_OUTPUT_COLUMNS",
    "CBE_ATTR_NOTES",
    "CBE_ATTR_THRESHOLDS",
    "CBEInputError",
    "classify_cbe",
    "near_threshold_info",
    "compute_cbe",
    "explain_cbe",
    "cbe_notes",
    "cbe_thresholds",
]


class CBEInputError(ValueError):
    """输入表不符合 CBE 计算前提（列重复、非数值、输出列冲突、参数冲突等）。"""


# =====================================================================
# 1. 阈值与判定（新旧参数名并存）
# =====================================================================
_THRESHOLD_KEYS = ("pass_limit_pct", "warn_limit_pct", "pass_limit", "warn_limit")


def _coerce_thresholds(thresholds) -> CBEThresholds:
    if thresholds is None:
        return CBEThresholds()
    if isinstance(thresholds, CBEThresholds):
        return thresholds
    if isinstance(thresholds, Mapping):
        unknown = [key for key in thresholds if key not in _THRESHOLD_KEYS]
        if unknown:
            raise CBEInputError(
                f"阈值字典包含未知键：{unknown}；可用：{list(_THRESHOLD_KEYS)}"
            )
        has_pass = "pass_limit_pct" in thresholds or "pass_limit" in thresholds
        has_warn = "warn_limit_pct" in thresholds or "warn_limit" in thresholds
        if not (has_pass and has_warn):
            raise CBEInputError(
                "阈值字典必须同时给出合格上限与警告上限"
                "（pass_limit_pct/pass_limit 与 warn_limit_pct/warn_limit），"
                f"收到键：{sorted(map(str, thresholds))}"
            )
        try:
            return CBEThresholds(**thresholds)
        except ValueError as exc:  # 含新旧参数名冲突
            raise CBEInputError(str(exc)) from exc
    raise CBEInputError(f"无法识别的阈值类型：{type(thresholds).__name__}")


def _resolve_thresholds(thresholds, pass_limit, warn_limit) -> CBEThresholds:
    """合并 ``thresholds`` 对象与 ``pass_limit`` / ``warn_limit`` 关键字。"""
    base = _coerce_thresholds(thresholds)
    if pass_limit is None and warn_limit is None:
        return base
    if thresholds is None:
        try:
            return CBEThresholds(pass_limit=pass_limit, warn_limit=warn_limit)
        except ValueError as exc:
            raise CBEInputError(str(exc)) from exc
    conflicts = []
    if pass_limit is not None and float(pass_limit) != base.pass_limit_pct:
        conflicts.append(
            f"pass_limit={pass_limit!r} 与 thresholds.pass_limit_pct={base.pass_limit_pct!r}"
        )
    if warn_limit is not None and float(warn_limit) != base.warn_limit_pct:
        conflicts.append(
            f"warn_limit={warn_limit!r} 与 thresholds.warn_limit_pct={base.warn_limit_pct!r}"
        )
    if conflicts:
        raise CBEInputError("阈值参数冲突（不静默取其中一个）：" + "；".join(conflicts))
    return base


def classify_cbe(cbe_pct, thresholds=None, *, pass_limit=None, warn_limit=None):
    """按阈值给 CBE 打状态。

    Parameters
    ----------
    cbe_pct : float | Sequence[float] | numpy.ndarray | pandas.Series
        CBE 百分数；NaN/±inf → ``"不可计算"``。
    thresholds : CBEThresholds | Mapping | None
        默认 5% / 10%。
    pass_limit, warn_limit : float | None
        阈值新参数名；与 ``thresholds`` 冲突时报 ``CBEInputError``。

    Returns
    -------
    str | numpy.ndarray
        标量入参返回单个字符串；数组/Series 入参返回 object 数组。
    """
    thr = _resolve_thresholds(thresholds, pass_limit, warn_limit)
    arr = np.asarray(cbe_pct, dtype="float64")
    out = np.full(arr.shape, STATUS_NOT_COMPUTABLE, dtype=object)
    finite = np.isfinite(arr)
    if finite.any():
        magnitude = np.abs(arr[finite])
        out[finite] = np.where(
            magnitude <= thr.pass_limit_pct + CBE_BOUNDARY_TOL_PCT,
            STATUS_PASS,
            np.where(
                magnitude <= thr.warn_limit_pct + CBE_BOUNDARY_TOL_PCT,
                STATUS_WARNING,
                STATUS_FAIL,
            ),
        )
    if arr.ndim == 0:
        return str(out.item())
    return out


def near_threshold_info(cbe_pct, thresholds=None, *, pass_limit=None,
                        warn_limit=None) -> dict:
    """近阈值临界标记（修复批 05）：|CBE| 距任一阈值 ≤0.01pp 时标记。

    只呈现、不改变判级：返回 {near_threshold, band_pp,
    nearest_limit_pct, distance_pp}；不可计算（NaN/inf）不标记。
    目的是让常数约定差（如 N 14.0067/14.007 的 21ppm）对临界样
    判级的影响可见，配合未舍入 CBE 与 constants_version 解释。
    """
    thr = _resolve_thresholds(thresholds, pass_limit, warn_limit)
    try:
        value = float(cbe_pct)
    except (TypeError, ValueError):
        value = float("nan")
    if not np.isfinite(value):
        return {"near_threshold": False, "band_pp": CBE_NEAR_THRESHOLD_PP,
                "nearest_limit_pct": None, "distance_pp": None}
    magnitude = abs(value)
    nearest = min((thr.pass_limit_pct, thr.warn_limit_pct),
                  key=lambda limit: abs(magnitude - limit))
    distance = abs(magnitude - nearest)
    return {"near_threshold": bool(distance <= CBE_NEAR_THRESHOLD_PP),
            "band_pp": CBE_NEAR_THRESHOLD_PP,
            "nearest_limit_pct": float(nearest),
            "distance_pp": float(distance)}


# =====================================================================
# 2. 列识别与取值
# =====================================================================
def _map_ion_columns(df: pd.DataFrame) -> dict:
    """列名 → 离子键。只认"纯离子名/符号"，带单位的列名留给阶段2映射。"""
    mapping: dict = {}
    for column in df.columns:
        key = try_ion_key(column)
        if key is None:
            continue
        if key in mapping:
            raise CBEInputError(
                f"列 {mapping[key]!r} 与 {column!r} 都被识别为 {ion_label(key)}，"
                "无法确定应使用哪一列；请先重命名或删除其一"
            )
        mapping[key] = column
    return mapping


def _numeric_series(df: pd.DataFrame, ion: str, column) -> pd.Series:
    series = df[column]
    if not pd.api.types.is_numeric_dtype(series.dtype):
        try:
            series = pd.to_numeric(series, errors="raise")
        except (TypeError, ValueError) as exc:
            raise CBEInputError(
                f"列 {column!r}（识别为 {ion_label(ion)}）不是数值列，拒绝计算 CBE；"
                "请先在清洗步骤处理非数值单元格"
            ) from exc
    return series.astype("float64")


def _validate_ion_group(name: str, ions: Iterable[str]) -> Tuple[str, ...]:
    result: list = []
    for ion in ions:
        result.append(get_ion(ion).key)  # 未知离子 → UnknownIonError
    if len(set(result)) != len(result):
        raise CBEInputError(f"{name} 中存在重复离子：{result}")
    return tuple(result)


def _as_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _split_ions(text) -> list:
    if not isinstance(text, str) or not text.strip():
        return []
    return [part.strip() for part in text.split(",") if part.strip()]


def _parse_excluded(text) -> dict:
    """把 ``"Ca:VALUE_MISSING;CO3:COLUMN_ABSENT"`` 还原成 {ion: {code, text}}。"""
    result: dict = {}
    if not isinstance(text, str):
        return result
    for chunk in text.split(";"):
        if ":" not in chunk:
            continue
        ion, code = chunk.split(":", 1)
        ion, code = ion.strip(), code.strip()
        if ion:
            result[ion] = {"code": code, "text": EXCLUSION_REASON_TEXT.get(code, "")}
    return result


# =====================================================================
# 3. 主函数
# =====================================================================
def compute_cbe(
    df_meq: pd.DataFrame,
    thresholds=None,
    *,
    cations: Optional[Sequence[str]] = None,
    anions: Optional[Sequence[str]] = None,
    required: Optional[Sequence[str]] = None,
    pass_limit: Optional[float] = None,
    warn_limit: Optional[float] = None,
    source: Optional[pd.DataFrame] = None,
    source_units: Optional[Mapping[object, object]] = None,
) -> pd.DataFrame:
    """计算电荷平衡误差，返回**新** DataFrame（原表不动）。

    Parameters
    ----------
    df_meq : pandas.DataFrame
        各离子**当量浓度**（meq/L）表；列名为离子键或离子符号
        （如 ``"Na"``、``"Na+"``、``"SO4 2-"``，大小写与上下标容忍）。
        带单位的列名（如 ``"Ca (mg/L)"``）不会被识别——单位换算应在进入本函数前完成。
    thresholds : CBEThresholds | Mapping | None
        判定阈值，默认 5% / 10%。
    cations, anions : Sequence[str] | None
        计入 ΣC / ΣA 的离子集合，默认 :data:`core.constants.DEFAULT_CATIONS`
        / :data:`core.constants.DEFAULT_ANIONS`（NH4+/NO2- 默认不计入）。
    required : Sequence[str] | None
        必需离子集合，默认 :data:`core.constants.REQUIRED_IONS`。
    pass_limit, warn_limit : float | None
        阈值的新参数名，等价于 ``thresholds.pass_limit`` / ``warn_limit``；
        与 ``thresholds`` 同时给出且数值不同 → :class:`CBEInputError`。
    source : pandas.DataFrame | None
        **原始浓度表**（mg/L 或 mmol/L），用于给 :func:`explain_cbe` 提供
        "原始值 + 原始单位"，索引必须与 ``df_meq`` 一致。**不参与 CBE 计算**，
        不做任何换算或回写。
    source_units : Mapping[str, str] | None
        ``source`` 各离子列的原始单位，如 ``{"Na": "mg/L"}``。
        缺某个离子时该离子的原始单位记为 None（explain 会明确报缺失，不猜）。

    Returns
    -------
    pandas.DataFrame
        原列 + 以下新增列：

        =============== =====================================================
        sum_cation      ΣC（meq/L）；不可计算时为 NaN
        sum_anion       ΣA（meq/L）；不可计算时为 NaN
        cbe_pct         CBE（%）；不可计算时为 NaN
        status          "合格" / "警告" / "不合格" / "不可计算"
        status_detail   行级原因（缺值 / 缺列 / 非有限值 / ΣC+ΣA=0）
        missing_ions    该行缺失或非有限的离子键，逗号分隔
        missing_type    "缺列" / "缺值" / "非有限值" 的组合，空串=无问题
        ions_used       实际参与求和的离子键，逗号分隔（不可计算行=可用离子）
        ions_excluded   未参与离子及原因，格式 ``"Ca:VALUE_MISSING;CO3:COLUMN_ABSENT"``
        cbe_trace       逐样品明细字典，供 :func:`explain_cbe` 只读
        =============== =====================================================

        整表提示不占列，放在 ``result.attrs["cbe_notes"]``（元组），
        本次阈值快照放在 ``result.attrs["cbe_thresholds"]``；
        可用 :func:`cbe_notes` / :func:`cbe_thresholds` 读取。
        注意：pandas 的 ``attrs`` 在多数操作后会保留，但 ``concat`` 等合并操作
        可能丢弃，跨表汇总时请显式收集。

    Raises
    ------
    CBEInputError
        输入不是 DataFrame、输出列已存在、同离子多列、非数值列、阈值冲突、
        ``source`` 与 ``df_meq`` 行不对应等。
    core.constants.UnknownIonError
        显式传入的离子键无法识别。
    core.units.UnknownUnitError
        ``source_units`` 中的单位无法识别。
    """
    if not isinstance(df_meq, pd.DataFrame):
        raise CBEInputError(f"df_meq 必须是 pandas.DataFrame，收到 {type(df_meq).__name__}")

    thr = _resolve_thresholds(thresholds, pass_limit, warn_limit)
    cations_t = DEFAULT_CATIONS if cations is None else _validate_ion_group("cations", cations)
    anions_t = DEFAULT_ANIONS if anions is None else _validate_ion_group("anions", anions)
    required_t = REQUIRED_IONS if required is None else _validate_ion_group("required", required)

    overlap = set(cations_t) & set(anions_t)
    if overlap:
        raise CBEInputError(f"离子同时出现在阳/阴离子侧：{sorted(overlap)}")
    for ion in cations_t:
        if get_ion(ion).category != "cation":
            raise CBEInputError(f"{ion_label(ion)} 是阴离子，不能放进 cations 集合")
    for ion in anions_t:
        if get_ion(ion).category != "anion":
            raise CBEInputError(f"{ion_label(ion)} 是阳离子，不能放进 anions 集合")
    for ion in required_t:
        side = cations_t if get_ion(ion).category == "cation" else anions_t
        if ion not in side:
            raise CBEInputError(
                f"必需离子 {ion_label(ion)} 不在其所属离子侧集合中，"
                "会被静默漏算；请修正 cations/anions 参数"
            )

    index = df_meq.index
    duplicated = [c for c in CBE_OUTPUT_COLUMNS if c in df_meq.columns]
    if duplicated:
        raise CBEInputError(
            f"输入表已存在输出列 {duplicated}，拒绝覆盖（如需重算请先丢弃这些列）"
        )

    colmap = _map_ion_columns(df_meq)
    data = {ion: _numeric_series(df_meq, ion, column) for ion, column in colmap.items()}

    # ---- 可选：原始浓度元数据（只读入、只记录，不参与 CBE 计算） ----
    source_arrays: dict = {}
    unit_map: dict = {}
    if source is not None:
        if not isinstance(source, pd.DataFrame):
            raise CBEInputError(
                f"source 必须是 pandas.DataFrame，收到 {type(source).__name__}"
            )
        if len(source) != len(df_meq) or not source.index.equals(df_meq.index):
            raise CBEInputError(
                "source 的行必须与 df_meq 一一对应（索引与长度一致），"
                "不得按位置错位匹配"
            )
        source_colmap = _map_ion_columns(source)
        source_arrays = {
            ion: _numeric_series(source, ion, column).to_numpy(dtype="float64")
            for ion, column in source_colmap.items()
        }
        # TODO(阶段2 必做)：接入原始 Excel 后，校验 source 换算结果是否与 df_meq 一致
        # （例如原始值写错单位）。当前只如实记录原始值与原单位，不反推、不回写；
        # 阶段2 读入后必须补上该校验，阶段3 再落进审计日志。不得遗漏。
        if source_units is not None:
            for key, unit in source_units.items():
                ion_obj = get_ion(key)  # 未知离子 → UnknownIonError
                unit_map[ion_obj.key] = canonical_unit(unit)  # 未知单位 → UnknownUnitError

    used_cations = tuple(i for i in cations_t if i in colmap)
    used_anions = tuple(i for i in anions_t if i in colmap)
    used = used_cations + used_anions
    missing_required = [i for i in required_t if i not in colmap]
    scope = tuple(cations_t) + tuple(anions_t)
    scope_set = set(scope)

    # ---- 整表提示：只在这里汇总一次，不写进样品行，避免每个样品重复同一条 ----
    notes: list = []
    absent_in_scope = [
        ion for ion in (cations_t + anions_t) if ion not in colmap and ion not in required_t
    ]
    if "K" in absent_in_scope:
        notes.append(
            "K⁺ 列不存在（整表缺列）：ΣC 未含 K；规则允许计算，但需人工确认 K 是否确实未测"
        )
        absent_in_scope = [ion for ion in absent_in_scope if ion != "K"]
    if absent_in_scope:
        notes.append(
            "以下离子列不存在（整表缺列，不是单样品缺值），Σ 未含它们："
            + "、".join(ion_label(i) for i in absent_in_scope)
        )
    for ion in OPTIONAL_IONS:
        if ion in colmap and ion not in used:
            notes.append(
                f"{ion_label(ion)} 列存在但默认不参与 CBE（如需纳入，请显式传入 cations/anions）"
            )
    orphan_units = [ion for ion in unit_map if ion not in source_arrays]
    if orphan_units:
        notes.append(
            "source_units 中以下离子在 source 里没有对应列，未记录其原始单位："
            + "、".join(ion_label(i) for i in orphan_units)
        )
    negative_ions = [ion for ion in used if bool((data[ion] < 0).any())]
    if negative_ions:
        notes.append(
            "存在负当量值：" + "、".join(ion_label(i) for i in negative_ions)
            + "（未作任何修改，仅提示核对原始记录）"
        )

    arrays = {ion: data[ion].to_numpy(dtype="float64") for ion in used}
    n = len(df_meq)
    sum_cation_np = np.full(n, np.nan, dtype="float64")
    sum_anion_np = np.full(n, np.nan, dtype="float64")
    cbe_np = np.full(n, np.nan, dtype="float64")
    status_list: list = []
    detail_list: list = []
    missing_list: list = []
    missing_type_list: list = []
    used_list: list = []
    excluded_list: list = []
    trace_list: list = []

    required_label = "、".join(ion_label(i) for i in missing_required)

    for pos in range(n):
        usable: list = []
        excluded_pairs: list = []
        nan_ions: list = []
        inf_ions: list = []
        values: dict = {}

        for ion in scope:
            if ion not in colmap:
                excluded_pairs.append((ion, EXCLUSION_COLUMN_ABSENT))
                continue
            value = float(arrays[ion][pos])
            if np.isnan(value):
                excluded_pairs.append((ion, EXCLUSION_VALUE_MISSING))
                nan_ions.append(ion)
                continue
            if np.isinf(value):
                excluded_pairs.append((ion, EXCLUSION_NON_FINITE))
                inf_ions.append(ion)
                continue
            usable.append(ion)
            values[ion] = value

        for ion in colmap:
            if ion in scope_set:
                continue
            code = EXCLUSION_OPTIONAL_DEFAULT if ion in OPTIONAL_IONS else EXCLUSION_BY_CONFIG
            excluded_pairs.append((ion, code))

        cation_values = [float(arrays[i][pos]) for i in used_cations]
        anion_values = [float(arrays[i][pos]) for i in used_anions]
        sum_c = float(np.sum(cation_values)) if cation_values else float("nan")
        sum_a = float(np.sum(anion_values)) if anion_values else float("nan")

        bad = bool(nan_ions or inf_ions)
        if bad or missing_required:
            # 含 NaN/±inf 的求和没有意义；缺必需离子列时整表拒绝计算。
            # 两种情况都置 NaN，绝不把缺失项当成 0。
            sum_c = float("nan")
            sum_a = float("nan")
        total = sum_c + sum_a
        computable = (
            not bad
            and not np.isnan(total)
            and not np.isinf(total)
            and total != 0.0
        )
        cbe_value = (sum_c - sum_a) / total * 100.0 if computable else float("nan")

        parts: list = []
        if missing_required:
            parts.append(
                f"缺少必需离子列：{required_label}"
                "（整表缺列；缺列≠缺值，不以 0 代替，拒绝计算 CBE）"
            )
        if inf_ions:
            described = "、".join(
                f"{ion_label(i)}={'+inf' if arrays[i][pos] > 0 else '-inf'}" for i in inf_ions
            )
            parts.append(
                f"该行存在非有限值：{described}"
                "（不允许把正/负无穷当浓度；该行不可计算）"
            )
        if nan_ions:
            parts.append(
                "该行存在缺值："
                + "、".join(ion_label(i) for i in nan_ions)
                + "（列存在、该样品无值；不以 0 代替，该行不可计算）"
            )
        if not parts and computable is False and total == 0.0 and not np.isnan(total):
            parts.append("ΣC+ΣA=0：电荷总量为 0，CBE 返回 NaN（不做除零）")

        missing_keys = list(missing_required) + [
            ion for ion in (nan_ions + inf_ions) if ion not in missing_required
        ]
        types: list = []
        if missing_required:
            types.append("缺列")
        if inf_ions:
            types.append("非有限值")
        if nan_ions:
            types.append("缺值")

        near = near_threshold_info(cbe_value, thr)
        if near["near_threshold"]:
            parts.append(
                f"临界：未舍入 CBE={cbe_value:.6f}% 距阈值 "
                f"{near['nearest_limit_pct']:g}% 仅 {near['distance_pp']:.6f}pp"
                f"（≤{CBE_NEAR_THRESHOLD_PP:g}pp 临界带，常数版本 "
                f"{CONSTANTS_VERSION}）；判级规则不变，约定差可影响临界判级")
        trace = {
            "near_threshold": near["near_threshold"],
            "near_threshold_detail": near,
            "used": list(usable),
            "excluded": {
                ion: {"code": code, "text": EXCLUSION_REASON_TEXT.get(code, code)}
                for ion, code in excluded_pairs
            },
            "ions": {},
            "thresholds": thr.as_dict(),
            "constants_version": CONSTANTS_VERSION,
            "notes": list(notes),
            "source_metadata": source is not None,
        }
        for ion in usable:
            ion_obj = get_ion(ion)
            raw_value = None
            raw_unit = None
            factor_to_meq = None
            if source is not None and ion in source_arrays:
                raw_value = float(source_arrays[ion][pos])
                raw_unit = unit_map.get(ion)
                if raw_unit is not None:
                    factor_to_meq = float(convert(1.0, raw_unit, UNIT_MEQ_L, ion=ion_obj))
            trace["ions"][ion] = {
                "meq_per_l": values[ion],
                "raw_value": raw_value,
                "raw_unit": raw_unit,
                "factor_z_over_m": ion_obj.charge / ion_obj.molar_mass,
                "factor_to_meq": factor_to_meq,
                "category": ion_obj.category,
            }

        sum_cation_np[pos] = sum_c
        sum_anion_np[pos] = sum_a
        cbe_np[pos] = cbe_value
        status_list.append(classify_cbe(cbe_value, thr))
        detail_list.append("；".join(parts))
        missing_list.append(",".join(missing_keys))
        missing_type_list.append("、".join(types))
        used_list.append(",".join(usable))
        excluded_list.append(";".join(f"{ion}:{code}" for ion, code in excluded_pairs))
        trace_list.append(trace)

    out = df_meq.copy(deep=True)
    out[CBE_COL_SUM_CATION] = sum_cation_np
    out[CBE_COL_SUM_ANION] = sum_anion_np
    out[CBE_COL_CBE_PCT] = cbe_np
    out[CBE_COL_STATUS] = np.asarray(status_list, dtype=object)
    out[CBE_COL_STATUS_DETAIL] = np.asarray(detail_list, dtype=object)
    out[CBE_COL_MISSING_IONS] = np.asarray(missing_list, dtype=object)
    out[CBE_COL_MISSING_TYPE] = np.asarray(missing_type_list, dtype=object)
    out[CBE_COL_IONS_USED] = np.asarray(used_list, dtype=object)
    out[CBE_COL_IONS_EXCLUDED] = np.asarray(excluded_list, dtype=object)
    out[CBE_COL_TRACE] = np.asarray(trace_list, dtype=object)
    # 整表提示与阈值放 attrs：不占样品列、不随行重复，页面/导出可直接取用
    out.attrs[CBE_ATTR_NOTES] = tuple(notes)
    out.attrs[CBE_ATTR_THRESHOLDS] = thr.as_dict()
    return out


# =====================================================================
# 4. 逐项解释
# =====================================================================
def explain_cbe(result_row: pd.Series) -> dict:
    """把一行的 CBE 计算结果展开成可逐项核对的字典。

    只读取 ``compute_cbe`` 真实保存的记录（``cbe_trace`` 列与结果列），
    **不反推、不猜测原始浓度或原始单位**。

    Parameters
    ----------
    result_row : pandas.Series
        ``compute_cbe`` 返回表的某一行（``df.loc[i]`` / ``df.iloc[i]``）。

    Returns
    -------
    dict
        键：``sample``、``constants_version``、``status``、``sum_cation``、
        ``sum_anion``、``cbe_pct``、``thresholds``、``ions``、``excluded``、
        ``formula``、``notes``、``missing_metadata``、``trace_available``。

        * ``ions``：每个实际参与求和的离子一项，含 ``ion``、``symbol``、
          ``category``、``raw_value``、``raw_unit``、``factor_z_over_m``、
          ``factor_to_meq``、``meq_per_l``、``meq_known``。
        * ``excluded``：``[{"ion","symbol","reason","reason_text"}]``。
        * ``formula``：``{"cation","anion","cbe"}`` 三段带实际数值的文本。
        * ``missing_metadata``：原始浓度/单位缺失、无法如实展示的离子键列表。

    Raises
    ------
    TypeError
        传入的不是 pandas Series。
    """
    if not isinstance(result_row, pd.Series):
        raise TypeError(
            "explain_cbe 需要一行 pandas.Series（compute_cbe 结果的某行），"
            f"收到 {type(result_row).__name__}"
        )

    trace_value = result_row.get(CBE_COL_TRACE) if CBE_COL_TRACE in result_row.index else None
    trace = trace_value if isinstance(trace_value, dict) else None

    used = list(trace["used"]) if trace else _split_ions(result_row.get(CBE_COL_IONS_USED))
    excluded = (
        dict(trace["excluded"])
        if trace
        else _parse_excluded(result_row.get(CBE_COL_IONS_EXCLUDED))
    )
    thresholds = dict(trace["thresholds"]) if trace and "thresholds" in trace else None
    notes = list(trace.get("notes", [])) if trace else []
    constants_version = (
        trace.get("constants_version", CONSTANTS_VERSION) if trace else CONSTANTS_VERSION
    )

    ions: list = []
    missing_metadata: list = []
    for ion in used:
        ion_obj = get_ion(ion)
        info = (trace or {}).get("ions", {}).get(ion, {})
        meq_value = info.get("meq_per_l")
        raw_value = info.get("raw_value")
        raw_unit = info.get("raw_unit")
        factor_to_meq = info.get("factor_to_meq")
        if meq_value is None or raw_value is None or raw_unit is None:
            missing_metadata.append(ion)
        ions.append(
            {
                "ion": ion,
                "symbol": ion_obj.symbol,
                "name_zh": ion_obj.name_zh,
                "category": ion_obj.category,
                "raw_value": raw_value,
                "raw_unit": raw_unit,
                "factor_z_over_m": info.get(
                    "factor_z_over_m", ion_obj.charge / ion_obj.molar_mass
                ),
                "factor_to_meq": factor_to_meq,
                "meq_per_l": meq_value,
                "meq_known": meq_value is not None,
            }
        )

    sum_c = _as_float(result_row.get(CBE_COL_SUM_CATION))
    sum_a = _as_float(result_row.get(CBE_COL_SUM_ANION))
    cbe_value = _as_float(result_row.get(CBE_COL_CBE_PCT))
    status = str(result_row.get(CBE_COL_STATUS, STATUS_NOT_COMPUTABLE))
    detail = str(result_row.get(CBE_COL_STATUS_DETAIL, ""))
    cations_used = [item["ion"] for item in ions if item["category"] == "cation"]
    anions_used = [item["ion"] for item in ions if item["category"] == "anion"]

    numbers_known = (
        all(item["meq_known"] for item in ions)
        and np.isfinite(sum_c)
        and np.isfinite(sum_a)
        and np.isfinite(cbe_value)
    )
    if numbers_known:
        cation_expr = " + ".join(f"c({ion})" for ion in cations_used) or "0"
        cation_values = " + ".join(
            f"{item['meq_per_l']:.6f}" for item in ions if item["category"] == "cation"
        ) or "0"
        anion_expr = " + ".join(f"c({ion})" for ion in anions_used) or "0"
        anion_values = " + ".join(
            f"{item['meq_per_l']:.6f}" for item in ions if item["category"] == "anion"
        ) or "0"
        formula = {
            "cation": f"ΣC = {cation_expr} = {cation_values} = {sum_c:.6f} meq/L",
            "anion": f"ΣA = {anion_expr} = {anion_values} = {sum_a:.6f} meq/L",
            "cbe": (
                "CBE(%) = (ΣC − ΣA) / (ΣC + ΣA) × 100 = "
                f"({sum_c:.6f} − {sum_a:.6f}) / ({sum_c:.6f} + {sum_a:.6f}) × 100 "
                f"= {cbe_value:.4f}"
            ),
        }
    else:
        reason = detail or "缺少数值明细（未保存 cbe_trace 或存在缺失/非有限值）"
        formula = {
            "cation": f"ΣC 不可计算：{reason}",
            "anion": f"ΣA 不可计算：{reason}",
            "cbe": f"CBE(%) 不可计算：{reason}",
        }

    excluded_items = [
        {
            "ion": ion,
            "symbol": get_ion(ion).symbol,
            "reason": meta.get("code"),
            "reason_text": meta.get("text", ""),
        }
        for ion, meta in excluded.items()
    ]

    return {
        "sample": result_row.name,
        "constants_version": constants_version,
        "status": status,
        "sum_cation": sum_c,
        "sum_anion": sum_a,
        "cbe_pct": cbe_value,
        "thresholds": thresholds,
        "ions": ions,
        "excluded": excluded_items,
        "formula": formula,
        "near_threshold": bool(
            (trace or {}).get(
                "near_threshold",
                near_threshold_info(
                    cbe_value,
                    CBEThresholds(**thresholds) if thresholds else None,
                )["near_threshold"])),
        "near_threshold_detail": (trace or {}).get("near_threshold_detail"),
        "notes": notes,
        "missing_metadata": missing_metadata,
        "trace_available": trace is not None,
    }


def cbe_notes(result: pd.DataFrame) -> Tuple[str, ...]:
    """读回 :func:`compute_cbe` 的整表提示（缺列、默认未纳入、负值等）。"""
    return tuple(result.attrs.get(CBE_ATTR_NOTES, ()))


def cbe_thresholds(result: pd.DataFrame) -> dict:
    """读回 :func:`compute_cbe` 本次使用的阈值快照。"""
    return dict(result.attrs.get(CBE_ATTR_THRESHOLDS, {}))