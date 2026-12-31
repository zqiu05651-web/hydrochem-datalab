"""HydroChem DataLab —— 全项目唯一的常数与离子表来源。

设计约束
--------
1. 摩尔质量、电荷数、离子分类、CBE 阈值、状态字面量只在本文件出现；
   ``core/`` 其它模块一律 import，不得就地硬编码数值。
2. 当量质量（g/eq）**不存储**，由 ``Ion.equivalent_weight`` 现算 ``M / |z|``，
   保证"表里写的数"与"公式用的数"永远同源（Ca=40.078/2=20.039，不是手写的 20.04）。
3. 本文件只依赖 Python 标准库；``core/`` 不得 import streamlit 或任何 UI/绘图库。

数值依据
--------
* 摩尔质量取任务书给定值。以 IUPAC 2021 标准原子量（NIST）复算的对照：
  H 1.008、C 12.011、N 14.007、O 15.999、Na 22.98976928、Mg 24.305、
  S 32.06、Cl 35.45、K 39.0983、Ca 40.078、F 18.998403163。
  复算值（HCO3=61.016、CO3=60.008、SO4=96.056、NO3=62.004、NH4=18.039）
  与本表差异 ≤ 0.002 g/mol；为与用户既有 Excel 保持一致，本表沿用
  任务书数值。注意：该差异对 CBE 报告值影响约 0.0001pp，但对距阈值
  ≤0.01pp 的临界样判级可翻转（K1 复现），故元素约定单独声明（见
  ``ELEMENT_MOLAR_MASS``）且近阈值结果带临界标记。
* 电荷数与离子分类：GB/T 5750《生活饮用水标准检验方法》与
  APHA Standard Methods (23rd ed.) 的常规水化学离子清单。
* CBE 默认阈值 5% / 10%：Freeze & Cherry (1979) Groundwater；
  APHA Standard Methods 2510 B 常用工程判据。仅为默认值，可在界面配置。
"""

from __future__ import annotations

import math
import numbers
import re
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Dict, Iterable, Mapping, Optional, Tuple

# =====================================================================
# 0. 版本与状态字面量
# =====================================================================
APP_NAME = "HydroChem DataLab"
APP_NAME_ZH = "水化学原始数据处理与质量检核系统"
APP_VERSION = "0.1.0"
STAGE = "阶段1：计算内核（无界面）"

#: 计算常数的数据结构版本（与软件版本 APP_VERSION 是两件事）。
#: 修改离子摩尔质量、电荷数、默认参与集合、阈值默认值或 CBE 公式时**必须**递增：
#: 主版本=不兼容变更，次版本=新增离子/字段，补丁=数值修正。
#: ``explain_cbe()`` 会原样返回它，便于论文与审计记录"这份结果用的是哪套常数"。
#: 全项目只在此处定义，其它模块一律 import，不得重复写版本号。
#: 1.0.1（2026-12-27 修复批 05，用户批准方案甲）：元素氮摩尔质量由离子表
#: 反推的 14.007 改为显式声明的实验室约定 14.0067（见 ELEMENT_MOLAR_MASS），
#: element_N 换算相对变化 +2.14e-5；1.0.0 结果按旧约定解释。
CONSTANTS_VERSION = "1.0.1"

STATUS_PASS = "合格"
STATUS_WARNING = "警告"
STATUS_FAIL = "不合格"
STATUS_NOT_COMPUTABLE = "不可计算"

CBE_STATUS_ORDER: Tuple[str, str, str, str] = (
    STATUS_PASS,
    STATUS_WARNING,
    STATUS_FAIL,
    STATUS_NOT_COMPUTABLE,
)

#: |CBE| ≤ 5 合格（单位：%）
CBE_PASS_LIMIT_PCT = 5.0
#: 5 < |CBE| ≤ 10 警告（单位：%）
CBE_WARN_LIMIT_PCT = 10.0
#: 阈值边界比较容差：避免 5.000000000000001 这类浮点误差被误判为"警告"
CBE_BOUNDARY_TOL_PCT = 1e-9
#: 近阈值临界带宽（百分点）：|CBE| 距任一判级阈值 ≤ 此值时标记「临界」
#: 并显示未舍入值与常数版本；只标记、不改变判级规则（修复批 05）。
CBE_NEAR_THRESHOLD_PP = 0.01

