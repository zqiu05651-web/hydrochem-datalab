"""PHREEQC 饱和指数（SI）扩展桥接脚本（纯标准库）。

职责：
1. 读入样品 CSV（与学术图件扩展同一 mg/L 已核验剖面契约：
   Sample, Na, K, Ca, Mg, Cl, SO4, HCO3, CO3, NO3, F, TDS, EC, pH；
   可选 NO3_basis/SO4_basis/HCO3_basis 列声明报告基准，缺省离子基准）；
2. 生成 PHREEQC 输入 phreeqc_input.pqi（TITLE×5 + SELECTED_OUTPUT 1 +
   逐样品 SOLUTION 块；缺失离子整行省略，实测 0（如 K=0）照抄 0）。
   **基准（修复批 14，R03；批 B 原子量统一）**：N(5)/S(6)/Alkalinity
   一律显式 `as` 声明与报告基准一致（元素基准 `as N` / `as S` 原值；
   离子/碱度基准写入值按本地数据库 gfw 与软件摩尔质量之比缩放，
   见 `phreeqc_value`，如 62.004 mg/L as NO3 写 `62.0067 as NO3`），
   不再手工换算后裸写——数据库 S(6) 默认质量式为 SO4，旧写法
   （SO4 先换算为元素 S 再裸写）被引擎二次按 SO4 解释，硫总量
   只剩约 1/3，石膏 SI 系统性偏低约 0.46。未解析/冲突基准、
   同号样品、非有限输入值一律拒绝生成，不静默假设。缺 pH 样品
   显式写入假设默认 pH 7 并逐行标记（pH_source=assumed_default），
   TITLE 不称 measured；
3. 在纯 ASCII 临时目录内以相对路径调用随包的 phreeqc.exe
   （中文字符出现在命令行参数路径中会让 phreeqc.exe 报 Cannot open file，
   因此 exe / 数据库 / 输入输出全部先复制进 ASCII 临时目录再运行）；
4. 解析 selected output（.sel）为 si_results.csv + manifest.json。

整批运行后个别样品无结果时，逐个单独重跑隔离失败，单个样品失败
只记入 manifest.failures，不拖垮整批。任何失败都如实记录，不伪造数值。

手动运行：
    python run_si.py --input samples.csv --out 输出目录 --temp 25
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PHREEQC_VERSION = "3.8.6-17100"
#: 桥接脚本版本（与 extension.json 同步；1.1.0 起 S(6) 显式 as SO4，
#: 1.1.1 起离子/碱度写入值按数据库 gfw 缩放，旧版 SI 不可比，见 README）。
BRIDGE_VERSION = "1.1.2"
DATABASE_NAME = "phreeqc.dat"
MINERALS = ["Calcite", "Dolomite", "Gypsum", "Halite"]

#: 与 academic_charts/charts.py 相同的输入列契约（mg/L）。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH"]

#: SOLUTION 块内的元素行顺序：
#: (CSV 列, pqi 写法, 是否碱度行)
_ELEMENT_LINES = [
    ("HCO3", "Alkalinity", True),
    ("F", "F", False),
    ("Cl", "Cl", False),
    ("NO3", "N(5)", False),
    ("SO4", "S(6)", False),
    ("Na", "Na", False),
    ("K", "K", False),
    ("Mg", "Mg", False),
    ("Ca", "Ca", False),
]

#: 缺 pH 时的假设默认 pH（修复批 14）：显式写入 pqi 并逐行标记，
#: 与 PHREEQC 隐含默认一致，但不得冒充实测。
DEFAULT_PH = 7.0

#: PHREEQC selected output 缺相哨兵值：不是真实 SI，解析层转 failures。
SI_MISSING_SENTINEL = -999.999

#: 每列允许的报告基准声明
ALLOWED_BASES = {
    "NO3": ("ion", "element_N"),
    "SO4": ("ion", "element_S"),
    "HCO3": ("ion", "CaCO3", "titration_alkalinity"),
}
DEFAULT_BASES = {"NO3": "ion", "SO4": "ion", "HCO3": "ion"}


class BasisError(ValueError):
    """报告基准未解析或与列冲突：拒绝生成 pqi，不静默假设。"""


class DuplicateSampleError(ValueError):
    """同号样品进入 SI 桥接：拒绝（修复批 14 推荐，简单安全）。

    结果以样品编号为键，同号并存必然静默覆盖，故整批拒绝并点名。
    """


class NonFiniteInputError(ValueError):
    """输入含 nan/inf 非有限值：拒绝生成 pqi，不把错误推迟到引擎。"""


class DatabaseGfwError(ValueError):
    """数据库 element_gfw 无法解析：拒绝套用随包库写死缩放（R03）。"""


def validate_samples(samples: list[dict]) -> None:
    """同号与非有限输入校验（build_pqi/compute_si/main 共用）。"""
    seen: set[str] = set()
    dups: list[str] = []
    for sample in samples:
        sid = sample.get("sample_id")
        if sid in seen and sid not in dups:
            dups.append(sid)
        seen.add(sid)
        for col, val in (sample.get("values") or {}).items():
            if val is not None and not math.isfinite(float(val)):
                raise NonFiniteInputError(
                    f"样品 {sid} {col} 为非有限值 {val!r}，拒绝生成 pqi；"
                    "请核对原始数据（缺失请留空，不要填 nan/inf）")
    if dups:
        raise DuplicateSampleError(
            "同号样品拒绝进入 SI 桥接（重复样品编号："
            + "、".join(str(d) for d in dups)
            + "）；请先在核对步骤改号或合并，SI 不做静默覆盖")


PH_LABELS = {
    "synthetic": "模拟",
    "synthetic_corrected": "模拟（人工更正）",
    "corrected": "人工更正",
    "formula_derived": "公式派生",
    "external_formula": "外部处理·公式派生·未独立核实",
    "external": "外部处理·未独立核实",
    "declared_measured": "声明为实测·未核实",
    "reviewed_measured": "实测（已核对）",
    "unverified": "输入值（来源未核实）",
    "assumed_default": "默认假设pH=7（缺少输入值）",
}


def ph_source(sample: dict) -> str:
    """Carry the source declared by the caller. A missing value always uses the default."""
    if (sample.get("values") or {}).get("pH") is None:
        return "assumed_default"
    code = sample.get("pH_source")
    if not isinstance(code, str) or code not in PH_LABELS or code == "assumed_default":
        return "unverified"
    return code


def resolve_bases(sample: dict, defaults: dict | None = None) -> dict:
    """合并 CLI 默认基准与样品行内基准声明，逐列校验。"""
    merged = dict(DEFAULT_BASES)
    if defaults:
        merged.update(defaults)
    merged.update(sample.get("bases") or {})
    for col, allowed in ALLOWED_BASES.items():
        basis = merged.get(col)
        if basis not in allowed:
            raise BasisError(
                f"样品 {sample.get('sample_id')} {col} 报告基准 {basis!r} "
                f"未解析或冲突；可选 {'/'.join(allowed)}，"
                "请在 CSV 的 " + col + "_basis 列或命令行参数中声明")
    return merged


#: 原子量口径统一（批 B，R03）：随包 phreeqc.dat 的
#: SOLUTION_MASTER_SPECIES element_gfw 为 N 14.0067、O 16、S 32.064、
#: H 1.008、C 12.0111、Ca 40.08，故数据库公式量 gfw(NO3)=62.0067、
#: gfw(SO4)=96.064、gfw(HCO3)=61.0191、CaCO3 当量=50.04555；
#: 软件摩尔质量（core.constants）为 NO3 62.004、SO4 96.06、
#: HCO3 61.017、CaCO3 当量 50.0435。元素基准与数据库恰一致
#: （N 14.0067、S 32.064），原值显式 as N/as S 即与软件同摩尔；
#: 离子/碱度基准若原值写入，引擎按数据库 gfw 折摩尔，与元素入口
#: 差 4.2–4.4e-5（O=16 与软件 O=15.999 之差），超双入口 1e-5 判据。
#: 故离子/碱度写入值乘 gfw_数据库/M_软件，使引擎折出的摩尔数与
#: 软件口径（及元素入口）严格一致；声明仍显式 as，不裸写。
#: 独立比对见同目录 compare_k6.py（gfw 现场解析自 phreeqc.dat）。
#: 软件摩尔质量/元素质量（core.constants 口径），缩放分母。
_SOFTWARE_MASS = {
    ("NO3", "ion"): 62.004, ("NO3", "element_N"): 14.0067,
    ("SO4", "ion"): 96.06, ("SO4", "element_S"): 32.064,
    ("HCO3", "ion"): 61.017, ("HCO3", "titration_alkalinity"): 61.017,
    ("HCO3", "CaCO3"): 50.0435,
}
#: 随包 phreeqc.dat 的缩放（上注 gfw/软件质量）；仅未指定数据库时
#: 使用。指定 --database（非随包库）时必须现场解析该库 gfw 重算
#: 缩放，解析失败明确拒绝，绝不套用本表（R03）。
_GFW_SCALE = {
    ("NO3", "ion"): 62.0067 / 62.004,
    ("NO3", "element_N"): 14.0067 / 14.0067,
    ("SO4", "ion"): 96.064 / 96.06,
    ("SO4", "element_S"): 32.064 / 32.064,
    ("HCO3", "ion"): 61.0191 / 61.017,
    ("HCO3", "titration_alkalinity"): 61.0191 / 61.017,
    ("HCO3", "CaCO3"): 50.04555 / 50.0435,
}


def parse_database_gfw(database) -> dict:
    """解析指定数据库 SOLUTION_MASTER_SPECIES 的 element_gfw，
    返回 {(列, 基准): 缩放系数}（数据库公式量/软件摩尔质量）。

    缺元素或格式不可解析抛 DatabaseGfwError——换库时不得套用
    随包库写死缩放冒充该库口径（R03）。
    """
    path = Path(database)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise DatabaseGfwError(f"数据库不可读：{path}（{exc}）") from exc
    gfw: dict[str, float] = {}
    in_block = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SOLUTION_MASTER_SPECIES"):
            in_block = True
            continue
        if in_block and line.startswith("SOLUTION_SPECIES"):
            break
        if not in_block or not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 5:
            try:
                gfw[parts[0]] = float(parts[4])
            except ValueError:
                continue
    missing = [e for e in ("N", "O", "S", "H", "C", "Ca")
               if e not in gfw or not math.isfinite(gfw[e]) or gfw[e] <= 0]
    if missing:
        raise DatabaseGfwError(
            f"数据库 {path} 的 SOLUTION_MASTER_SPECIES 缺可用 "
            f"element_gfw：{missing}；拒绝套用随包 phreeqc.dat 的"
            "写死缩放系数，请换用可解析 gfw 的数据库或随包库")
    formula = {
        ("NO3", "ion"): gfw["N"] + 3 * gfw["O"],
        ("NO3", "element_N"): gfw["N"],
        ("SO4", "ion"): gfw["S"] + 4 * gfw["O"],
        ("SO4", "element_S"): gfw["S"],
        ("HCO3", "ion"): gfw["H"] + gfw["C"] + 3 * gfw["O"],
        ("HCO3", "titration_alkalinity"): gfw["H"] + gfw["C"] + 3 * gfw["O"],
        ("HCO3", "CaCO3"): (gfw["Ca"] + gfw["C"] + 3 * gfw["O"]) / 2.0,
    }
    return {key: formula[key] / _SOFTWARE_MASS[key] for key in formula}


def phreeqc_value(col: str, value: float, basis: str,
                  gfw_scale: dict | None = None) -> tuple[float, str]:
    """报告值 → PHREEQC 写入值与显式 `as` 声明后缀（修复批 14，R03）。

    与报告基准一致的显式声明，交给引擎按数据库公式量换算，不手工
    换算后裸写（数据库 S(6) 默认质量式 SO4、N(5) 默认质量式 N，
    裸写元素值对 S 会被二次解释、总量只剩约 1/3）。写入值按
    gfw_scale（数据库公式量/软件摩尔质量）缩放，元素基准同理
    （随包库恰为 1，换库按该库元素 gfw 重算）。
    """
    scale = _GFW_SCALE if gfw_scale is None else gfw_scale
    if col == "NO3":
        suffix = " as N" if basis == "element_N" else " as NO3"
        return value * scale[("NO3", basis)], suffix
    if col == "SO4":
        suffix = " as S" if basis == "element_S" else " as SO4"
        return value * scale[("SO4", basis)], suffix
    if col == "HCO3":
        suffix = " as CaCO3" if basis == "CaCO3" else " as HCO3"
        return value * scale[("HCO3", basis)], suffix
    return value, ""


def fmt_num(value: float) -> str:
    """数值格式与黄金 pqi 一致：%.15g（25 → '25'，7.8 → '7.8'）。"""
    return format(float(value), ".15g")


def _cell(row: dict, col: str) -> float | None:
    raw = row.get(col)
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "":
            return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def read_samples(csv_path: Path) -> list[dict]:
    """读样品 CSV → [{'sample_id', 'values', 'bases'}]。

    可选 NO3_basis/SO4_basis/HCO3_basis 列逐行声明报告基准；
    空单元格表示沿用命令行默认基准。
    """
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        samples = []
        for row in reader:
            sid = (row.get("Sample") or "").strip()
            if not sid:
                continue
            bases = {}
            for col in ALLOWED_BASES:
                raw = (row.get(col + "_basis") or "").strip()
                if raw:
                    bases[col] = raw
            samples.append({
                "sample_id": sid,
                "values": {c: _cell(row, c) for c in CSV_COLUMNS[1:]},
                "bases": bases,
                "pH_source": (row.get("pH_source") or "").strip(),
            })
    return samples


def _field(keyword: str, value: str) -> str:
    """SOLUTION 块字段行：4 空格缩进，关键字左对齐宽 11，值自第 15 列起。"""
    return f"    {keyword:<11}{value}"


def build_pqi(samples: list[dict], temperature: float = 25.0,
              bases: dict | None = None, database=None,
              gfw_scale: dict | None = None) -> str:
    """生成 PHREEQC 输入文本；N(5)/S(6)/Alkalinity 显式 as 声明。

    database 给定时缩放系数现场解析该库 gfw（R03 换库绑定）；
    gfw_scale 给定时直接用该缩放；都未给定时用随包库口径。
    """
    if gfw_scale is None and database:
        gfw_scale = parse_database_gfw(database)
    validate_samples(samples)
    if not math.isfinite(float(temperature)):
        raise NonFiniteInputError(
            f"计算温度为非有限值 {temperature!r}，拒绝生成 pqi")
    temp_s = fmt_num(temperature)
    missing_ph = [s["sample_id"] for s in samples
                  if ph_source(s) == "assumed_default"]
    if missing_ph:
        ph_title = (
            "TITLE  pH = reported value where available; "
            f"assumed default pH {fmt_num(DEFAULT_PH)} where missing "
            f"({len(missing_ph)} sample(s), flagged per-sample as "
            "pH_source=assumed_default); pe = 4; "
            "Alkalinity declared as HCO3 or as CaCO3 per reporting basis")
    else:
        ph_title = (
            "TITLE  pH = input value (origin in results); pe = 4; "
            "Alkalinity declared as HCO3 or as CaCO3 per reporting basis")
    lines = [
        f"TITLE  Water samples ({len(samples)} samples): saturation indices for",
        "TITLE  Calcite, Dolomite, Gypsum, Halite",
        f"TITLE  temp = {temp_s} C (batch calculation setting)",
        ph_title,
        "TITLE  units mg/L; N(5)/S(6)/Alkalinity written with explicit as-declaration matching the declared reporting basis",
        "",
        "SELECTED_OUTPUT 1",
        f"    {'-reset':<13}false",
        f"    {'-solution':<13}true",
        f"    {'-si':<13}Calcite   Dolomite   Gypsum   Halite",
        "",
    ]
    for idx, sample in enumerate(samples, start=1):
        v = sample["values"]
        lines.append(f"SOLUTION {idx}  {sample['sample_id']}")
        lines.append(_field("temp", temp_s))
        if v.get("pH") is not None:
            lines.append(_field("pH", fmt_num(v["pH"])))
        else:
            # 缺 pH：显式假设默认 pH（逐行标记见 manifest/CSV），
            # 不靠引擎隐含默认、不冒充实测。
            lines.append(_field("pH", fmt_num(DEFAULT_PH)))
        lines.append(_field("pe", "4"))
        lines.append(_field("units", "mg/L"))
        sample_bases = resolve_bases(sample, bases)
        for col, label, is_alk in _ELEMENT_LINES:
            val = v.get(col)
            if val is None:
                continue  # 缺失离子整行省略，不填 0 冒充实测
            written, suffix = phreeqc_value(
                col, val, sample_bases.get(col, "ion"), gfw_scale)
            lines.append(_field(label, f"{fmt_num(written)}{suffix}"))
        lines.append("")
    lines.append("END")
    return "\n".join(lines) + "\n"


def parse_sel(text: str) -> dict[int, dict[str, float]]:
    """解析 PHREEQC selected output（制表符分隔）。

    表头形如： soln  si_Calcite  si_Dolomite  si_Gypsum  si_Halite
    返回 {溶液序号: {'Calcite': float, 'Dolomite': float, ...}}。
    """
    results: dict[int, dict[str, float]] = {}
    header: list[str] | None = None
    for raw in text.splitlines():
        parts = [p.strip() for p in raw.split("\t")]
        parts = [p for p in parts if p != ""]
        if not parts:
            continue
        if parts[0] == "soln":
            header = parts
            continue
        if header is None:
            continue
        try:
            soln = int(float(parts[0]))
        except ValueError:
            continue
        row: dict[str, float] = {}
        for name, token in zip(header[1:], parts[1:]):
            mineral = name[3:] if name.startswith("si_") else name
            try:
                val = float(token)
            except ValueError:
                continue
            # 缺相哨兵 -999.999 与 nan/inf 不是真实 SI：不透传，
            # 该矿物视为未得到，compute_si 转 failures（修复批 14）。
            if not math.isfinite(val) or val == SI_MISSING_SENTINEL:
                continue
            row[mineral] = val
        if row:
            results[soln] = row
    return results


def _find_sel(work: Path) -> Path | None:
    for cand in sorted(work.glob("*.sel")) + [work / "selected-output"]:
        if cand.is_file() and "si_Calcite" in cand.read_text(
                encoding="utf-8", errors="replace"):
            return cand
    return None


def _run_phreeqc(exe: Path, database: Path, pqi_text: str,
                 work: Path) -> dict[int, dict[str, float]]:
    """在 ASCII 临时目录内运行 phreeqc（相对路径传参），返回解析后的 SI。

    exe / 数据库复制进 work 后以相对名调用，避免中文路径进入命令行。
    """
    work.mkdir(parents=True, exist_ok=True)
    local_exe = work / "phreeqc.exe"
    if exe.resolve() != local_exe.resolve():
        shutil.copy2(exe, local_exe)
        shutil.copy2(database, work / DATABASE_NAME)
    (work / "phreeqc_input.pqi").write_text(pqi_text, encoding="utf-8")
    proc = subprocess.run(
        [str(local_exe), "phreeqc_input.pqi", "phreeqc_output.txt",
         DATABASE_NAME],
        cwd=str(work), capture_output=True, text=True, timeout=600,
        stdin=subprocess.DEVNULL)
    sel = _find_sel(work)
    if sel is None:
        tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise RuntimeError(
            f"PHREEQC 未生成 selected output（退出码 {proc.returncode}）：{tail}")
    return parse_sel(sel.read_text(encoding="utf-8", errors="replace"))


def _row_error(row: dict | None) -> str | None:
    """SI 行有效性：四矿物齐全、有限、非缺相哨兵，否则给出失败原因。

    parse_sel 已剔除哨兵/非有限，此处再兜底校验（修复批 14）：
    哨兵 -999.999 与 nan/inf 绝不作为真实 SI 透传。
    """
    if not row:
        return "未得到 SI 结果"
    bad = []
    for m in MINERALS:
        if m not in row:
            bad.append(f"{m} 缺失（缺相哨兵 {SI_MISSING_SENTINEL} 或未输出）")
        elif not math.isfinite(float(row[m])):
            bad.append(f"{m} 为非有限值 {row[m]!r}")
        elif float(row[m]) == SI_MISSING_SENTINEL:
            bad.append(f"{m} 为缺相哨兵 {SI_MISSING_SENTINEL}")
    return "；".join(bad) if bad else None


def compute_si(samples: list[dict], temperature: float, exe: Path,
               database: Path, work_root: Path, bases: dict | None = None) -> dict:
    """整批运行 + 缺失样品逐个隔离重跑。返回结果字典（见 manifest 结构）。

    status 三态（修复批 14）：complete 全成 / partial 部分失败 /
    failed 全失败；ph_sources 逐行标记 pH 来源。
    同号/非有限输入在调用引擎前拒绝（抛错，不静默覆盖/透传）。
    """
    validate_samples(samples)
    # R03：数据库存在则现场解析 gfw 绑定缩放（不可解析明确拒绝）；
    # 数据库文件不存在时不套缩放产出结果——_run_phreeqc 复制阶段
    # 即失败并记 failures，不会以写死缩放算出 SI。
    gfw_scale = (parse_database_gfw(database)
                 if Path(database).is_file() else None)
    warnings: list[str] = []
    for s in samples:
        if s["values"].get("pH") is None:
            warnings.append(
                f"样品 {s['sample_id']} 缺 pH：已按假设默认 pH "
                f"{fmt_num(DEFAULT_PH)} 计算并逐行标记"
                "（pH_source=assumed_default），SI 仅供参考、不得称实测 pH 结果")
        if s["values"].get("CO3") is not None:
            warnings.append(f"样品 {s['sample_id']} 含 CO3，本扩展碱度以 HCO3 计，CO3 未单独纳入")
    results: dict[str, dict[str, float]] = {}
    failures: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="phreeqc_batch_",
                                     dir=str(work_root)) as td:
        try:
            parsed = _run_phreeqc(exe, database, build_pqi(samples, temperature, bases, gfw_scale=gfw_scale),
                                  Path(td))
        except Exception as exc:
            # 整批失败（如单个异常样品拖垮 PHREEQC 且未生成 .sel）时退回
            # 逐样品隔离重跑，不让整批崩溃、不丢 manifest（修复批 A）。
            warnings.append(f"整批运行失败（{exc}），已退回逐样品隔离重跑")
            parsed = {}
    for idx, s in enumerate(samples, start=1):
        if idx in parsed and _row_error(parsed[idx]) is None:
            results[s["sample_id"]] = {m: parsed[idx][m] for m in MINERALS}

    missing = [s for s in samples if s["sample_id"] not in results]
    for s in missing:
        try:
            with tempfile.TemporaryDirectory(prefix="phreeqc_one_",
                                             dir=str(work_root)) as td:
                parsed = _run_phreeqc(
                    exe, database, build_pqi([s], temperature, bases, gfw_scale=gfw_scale), Path(td))
            row = parsed.get(1)
            err = _row_error(row)
            if err is None:
                results[s["sample_id"]] = {m: row[m] for m in MINERALS}
            else:
                failures.append({"sample": s["sample_id"],
                                 "error": f"单独重跑仍未得到完整 SI 结果：{err}"})
        except Exception as exc:  # 单个样品失败如实记录，不拖垮整批
            failures.append({"sample": s["sample_id"], "error": str(exc)})
    if results and not failures:
        status = "complete"
    elif results:
        status = "partial"
    else:
        status = "failed"
    return {"results": results, "failures": failures, "warnings": warnings,
            "status": status,
            "ph_sources": {s["sample_id"]: ph_source(s) for s in samples}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PHREEQC 饱和指数计算（HydroChem 扩展）")
    ap.add_argument("--input", required=True, help="样品 CSV（mg/L 已核验剖面）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--temp", type=float, default=25.0, help="计算温度 °C（默认 25）")
    ap.add_argument("--exe", default=None, help="phreeqc 可执行文件路径（默认本地 bin/phreeqc.exe）")
    ap.add_argument("--database", default=None, help="数据库路径（默认本地 database/phreeqc.dat）")
    ap.add_argument("--no3-basis", default="ion", choices=ALLOWED_BASES["NO3"],
                    help="CSV 中 NO3 列报告基准（默认 ion=以 NO3- 计；element_N=以 N 计）")
    ap.add_argument("--so4-basis", default="ion", choices=ALLOWED_BASES["SO4"],
                    help="CSV 中 SO4 列报告基准（默认 ion=以 SO4-- 计；element_S=以 S 计）")
    ap.add_argument("--hco3-basis", default="ion", choices=ALLOWED_BASES["HCO3"],
                    help="CSV 中 HCO3 列报告基准（默认 ion；CaCO3=总碱度以 CaCO3 计）")
    args = ap.parse_args(argv)
    cli_bases = {"NO3": args.no3_basis, "SO4": args.so4_basis,
                 "HCO3": args.hco3_basis}

    ext_dir = Path(__file__).resolve().parent
    exe = Path(args.exe) if args.exe else ext_dir / "bin" / "phreeqc.exe"
    database = (Path(args.database) if args.database
                else ext_dir / "database" / DATABASE_NAME)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # R03：缩放绑定实际数据库——先解析其 gfw，失败明确拒绝，
    # 不套用随包库写死系数；manifest 记录实际数据库名。
    try:
        gfw_scale = parse_database_gfw(database)
    except DatabaseGfwError as exc:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "manifest.json").write_text(json.dumps({
            "extension": "phreeqc_si", "extension_version": BRIDGE_VERSION,
            "database": database.name, "status": "failed", "results": [],
            "failures": [{"sample": "(数据库)", "error": str(exc)}],
            "warnings": [], "produced": []},
            ensure_ascii=False, indent=2), encoding="utf-8")
        return 2
    manifest: dict = {
        "extension": "phreeqc_si",
        "extension_version": BRIDGE_VERSION,
        "phreeqc_version": PHREEQC_VERSION,
        "database": database.name,
        "database_sha256": (hashlib.sha256(database.read_bytes()).hexdigest()
                            if database.is_file() else None),
        "temperature_c": args.temp,
        "reporting_bases": cli_bases,
        "phreeqc_element_conversion": (
            "explicit as-declarations matching declared reporting basis: "
            "N(5) as NO3 (or as N if element_N declared); "
            "S(6) as SO4 (or as S if element_S declared); "
            "Alkalinity as HCO3/CaCO3 per declared basis; "
            "ion/alkalinity written masses scaled by the actual "
            f"database ({database.name}) gfw / software molar mass "
            f"(scale NO3 {gfw_scale[('NO3', 'ion')]:.8g}, "
            f"SO4 {gfw_scale[('SO4', 'ion')]:.8g}, "
            f"HCO3 {gfw_scale[('HCO3', 'ion')]:.8g}, "
            f"CaCO3 eq {gfw_scale[('HCO3', 'CaCO3')]:.8g}; bundled "
            "phreeqc.dat gfw NO3 62.0067, SO4 96.064, HCO3 61.0191, "
            "CaCO3 eq 50.04555) so engine "
            "moles match the software convention and the element entry "
            "(batch B / R03, bridge 1.1.2; SI values computed with the "
            "previous bare element-mass S(6) writing, or pre-1.1.1 "
            "unscaled ion writing, are not comparable)"),
        "status": "failed",
        "results": [],
        "failures": [],
        "warnings": [],
        "produced": [],
    }
    if not exe.is_file() or not database.is_file():
        manifest["failures"].append({
            "sample": "(扩展)",
            "error": f"缺少 PHREEQC 程序或数据库：exe={exe} database={database}"})
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return 2

    samples = read_samples(Path(args.input))
    try:
        pqi_text = build_pqi(samples, args.temp, cli_bases, database=database)
    except (BasisError, DuplicateSampleError, NonFiniteInputError, DatabaseGfwError) as exc:
        manifest["failures"].append({"sample": "(输入校验)", "error": str(exc)})
        manifest["status"] = "failed"
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return 2
    (out_dir / "phreeqc_input.pqi").write_text(pqi_text, encoding="utf-8")
    manifest["produced"].append("phreeqc_input.pqi")

    outcome = compute_si(samples, args.temp, exe, database, out_dir, cli_bases)
    manifest["warnings"] = outcome["warnings"]
    manifest["failures"] = outcome["failures"]
    manifest["status"] = outcome.get("status") or (
        "complete" if outcome["results"] and not outcome["failures"]
        else "partial" if outcome["results"] else "failed")
    ph_sources = outcome.get("ph_sources") or {
        s["sample_id"]: ph_source(s) for s in samples}

    rows = []
    for s in samples:
        row = outcome["results"].get(s["sample_id"])
        if row is None:
            continue
        rows.append({"sample": s["sample_id"],
                     "pH_source": ph_sources.get(s["sample_id"],
                                                 ph_source(s)),
                     **{m: row[m] for m in MINERALS}})
    manifest["results"] = rows

    csv_path = out_dir / "si_results.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["样品编号", "SI_Calcite", "SI_Dolomite",
                         "SI_Gypsum", "SI_Halite", "pH来源"])
        for r in rows:
            writer.writerow(
                [r["sample"]] + [f"{r[m]:.4f}" for m in MINERALS]
                + [PH_LABELS[r["pH_source"]]])
    manifest["produced"].append("si_results.csv")
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if rows else 3


if __name__ == "__main__":
    sys.exit(main())
