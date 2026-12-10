"""PHREEQC 饱和指数（SI）扩展桥接脚本（纯标准库）。

职责：
1. 读入样品 CSV（与学术图件扩展同一 mg/L 已核验剖面契约：
   Sample, Na, K, Ca, Mg, Cl, SO4, HCO3, CO3, NO3, F, TDS, EC, pH）；
2. 生成 PHREEQC 输入 phreeqc_input.pqi（格式与人工核验过的黄金文件一致：
   TITLE×5 + SELECTED_OUTPUT 1 + 逐样品 SOLUTION 块；元素映射
   NO3→N(5)、SO4→S(6)、HCO3→Alkalinity as HCO3；缺失离子整行省略，
   实测 0（如 K=0）照抄 0）；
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
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PHREEQC_VERSION = "3.8.6-17100"
DATABASE_NAME = "phreeqc.dat"
MINERALS = ["Calcite", "Dolomite", "Gypsum", "Halite"]

#: 与 academic_charts/charts.py 相同的输入列契约（mg/L）。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH"]

#: SOLUTION 块内的元素行顺序（与黄金 pqi 一致）：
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
    """读样品 CSV → [{'sample_id': str, 'values': {列: float|None}}]。"""
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        samples = []
        for row in reader:
            sid = (row.get("Sample") or "").strip()
            if not sid:
                continue
            samples.append({
                "sample_id": sid,
                "values": {c: _cell(row, c) for c in CSV_COLUMNS[1:]},
            })
    return samples


def _field(keyword: str, value: str) -> str:
    """SOLUTION 块字段行：4 空格缩进，关键字左对齐宽 11，值自第 15 列起。"""
    return f"    {keyword:<11}{value}"


def build_pqi(samples: list[dict], temperature: float = 25.0) -> str:
    """生成与黄金文件同格式的 PHREEQC 输入文本。"""
    temp_s = fmt_num(temperature)
    lines = [
        f"TITLE  Groundwater samples ({len(samples)} samples): saturation indices for",
        "TITLE  Calcite, Dolomite, Gypsum, Halite",
        f"TITLE  temp = {temp_s} C (assumed; temperature not reported in the source table)",
        "TITLE  pH = measured value; pe = 4; Alkalinity = measured HCO3- (as HCO3)",
        "TITLE  units mg/L; elements: F, Cl, N(5), Na, K, Mg, Ca, S(6)",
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
        lines.append(_field("pe", "4"))
        lines.append(_field("units", "mg/L"))
        for col, label, is_alk in _ELEMENT_LINES:
            val = v.get(col)
            if val is None:
                continue  # 缺失离子整行省略，不填 0 冒充实测
            if is_alk:
                lines.append(_field(label, f"{fmt_num(val)} as HCO3"))
            else:
                lines.append(_field(label, fmt_num(val)))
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
                row[mineral] = float(token)
            except ValueError:
                pass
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


def compute_si(samples: list[dict], temperature: float, exe: Path,
               database: Path, work_root: Path) -> dict:
    """整批运行 + 缺失样品逐个隔离重跑。返回结果字典（见 manifest 结构）。"""
    warnings: list[str] = []
    for s in samples:
        if s["values"].get("pH") is None:
            warnings.append(f"样品 {s['sample_id']} 缺 pH，未写入 pqi（PHREEQC 以默认 pH 计算，结果仅供参考）")
        if s["values"].get("CO3") is not None:
            warnings.append(f"样品 {s['sample_id']} 含 CO3，本扩展碱度以 HCO3 计，CO3 未单独纳入")
    results: dict[str, dict[str, float]] = {}
    failures: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="phreeqc_batch_",
                                     dir=str(work_root)) as td:
        parsed = _run_phreeqc(exe, database, build_pqi(samples, temperature),
                              Path(td))
    for idx, s in enumerate(samples, start=1):
        if idx in parsed and all(m in parsed[idx] for m in MINERALS):
            results[s["sample_id"]] = parsed[idx]

    missing = [s for s in samples if s["sample_id"] not in results]
    for s in missing:
        try:
            with tempfile.TemporaryDirectory(prefix="phreeqc_one_",
                                             dir=str(work_root)) as td:
                parsed = _run_phreeqc(
                    exe, database, build_pqi([s], temperature), Path(td))
            row = parsed.get(1)
            if row and all(m in row for m in MINERALS):
                results[s["sample_id"]] = row
            else:
                failures.append({"sample": s["sample_id"],
                                 "error": "单独重跑仍未得到完整 SI 结果"})
        except Exception as exc:  # 单个样品失败如实记录，不拖垮整批
            failures.append({"sample": s["sample_id"], "error": str(exc)})
    return {"results": results, "failures": failures, "warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PHREEQC 饱和指数计算（HydroChem 扩展）")
    ap.add_argument("--input", required=True, help="样品 CSV（mg/L 已核验剖面）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--temp", type=float, default=25.0, help="计算温度 °C（默认 25）")
    ap.add_argument("--exe", default=None, help="phreeqc 可执行文件路径（默认随包 bin/phreeqc.exe）")
    ap.add_argument("--database", default=None, help="数据库路径（默认随包 database/phreeqc.dat）")
    args = ap.parse_args(argv)

    ext_dir = Path(__file__).resolve().parent
    exe = Path(args.exe) if args.exe else ext_dir / "bin" / "phreeqc.exe"
    database = (Path(args.database) if args.database
                else ext_dir / "database" / DATABASE_NAME)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict = {
        "extension": "phreeqc_si",
        "phreeqc_version": PHREEQC_VERSION,
        "database": DATABASE_NAME,
        "database_sha256": (hashlib.sha256(database.read_bytes()).hexdigest()
                            if database.is_file() else None),
        "temperature_c": args.temp,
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
    pqi_text = build_pqi(samples, args.temp)
    (out_dir / "phreeqc_input.pqi").write_text(pqi_text, encoding="utf-8")
    manifest["produced"].append("phreeqc_input.pqi")

    outcome = compute_si(samples, args.temp, exe, database, out_dir)
    manifest["warnings"] = outcome["warnings"]
    manifest["failures"] = outcome["failures"]

    rows = []
    for s in samples:
        row = outcome["results"].get(s["sample_id"])
        if row is None:
            continue
        rows.append({"sample": s["sample_id"],
                     **{m: row[m] for m in MINERALS}})
    manifest["results"] = rows

    csv_path = out_dir / "si_results.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["样品编号", "SI_Calcite", "SI_Dolomite",
                         "SI_Gypsum", "SI_Halite"])
        for r in rows:
            writer.writerow([r["sample"]] + [f"{r[m]:.4f}" for m in MINERALS])
    manifest["produced"].append("si_results.csv")
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if rows else 3


if __name__ == "__main__":
    sys.exit(main())