#: 元素摩尔质量显式常数表（g/mol，修复批 05 起唯一来源，不得由离子表反推）。
#: * N=14.0067：本软件声明的**实验室约定**（方案甲，用户 2026-12-27 批准），
#:   与 NO3-N 报告惯例（因子 62.004/14.0067≈4.4267）一致，使
#:   14.0067 mg/L as N 与 62.004 mg/L as NO3- 等摩尔精确等价（差 <1e-12）。
#:   它不是 IUPAC 2021 常规值（14.007），但在 IUPAC 区间
#:   [14.00643, 14.00728] 内。代价：元素与离子质量不严格可加
#:   （14.0067+3×15.999=62.0037≠62.004，差 0.0003）——这是约定而非推导，
#:   不得据此改离子表。SI/AI 路径（run_si.py、deepseek_service.py）同批同步。
#: * O=15.999、H=1.008、Ca=40.078：与 IUPAC 2021 常规值/离子表一致。
#: * C=12.012、S=32.064：离子表反推的历史值显式化（IUPAC 2021 为
#:   12.011/32.06）；本批不改，避免与 CaCO3 因子/SI 的 S(6) 交叉变更，
#:   如需同步 IUPAC 须单独裁决并再递增 CONSTANTS_VERSION。
ELEMENT_MOLAR_MASS: Mapping[str, float] = MappingProxyType({
    "N": 14.0067,
    "O": 15.999,
    "H": 1.008,
    "C": 12.012,
    "S": 32.064,
    "Ca": 40.078,
})

# =====================================================================
# 1. 离子表
# =====================================================================
CATEGORY_CATION = "cation"
CATEGORY_ANION = "anion"


@dataclass(frozen=True)
class Ion:
    """一个水化学离子。

    Attributes
    ----------
    key : str
        规范键，如 ``"Na"``、``"HCO3"``、``"SO4"``。DataFrame 列名默认用它。
    symbol : str
        带电荷的展示符号，如 ``"Ca²⁺"``。
    name_zh : str
        中文名，如 ``"钙"``。
    molar_mass : float
        摩尔质量 M，g/mol。
    charge : int
        电荷数 |z|（正整数，不带符号）。
    category : str
        ``"cation"`` 或 ``"anion"``。
    default_in_cbe : bool
        是否默认参与 CBE。NH4+/NO2- 默认 False。
    note : str
        备注（为什么是必需/可选）。
    """

    key: str
    symbol: str
    name_zh: str
    molar_mass: float
    charge: int
    category: str
    default_in_cbe: bool = True
    note: str = ""

    @property
    def equivalent_weight(self) -> float:
        """当量质量，g/eq，由 M / |z| 现算（不得硬编码）。"""
        return self.molar_mass / self.charge

    @property
    def signed_charge(self) -> int:
        """带符号电荷：阳离子为正、阴离子为负。"""
        return self.charge if self.category == CATEGORY_CATION else -self.charge

    def __str__(self) -> str:  # pragma: no cover - 仅用于打印
        return f"{self.symbol}({self.name_zh})"


_IONS_ROWS = (
    # key,   symbol, name_zh,  molar_mass, charge, category,        default_in_cbe, note
    ("Na",   "Na⁺",   "钠",     22.990,     1, CATEGORY_CATION, True,  "必需离子；与 K 合并列（K+Na）时须人工指定归属"),
    ("K",    "K⁺",    "钾",     39.098,     1, CATEGORY_CATION, True,  "非必需离子：缺列时允许计算，但必须提示人工确认"),
    ("Ca",   "Ca²⁺",  "钙",     40.078,     2, CATEGORY_CATION, True,  "必需离子；硬度主要贡献"),
    ("Mg",   "Mg²⁺",  "镁",     24.305,     2, CATEGORY_CATION, True,  "必需离子；硬度主要贡献"),
    ("HCO3", "HCO₃⁻", "重碳酸盐", 61.017,    1, CATEGORY_ANION,  True,  "必需离子；滴定碱度通常以 HCO3 计"),
    ("CO3",  "CO₃²⁻", "碳酸盐",  60.009,     2, CATEGORY_ANION,  True,  "非必需但默认参与；pH>8.3 时才可能显著"),
    ("Cl",   "Cl⁻",   "氯化物",  35.45,      1, CATEGORY_ANION,  True,  "必需离子"),
    ("SO4",  "SO₄²⁻", "硫酸盐",  96.06,      2, CATEGORY_ANION,  True,  "必需离子"),
    ("NO3",  "NO₃⁻",  "硝酸盐",  62.004,     1, CATEGORY_ANION,  True,  "非必需但默认参与；污染指示指标"),
    ("F",    "F⁻",    "氟化物",  18.998,     1, CATEGORY_ANION,  True,  "非必需但默认参与"),
    ("NH4",  "NH₄⁺",  "铵",      18.039,     1, CATEGORY_CATION, False, "可选离子，默认不参与 CBE。TODO(待用户决定)：报告基准是 NH4⁺ 还是 NH4-N，两者相差 18.039/14.0067 倍（N 实验室约定，见 ELEMENT_MOLAR_MASS）"),
    ("NO2",  "NO₂⁻",  "亚硝酸盐", 46.005,    1, CATEGORY_ANION,  False, "可选离子，默认不参与 CBE。TODO(待用户决定)：报告基准是 NO2⁻ 还是 NO2-N，两者相差 46.005/14.0067 倍（N 实验室约定，见 ELEMENT_MOLAR_MASS）"),
)

IONS: Mapping[str, Ion] = MappingProxyType({row[0]: Ion(*row) for row in _IONS_ROWS})
ION_KEYS: Tuple[str, ...] = tuple(IONS)

#: 必需离子：缺任何一个（缺列或该行有 NaN）→ "不可计算"
REQUIRED_IONS: Tuple[str, ...] = ("Na", "Ca", "Mg", "HCO3", "Cl", "SO4")

#: CBE 阳离子侧默认集合
DEFAULT_CATIONS: Tuple[str, ...] = ("Na", "K", "Ca", "Mg")
#: CBE 阴离子侧默认集合
DEFAULT_ANIONS: Tuple[str, ...] = ("HCO3", "CO3", "Cl", "SO4", "NO3", "F")

#: 可选离子（默认不参与 CBE）
OPTIONAL_IONS: Tuple[str, ...] = ("NH4", "NO2")


def _validate_ion_table() -> None:
    """导入时自检：表结构坏了要立刻炸，而不是算错数。"""
    if len(IONS) != len(ION_KEYS):
        raise RuntimeError("离子表存在重复 key")
    for key, ion in IONS.items():
        if key != ion.key:
            raise RuntimeError(f"离子表 key 不一致：{key!r} vs {ion.key!r}")
        if ion.charge not in (1, 2):
            raise RuntimeError(f"{key} 电荷数异常：{ion.charge}")
        if not (ion.molar_mass > 0):
            raise RuntimeError(f"{key} 摩尔质量必须为正：{ion.molar_mass}")
        if ion.category not in (CATEGORY_CATION, CATEGORY_ANION):
            raise RuntimeError(f"{key} 类别未知：{ion.category}")
        if not (0 < ion.equivalent_weight < 500):
            raise RuntimeError(f"{key} 当量质量异常：{ion.equivalent_weight}")
    for group in (REQUIRED_IONS, DEFAULT_CATIONS, DEFAULT_ANIONS, OPTIONAL_IONS):
        unknown = [k for k in group if k not in IONS]
        if unknown:
            raise RuntimeError(f"离子集合引用了未知离子：{unknown}")
    if set(REQUIRED_IONS) - (set(DEFAULT_CATIONS) | set(DEFAULT_ANIONS)):
        raise RuntimeError("必需离子必须出现在默认阳/阴离子侧")
    for ion in OPTIONAL_IONS:
        if IONS[ion].default_in_cbe:
            raise RuntimeError(f"{ion} 标为可选却 default_in_cbe=True")


_validate_ion_table()


# =====================================================================
# 2. 名称归一化与同义写法（供列名识别使用；中文同义词词典在阶段2）
# =====================================================================
_ION_TEXT_TRANSLATE = str.maketrans(
    {
        "⁻": "-",
        "⁺": "+",
        "−": "-",  # U+2212 minus
        "–": "-",  # en dash
        "—": "-",  # em dash
        "·": "",
        "•": "",
        "×": "",
        "^": "",
    }
)
_ION_TEXT_STRIP = re.compile(r"[\s\(\)\[\]【】（）{}]")


def normalize_ion_text(text: object) -> str:
    """把离子写法归一化：全角→半角、上下标→ASCII、去空格括号、统一大写。

    例：``"ＨＣＯ₃⁻"`` → ``"HCO3-"``；``"SO₄²⁻"`` → ``"SO42-"``；
    ``"ca2+"`` → ``"CA2+"``。

    注意：本函数只处理离子写法，**不剥离单位**。``"Ca (mg/L)"`` 归一化后是
    ``"CA(MG/L)"``，不属于任何离子别名 —— 带单位的列名由阶段2 column_mapper 处理。
    """
    s = unicodedata.normalize("NFKC", str(text))
    s = s.translate(_ION_TEXT_TRANSLATE)
    s = _ION_TEXT_STRIP.sub("", s)
    return s.upper()


#: 各离子额外接受的写法（归一化前书写，构建别名表时再归一化）
_EXTRA_ALIASES: Dict[str, Tuple[str, ...]] = {
    "HCO3": ("HCO3-", "HCO3⁻", "HCO3-1", "HCO3(-)", "CO3H-"),
    "CO3": ("CO3 2-", "CO3-2", "CO3²⁻", "CO3--"),
    "SO4": ("SO4 2-", "SO4-2", "SO42-", "SO4²⁻", "SO4--"),
    "NO3": ("NO3-", "NO3⁻", "NO3(-)"),
    "NO2": ("NO2-", "NO2⁻"),
    "NH4": ("NH4+", "NH4⁺"),
    "Cl": ("Cl-", "Cl⁻"),
    "F": ("F-", "F⁻"),
    "Na": ("Na+", "Na⁺"),
    "K": ("K+", "K⁺"),
    "Ca": ("Ca2+", "Ca²⁺", "Ca++"),
    "Mg": ("Mg2+", "Mg²⁺", "Mg++"),
}


def _build_aliases() -> Dict[str, str]:
    aliases: Dict[str, str] = {}
    for ion in IONS.values():
        sign = "+" if ion.category == CATEGORY_CATION else "-"
        forms = {
            ion.key,
            ion.symbol,
            ion.key + sign,
            f"{ion.key}{ion.charge}{sign}",
            f"{ion.key}1{sign}",
        }
        forms.update(_EXTRA_ALIASES.get(ion.key, ()))
        for form in forms:
            norm = normalize_ion_text(form)
            if not norm:
                continue
            if norm in aliases and aliases[norm] != ion.key:
                raise RuntimeError(f"离子别名冲突：{norm!r} 同时映射到 {aliases[norm]} 与 {ion.key}")
            aliases[norm] = ion.key
    return aliases


ALIASES: Mapping[str, str] = MappingProxyType(_build_aliases())


class UnknownIonError(ValueError):
    """无法把文本识别为已知离子。"""


def try_ion_key(text: object) -> Optional[str]:
    """尝试把列名/写法识别为离子规范键；识别不了返回 ``None``（不猜）。"""
    if isinstance(text, Ion):
        return text.key
    if isinstance(text, str) and text.strip() == "":
        return None
    if text is None:
        return None
    return ALIASES.get(normalize_ion_text(text))


def canonical_ion_key(text: object) -> str:
    """识别为离子规范键，识别不了抛 :class:`UnknownIonError`。"""
    key = try_ion_key(text)
    if key is None:
        raise UnknownIonError(
            f"无法识别为已知离子：{text!r}。支持：{', '.join(ION_KEYS)}"
            "（可在阶段2的同义词词典中补充，不允许静默猜测）"
        )
    return key


def get_ion(ion: object) -> Ion:
    """按键或写法取 :class:`Ion`；未知离子抛 :class:`UnknownIonError`。"""
    if isinstance(ion, Ion):
        return ion
    return IONS[canonical_ion_key(ion)]


def ion_label(ion: object, *, with_name: bool = False) -> str:
    """用于日志/报告的展示名：默认 ``"Ca²⁺"``，``with_name=True`` 时 ``"Ca²⁺(钙)"``。"""
    obj = get_ion(ion)
    return f"{obj.symbol}({obj.name_zh})" if with_name else obj.symbol


def ion_labels(ions: Iterable[object], *, with_name: bool = False) -> str:
    """把多个离子拼成 ``"Na⁺、Cl⁻"``。"""
    return "、".join(ion_label(i, with_name=with_name) for i in ions)


# =====================================================================
# 3. CBE 阈值（新旧参数名兼容，默认取自本节顶部常数）
# =====================================================================
def _resolve_threshold_alias(
    legacy_name: str,
    legacy_value: Optional[float],
    alias_name: str,
    alias_value: Optional[float],
    default: float,
) -> float:
    """合并新旧阈值参数名；两者同时给出且数值不同 → ValueError（不静默取其一）。"""

    def _to_float(name: str, value) -> float:
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            raise ValueError(f"{name} 必须是数值，收到 {value!r}")
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} 必须是数值，收到 {value!r}") from exc

    if legacy_value is not None and alias_value is not None:
        legacy = _to_float(legacy_name, legacy_value)
        alias = _to_float(alias_name, alias_value)
        if legacy != alias:
            raise ValueError(
                f"阈值参数冲突：{legacy_name}={legacy!r} 与 {alias_name}={alias!r} 不一致；"
                "请只保留一种写法"
            )
        return legacy
    if legacy_value is not None:
        return _to_float(legacy_name, legacy_value)
    if alias_value is not None:
        return _to_float(alias_name, alias_value)
    return float(default)


@dataclass(frozen=True, init=False)
class CBEThresholds:
    """CBE 判定阈值（百分点）。

    判定规则：``|CBE| ≤ pass_limit`` 合格；``pass_limit < |CBE| ≤ warn_limit``
    警告；否则不合格。边界用 ``CBE_BOUNDARY_TOL_PCT`` 容差比较。

    参数名（2026-11-23 起新旧并存，旧名继续有效）：

    ============== =========== ====================================
    旧名            新名        说明
    pass_limit_pct  pass_limit  合格上限，默认 5
    warn_limit_pct  warn_limit  警告上限，默认 10
    ============== =========== ====================================

    新旧同时传入且数值不同 → :class:`ValueError`；数值相同时允许（便于逐步迁移）。
    """

    pass_limit_pct: float
    warn_limit_pct: float

    def __init__(
        self,
        pass_limit_pct: Optional[float] = None,
        warn_limit_pct: Optional[float] = None,
        *,
        pass_limit: Optional[float] = None,
        warn_limit: Optional[float] = None,
    ) -> None:
        object.__setattr__(
            self,
            "pass_limit_pct",
            _resolve_threshold_alias(
                "pass_limit_pct", pass_limit_pct, "pass_limit", pass_limit, CBE_PASS_LIMIT_PCT
            ),
        )
        object.__setattr__(
            self,
            "warn_limit_pct",
            _resolve_threshold_alias(
                "warn_limit_pct", warn_limit_pct, "warn_limit", warn_limit, CBE_WARN_LIMIT_PCT
            ),
        )
        self.__post_init__()

    @property
    def pass_limit(self) -> float:
        """合格上限的新名字（与 ``pass_limit_pct`` 同值）。"""
        return self.pass_limit_pct

    @property
    def warn_limit(self) -> float:
        """警告上限的新名字（与 ``warn_limit_pct`` 同值）。"""
        return self.warn_limit_pct

    def __post_init__(self) -> None:
        for name in ("pass_limit_pct", "warn_limit_pct"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} 必须是数值，收到 {value!r}")
            if math.isnan(value) or math.isinf(value):
                raise ValueError(f"{name} 必须是有限数值，收到 {value!r}")
            if value < 0:
                raise ValueError(f"{name} 不得为负：{value}")
        if self.pass_limit_pct >= self.warn_limit_pct:
            raise ValueError(
                f"pass_limit_pct({self.pass_limit_pct}) 必须小于 "
                f"warn_limit_pct({self.warn_limit_pct})"
            )

    def as_dict(self) -> Dict[str, float]:
        """返回旧键名（保持既有调用/报告格式不变）。"""
        return {
            "pass_limit_pct": float(self.pass_limit_pct),
            "warn_limit_pct": float(self.warn_limit_pct),
        }


DEFAULT_CBE_THRESHOLDS = CBEThresholds()


# =====================================================================
# 4. CBE 输出契约：列名 / attrs 键 / 离子排除原因码
#    集中在此，避免 cbe.py、页面、导出各写一份字符串而漂移。
# =====================================================================
CBE_COL_SUM_CATION = "sum_cation"
CBE_COL_SUM_ANION = "sum_anion"
CBE_COL_CBE_PCT = "cbe_pct"
CBE_COL_STATUS = "status"
CBE_COL_STATUS_DETAIL = "status_detail"
CBE_COL_MISSING_IONS = "missing_ions"
CBE_COL_MISSING_TYPE = "missing_type"
CBE_COL_IONS_USED = "ions_used"
CBE_COL_IONS_EXCLUDED = "ions_excluded"
CBE_COL_TRACE = "cbe_trace"

CBE_OUTPUT_COLUMNS: Tuple[str, ...] = (
    CBE_COL_SUM_CATION,
    CBE_COL_SUM_ANION,
    CBE_COL_CBE_PCT,
    CBE_COL_STATUS,
    CBE_COL_STATUS_DETAIL,
    CBE_COL_MISSING_IONS,
    CBE_COL_MISSING_TYPE,
    CBE_COL_IONS_USED,
    CBE_COL_IONS_EXCLUDED,
    CBE_COL_TRACE,
)

#: 整表提示（缺列、默认未纳入的离子、负值等）在 ``DataFrame.attrs`` 中的键
CBE_ATTR_NOTES = "cbe_notes"
#: 本次计算所用阈值快照在 ``DataFrame.attrs`` 中的键
CBE_ATTR_THRESHOLDS = "cbe_thresholds"

#: 离子未参与计算的原因码
EXCLUSION_COLUMN_ABSENT = "COLUMN_ABSENT"
EXCLUSION_VALUE_MISSING = "VALUE_MISSING"
EXCLUSION_NON_FINITE = "NON_FINITE"
EXCLUSION_OPTIONAL_DEFAULT = "OPTIONAL_DEFAULT_EXCLUDED"
EXCLUSION_BY_CONFIG = "EXCLUDED_BY_CONFIG"

EXCLUSION_REASON_TEXT: Mapping[str, str] = MappingProxyType(
    {
        EXCLUSION_COLUMN_ABSENT: "数据表中没有该离子列",
        EXCLUSION_VALUE_MISSING: "该样品该离子值为空",
        EXCLUSION_NON_FINITE: "该样品该离子值为正/负无穷",
        EXCLUSION_OPTIONAL_DEFAULT: "可选离子（NH4+/NO2-）默认不参与 CBE",
        EXCLUSION_BY_CONFIG: "该离子不在本次计算的阳/阴离子集合中",
    }
)


__all__ = [
    "APP_NAME",
    "APP_NAME_ZH",
    "APP_VERSION",
    "STAGE",
    "CONSTANTS_VERSION",
    "STATUS_PASS",
    "STATUS_WARNING",
    "STATUS_FAIL",
    "STATUS_NOT_COMPUTABLE",
    "CBE_STATUS_ORDER",
    "CBE_PASS_LIMIT_PCT",
    "CBE_WARN_LIMIT_PCT",
    "CBE_BOUNDARY_TOL_PCT",
    "CBE_NEAR_THRESHOLD_PP",
    "ELEMENT_MOLAR_MASS",
    "CATEGORY_CATION",
    "CATEGORY_ANION",
    "Ion",
    "IONS",
    "ION_KEYS",
    "REQUIRED_IONS",
    "DEFAULT_CATIONS",
    "DEFAULT_ANIONS",
    "OPTIONAL_IONS",
    "ALIASES",
    "UnknownIonError",
    "normalize_ion_text",
    "try_ion_key",
    "canonical_ion_key",
    "get_ion",
    "ion_label",
    "ion_labels",
    "CBEThresholds",
    "DEFAULT_CBE_THRESHOLDS",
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
    "EXCLUSION_COLUMN_ABSENT",
    "EXCLUSION_VALUE_MISSING",
    "EXCLUSION_NON_FINITE",
    "EXCLUSION_OPTIONAL_DEFAULT",
    "EXCLUSION_BY_CONFIG",
    "EXCLUSION_REASON_TEXT",
]