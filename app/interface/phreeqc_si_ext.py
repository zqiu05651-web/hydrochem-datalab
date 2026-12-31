"""饱和指数 SI（PHREEQC 扩展）的前端接入层。

扩展本体位于程序根目录 ``extensions/phreeqc_si/``（用户另行安装 USGS 官方
PHREEQC 3.8.6-17100 的 phreeqc.exe 与 phreeqc.dat，桥接脚本纯标准库，
无独立环境）。本模块只负责三件事：

1. 检测扩展状态（未放入 / 已放入但程序或数据库缺失 / 已就绪）；
2. 把结果页已核验的样品剖面（profiles，mg/L）导出为扩展输入 CSV
   （与学术图件扩展同一数据契约，但不做四舍五入——SI 计算要全精度）；
3. 已就绪时以子进程调用扩展的 run_si.py，展示 SI 表与异常标记，
   并把结果存入 session_state 供图文分析报告引用。

SI 为参考结果：只展示与导出，**不写入审计链**，不替代 CBE / QC。
扩展未就绪时仍提供 CSV 数据包下载，供用户手动运行 run_si.py。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import streamlit as st

from ph_origin import ph_label, ph_summary, profile_ph_source

from derived_binding import classify as _derived_classify, wrap_record as _derived_wrap

EXTENSION_REL = Path("extensions") / "phreeqc_si"

#: 与扩展输入契约一致的列顺序（mg/L），同 academic_charts_ext.CSV_COLUMNS。
# EC 已规范化为 µS/cm；来源标签列随 CSV 走（批 06），run_si 只读已知列。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH",
               "EC_unit", "TDS_source", "EC_source", "provenance_labels", "pH_source"]

MINERALS = ["Calcite", "Dolomite", "Gypsum", "Halite"]
MINERAL_LABELS = {"Calcite": "方解石", "Dolomite": "白云石",
                  "Gypsum": "石膏", "Halite": "岩盐"}

#: 异常标记阈值（经真机结果审核定版）：方解石 |SI|>1.5、白云石 |SI|>2、
#: 石膏或岩盐 SI>0 视为异常。
FLAG_CALCITE = 1.5
FLAG_DOLOMITE = 2.0

PHREEQC_VERSION = "3.8.6-17100"


# ---------------------------------------------------------------- 检测

def extension_dir(app_home: Path) -> Path:
    return Path(app_home) / EXTENSION_REL


def detect_extension(app_home: Path) -> dict[str, Any]:
    """返回 {'status': 'ready'|'exe_missing'|'absent', ...}。

    ready       : 目录、extension.json、run_si.py、bin/phreeqc.exe 与
                  database/phreeqc.dat 俱全；
    exe_missing : 扩展已放入，但程序本体或数据库缺失；
    absent      : 扩展目录不存在。
    """
    ext = extension_dir(app_home)
    info: dict[str, Any] = {"status": "absent", "dir": ext, "meta": None,
                            "exe": ext / "bin" / "phreeqc.exe",
                            "database": ext / "database" / "phreeqc.dat"}
    if not ext.is_dir():
        return info
    meta_path = ext / "extension.json"
    if meta_path.is_file():
        try:
            info["meta"] = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            info["meta"] = None
    if (info["exe"].is_file() and info["database"].is_file()
            and (ext / "run_si.py").is_file()):
        info["status"] = "ready"
    else:
        info["status"] = "exe_missing"
    return info


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def si_extension_identity(app_home: Path) -> dict[str, Any]:
    """R04：SI 扩展身份（桥接版本 + 脚本/引擎/数据库哈希）。

    纳入派生 options：桥接、引擎或数据库任一变化，旧 SI 结果即标
    历史、停止作为当前结果展示/纳入报告，须按新扩展重新计算。
    文件缺失时哈希为 None，与完整扩展身份不一致（同样失效）。
    """
    ext = extension_dir(app_home)
    meta = {}
    meta_path = ext / "extension.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    def _hash(rel: str):
        p = ext / rel
        return _sha256_file(p) if p.is_file() else None

    return {
        "bridge_version": meta.get("version"),
        "phreeqc_version": PHREEQC_VERSION,
        "run_si_sha256": _hash("run_si.py"),
        "engine_sha256": _hash("bin/phreeqc.exe"),
        "database_sha256": _hash("database/phreeqc.dat"),
    }


def si_current_options(app_home: Path, temperature: float) -> dict[str, Any]:
    return {"temperature_c": float(temperature),
            "extension": si_extension_identity(app_home)}


def status_label(status: str) -> str:
    """检测状态 → 侧边栏「扩展功能」区的状态文案（与本页提示口径一致）。"""
    return {
        "ready": "🟢 已就绪",
        "exe_missing": "🟡 未就绪（扩展已放入，程序本体不完整）",
        "absent": "⚪ 未就绪（未检测到扩展）",
    }.get(status, "⚪ 未就绪")


# ---------------------------------------------------------------- CSV

def profiles_to_rows(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """profiles（extract_sample_profiles 的 mg/L 剖面）→ CSV 行。

    与学术图件扩展不同，这里**不做 round(,4)**：PHREEQC 输入须保持
    源数据全精度。缺失留空，前端不填数。
    profiles 的 mg 恒为规范化离子基准 mg/L（报告基准已在单位阶段
    换算并审计），CSV 因此按离子基准声明；run_si 以显式 as 声明写入
    （N(5) as NO3、S(6) as SO4、Alkalinity as HCO3，修复批 14），
    不手工换算后裸写。
    """
    rows = []
    for p in profiles:
        mg = p.get("mg") or {}
        row: dict[str, Any] = {"Sample": p.get("sample_id", "")}
        for col in CSV_COLUMNS[1:14]:
            val = mg.get(col)
            row[col] = "" if val is None else repr(float(val))
        row["pH_source"] = profile_ph_source(p)
        row["EC_unit"] = "µS/cm" if row.get("EC") != "" else ""
        row["TDS_source"] = p.get("tds_source") or ""
        row["EC_source"] = p.get("ec_source") or ""
        row["provenance_labels"] = "；".join(p.get("provenance_labels") or [])
        rows.append(row)
    return rows


def samples_csv_bytes(profiles: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(profiles_to_rows(profiles))
    return buf.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------- 异常标记

def si_flags(row: dict[str, Any]) -> list[str]:
    """按审核定版阈值给一行 SI 结果打异常标记（无异常返回空列表）。"""
    flags: list[str] = []
    calcite = row.get("Calcite")
    dolomite = row.get("Dolomite")
    gypsum = row.get("Gypsum")
    halite = row.get("Halite")
    if calcite is not None and abs(float(calcite)) > FLAG_CALCITE:
        flags.append(f"方解石 |SI|>{FLAG_CALCITE}")
    if dolomite is not None and abs(float(dolomite)) > FLAG_DOLOMITE:
        flags.append(f"白云石 |SI|>{FLAG_DOLOMITE}")
    if gypsum is not None and float(gypsum) > 0:
        flags.append("石膏 SI>0")
    if halite is not None and float(halite) > 0:
        flags.append("岩盐 SI>0")
    return flags


# ---------------------------------------------------------------- 运行

_ABS_PATH_RE = re.compile(
    r"(?:\\\\[^\s\"'<>]+|[A-Za-z]:\\[^\s\"'<>]+"
    r"|/(?:home|Users|tmp|var|opt|mnt|root|private|etc)/[^\s\"'<>]*)")


def _sanitize_text(text: Any) -> str:
    """R09：SI 错误/日志/清单只留文件名，不带临时/绝对路径。"""
    return _ABS_PATH_RE.sub(
        lambda m: Path(m.group(0).replace(chr(92), "/")).name
        or "(路径已脱敏)", str(text or ""))


def _scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _sanitize_text(obj)
    if isinstance(obj, dict):
        return {k: _scrub_obj(v) for k, v in obj.items()
                if k != "traceback"}
    if isinstance(obj, list):
        return [_scrub_obj(v) for v in obj]
    return obj


def _is_external_link(path: Path, out_dir: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        return path.resolve().parent != out_dir.resolve()
    except Exception:
        return True



def run_si(app_home: Path, profiles: list[dict[str, Any]],
           temperature: float = 25.0, timeout: int = 600) -> dict[str, Any]:
    """调用扩展计算 SI。返回 {'ok', 'status', 'rows', 'provenance',
    'failures', 'warnings', 'files', 'log'}；status 三态 complete/
    partial/failed，ok=有可用行。

    R09 产物真实性：查退出码、produced 清单、pqi/CSV 齐全、CSV 与
    结果行一致、结果行须为输入样品且数值须为有限数（字符串/布尔/
    非字典行转 failures 不抛异常）；failed 时 files 清空。清单去
    traceback，错误/日志绝对路径换文件名。
    """
    state = detect_extension(app_home)
    result: dict[str, Any] = {"ok": False, "status": "failed", "rows": [],
                              "provenance": None,
                              "failures": [], "warnings": [], "files": {},
                              "log": ""}
    if state["status"] != "ready":
        result["failures"] = [{"sample": "(扩展)",
                               "error": f"扩展状态为 {state['status']}，未运行"}]
        return result
    input_ids = [str(p.get("sample_id", "")) for p in profiles]
    expected_ph = {str(p["sample_id"]): profile_ph_source(p) for p in profiles}
    ext = state["dir"]
    with tempfile.TemporaryDirectory(prefix="hydrochem_si_") as td:
        work = Path(td)
        csv_path = work / "samples.csv"
        csv_path.write_bytes(samples_csv_bytes(profiles))
        out_dir = work / "out"
        cmd = [sys.executable, str(ext / "run_si.py"),
               "--input", str(csv_path), "--out", str(out_dir),
               "--temp", repr(float(temperature))]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout, cwd=str(ext))
        except subprocess.TimeoutExpired:
            result["failures"] = [{"sample": "(扩展)",
                                   "error": f"计算超时（>{timeout} 秒）"}]
            return result
        except Exception as exc:
            result["failures"] = [{"sample": "(扩展)",
                                   "error": _sanitize_text(
                                       f"子进程启动失败：{exc}")}]
            return result
        result["log"] = _sanitize_text(
            (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:])
        manifest_path = out_dir / "manifest.json"
        if not manifest_path.is_file() or _is_external_link(
                manifest_path, out_dir):
            tail = _sanitize_text(
                (proc.stderr or proc.stdout or "").strip()[-500:])
            result["failures"] = [{"sample": "(扩展)",
                                   "error": f"扩展未生成清单（退出码 "
                                            f"{proc.returncode}）：{tail}"}]
            return result
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            result["failures"] = [{"sample": "(扩展)",
                                   "error": _sanitize_text(
                                       f"扩展清单 JSON 损坏，未采信任何结果：{exc}")}]
            return result
        if not isinstance(manifest, dict) \
                or not isinstance(manifest.get("results"), list) \
                or not isinstance(manifest.get("failures", []), list) \
                or not isinstance(manifest.get("warnings", []), list):
            result["failures"] = [{"sample": "(扩展)",
                                   "error": "扩展清单结构不符（results/failures/"
                                            "warnings 须为列表），未采信任何结果"}]
            return result
        manifest = _scrub_obj(manifest)
        failures = [f if isinstance(f, dict) else
                    {"sample": "(扩展)", "error": str(f)}
                    for f in manifest.get("failures", [])]
        result["warnings"] = [str(w) for w in manifest.get("warnings", [])]
        result["provenance"] = {
            "version": manifest.get("phreeqc_version", PHREEQC_VERSION),
            "database": manifest.get("database", "phreeqc.dat"),
            "temperature_c": manifest.get("temperature_c", temperature),
            "reporting_bases": manifest.get("reporting_bases"),
            "phreeqc_element_conversion":
                manifest.get("phreeqc_element_conversion"),
        }
        rows = []
        seen: set[str] = set()
        for item in manifest.get("results", []):
            if not isinstance(item, dict):
                failures.append({"sample": "(扩展)",
                                 "error": f"结果行不符（须为字典）：{item!r}"})
                continue
            sid = item.get("sample")
            if not isinstance(sid, str) or not sid:
                failures.append({"sample": "(扩展)",
                                 "error": f"结果行样品编号不符：{sid!r}"})
                continue
            if sid not in input_ids:
                failures.append({"sample": sid,
                                 "error": "结果行样品未在输入中，拒绝采信"})
                continue
            if sid in seen:
                failures.append({"sample": sid,
                                 "error": "结果行样品重复，拒绝采信"})
                continue
            bad = [m for m in MINERALS
                   if isinstance(item.get(m), bool)
                   or not isinstance(item.get(m), (int, float))
                   or not math.isfinite(float(item[m]))
                   or float(item[m]) == -999.999]
            if bad:
                failures.append({
                    "sample": sid,
                    "error": "SI 结果数值不符（须为有限数，字符串/哨兵拒绝）："
                             + "、".join(bad)})
                continue
            if item.get("pH_source") != expected_ph[sid]:
                failures.append({"sample": sid, "error": "pH 来源与当前输入不一致，拒绝该行，请检查 SI 扩展版本"})
                continue
            seen.add(sid)
            row: dict[str, Any] = {"样品编号": sid}
            for m in MINERALS:
                row[m] = float(item[m])
            row["pH_source"] = item["pH_source"]
            flags = si_flags(item)
            if row["pH_source"] == "assumed_default":
                flags.append("缺pH：默认假设pH=7（非实测）")
            row["标记"] = "；".join(flags)
            rows.append(row)
        # 输入样品完整性：既无结果行也无失败说明的样品不得静默消失。
        failed_ids = {str(f.get("sample")) for f in failures}
        for sid in input_ids:
            if sid not in seen and sid not in failed_ids:
                failures.append({"sample": sid,
                                 "error": "输入样品无结果行且清单未说明失败"})
        result["rows"] = rows
        result["provenance"]["ph_summary"] = ph_summary(rows)
        result["provenance"]["ph_assumed_samples"] = [
            r["样品编号"] for r in rows
            if r.get("pH_source") == "assumed_default"]
        # produced 清单 + pqi/CSV 齐全 + 未声明文件/符号链接拒绝。
        files: dict[str, bytes] = {}
        declared = manifest.get("produced")
        if not isinstance(declared, list):
            failures.append({"sample": "(扩展)",
                             "error": "清单 produced 缺失或须为列表"})
            declared = []
        declared_names: set[str] = set()
        duplicate_names: set[str] = set()
        for name in declared:
            if not isinstance(name, str) or Path(name).name != name:
                failures.append({"sample": "(扩展)",
                                 "error": f"产物文件名不符：{name!r}"})
                continue
            if name in declared_names:
                duplicate_names.add(name)
                failures.append({"sample": "(扩展)",
                                 "error": f"产物重复声明：{name}"})
                continue
            declared_names.add(name)
            if name not in ("si_results.csv", "phreeqc_input.pqi"):
                failures.append({"sample": "(扩展)",
                                 "error": f"未请求产物拒绝：{name}"})
        # R09：只有清单明确声明（且未重复声明）的必备产物才读入
        # 下载；未声明的 si_results.csv/pqi 即使存在也不得夹带。
        for name in ("phreeqc_input.pqi", "si_results.csv"):
            if name not in declared_names:
                failures.append({"sample": "(扩展)",
                                 "error": f"清单 produced 未声明必备产物：{name}"})
                continue
            if name in duplicate_names:
                continue
            f = out_dir / name
            if not f.is_file() or not f.stat().st_size:
                failures.append({"sample": "(扩展)",
                                 "error": f"清单声明产物缺失或为空：{name}"})
            elif _is_external_link(f, out_dir):
                failures.append({"sample": "(扩展)",
                                 "error": f"产物为符号链接或指向外部，拒绝：{name}"})
            else:
                files[name] = f.read_bytes()
        if out_dir.is_dir():
            for extra in sorted(out_dir.iterdir()):
                if extra.name not in declared_names | {"manifest.json"} \
                        and extra.name not in ("phreeqc_input.pqi",
                                               "si_results.csv"):
                    failures.append({"sample": "(扩展)",
                                     "error": "未请求/未声明文件拒绝："
                                              + _sanitize_text(extra.name)})
        # pqi 内容与 CSV-结果行一致性。
        if "phreeqc_input.pqi" in files \
                and b"SOLUTION" not in files["phreeqc_input.pqi"]:
            failures.append({"sample": "(扩展)",
                             "error": "phreeqc_input.pqi 内容不符（无 SOLUTION）"})
            files.pop("phreeqc_input.pqi", None)
        if "si_results.csv" in files:
            # R09：CSV 与结果行不一致/无法解析时该 CSV 不进 partial
            # 下载（pqi 同理，见上 SOLUTION 核验）。
            csv_ok = True
            try:
                text = files["si_results.csv"].decode("utf-8-sig")
                reader = csv.DictReader(io.StringIO(text))
                required_cols = {"样品编号", "pH来源"} | {f"SI_{m}" for m in MINERALS}
                if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
                    raise ValueError("SI 结果表存在重复列")
                if not required_cols.issubset(set(reader.fieldnames or [])):
                    raise ValueError(
                        f"缺列 {sorted(required_cols - set(reader.fieldnames or []))}")
                parsed = [r for r in reader
                          if any((v or "").strip() for v in r.values()
                                 if v is not None)]
                csv_ids = [(r.get("样品编号") or "").strip() for r in parsed]
                if csv_ids != [r["样品编号"] for r in rows]:
                    csv_ok = False
                    failures.append({"sample": "(扩展)",
                                     "error": "CSV（si_results.csv）样品行与结果行不一致，拒绝下载该 CSV"})
                else:
                    for rec, row in zip(parsed, rows):
                        if rec["pH来源"] != ph_label(row["pH_source"]):
                            raise ValueError("SI 结果表 pH 来源与已核验结果行不一致")
                        for m in MINERALS:
                            val = float(rec.get(f"SI_{m}"))
                            if not math.isfinite(val) \
                                    or abs(val - row[m]) > 0.00006:
                                csv_ok = False
                                failures.append({
                                    "sample": row["样品编号"],
                                    "error": f"CSV（si_results.csv）与结果行不一致：{m}，拒绝下载该 CSV"})
                                break
            except Exception as exc:
                csv_ok = False
                failures.append({"sample": "(扩展)",
                                 "error": _sanitize_text(
                                     f"CSV（si_results.csv）解析不符，拒绝下载该 CSV：{exc}")})
            if not csv_ok:
                files.pop("si_results.csv", None)
        if proc.returncode != 0:
            failures.append({"sample": "(扩展)",
                             "error": f"扩展退出码 {proc.returncode}，"
                                      "结果仅按部分结果处理"})
        claimed = manifest.get("status")
        if claimed not in ("complete", "partial", "failed", None):
            failures.append({"sample": "(扩展)",
                             "error": f"清单状态不符：{claimed!r}"})
        result["failures"] = failures
        if not rows:
            result["status"] = "failed"
            result["files"] = {}
        elif failures or claimed == "partial":
            result["status"] = "partial"
            files["manifest.json"] = json.dumps(
                manifest, ensure_ascii=False, indent=2).encode("utf-8")
            result["files"] = files
        elif claimed in ("complete", None):
            result["status"] = "complete"
            files["manifest.json"] = json.dumps(
                manifest, ensure_ascii=False, indent=2).encode("utf-8")
            result["files"] = files
        else:
            result["status"] = "partial"
            files["manifest.json"] = json.dumps(
                manifest, ensure_ascii=False, indent=2).encode("utf-8")
            result["files"] = files
        result["ok"] = bool(rows)
    return result


def provenance_line(prov: dict[str, Any] | None) -> str:
    """出处行：报告与页面共用同一表述。"""
    if not prov:
        return ""
    ph_text = prov.get("ph_summary") or "pH 来源未核实"
    return (f"PHREEQC {prov.get('version', PHREEQC_VERSION)} · "
            f"{prov.get('database', 'phreeqc.dat')} · "
            f"温度 {prov.get('temperature_c', 25)} °C · {ph_text}")


# ---------------------------------------------------------------- UI

def _measured_temps(profiles: list[dict[str, Any]]) -> set[float]:
    temps: set[float] = set()
    for p in profiles:
        val = (p.get("mg") or {}).get("TEMP")
        if val is not None:
            temps.add(float(val))
    return temps


def render_phreeqc_si_block(profiles: list[dict[str, Any]], *,
                            app_home: Path, state_key: str,
                            binding: dict | None = None) -> None:
    """结果页「饱和指数 SI（PHREEQC 扩展）」区块。三种状态都有真实内容。"""
    st.subheader("🧪 饱和指数 SI（PHREEQC 扩展）")
    st.caption("方解石 / 白云石 / 石膏 / 岩盐饱和指数由可插拔扩展调用 USGS "
               "PHREEQC 计算；SI 为参考结果，仅展示与导出，不进入审计链，"
               "数据与页内图件同源（当前批次已核验结果）。")
    state = detect_extension(app_home)
    csv_data = samples_csv_bytes(profiles)

    def _csv_button(key_suffix: str) -> None:
        st.download_button(
            "⬇️ 下载 SI 计算数据包 (CSV)",
            data=csv_data,
            file_name="phreeqc_si_samples.csv",
            mime="text/csv",
            key=f"si_csv:{state_key}:{key_suffix}",
        )

    if state["status"] == "absent":
        st.info("未检测到 PHREEQC 扩展（程序目录下无 extensions/phreeqc_si）。"
                "可先下载数据包手动计算，或将扩展放入程序目录后刷新本页。")
        _csv_button("absent")
        return
    if state["status"] == "exe_missing":
        st.warning("PHREEQC 扩展已放入，但程序本体不完整"
                   "（需 extensions\\phreeqc_si\\bin\\phreeqc.exe 与 "
                   "database\\phreeqc.dat 俱全）。请核对扩展包内容后刷新本页。")
        _csv_button("exe_missing")
        return

    meta = state.get("meta") or {}
    st.success(f"扩展已就绪：{meta.get('display_name', 'phreeqc_si')} "
               f"v{meta.get('version', '?')}（PHREEQC {PHREEQC_VERSION}）")

    temps = _measured_temps(profiles)
    if len(temps) == 1:
        default_temp = next(iter(temps))
        temp_note = f"本批已提供的水温值一致（{default_temp:g} °C），已预填；如需可改。"
    elif temps:
        default_temp = 25.0
        temp_note = ("本批输入水温不一致，扩展按统一温度计算；"
                     "默认 25 °C 为假设值，请按研究口径设定。")
    else:
        default_temp = 25.0
        temp_note = "本批未提供水温，下方温度为假设值（默认 25 °C）。"
    col_temp, col_run = st.columns([1, 1])
    with col_temp:
        temperature = st.number_input(
            "计算温度 (°C)", min_value=0.0, max_value=100.0,
            value=float(default_temp), step=0.5,
            key=f"si_temp:{state_key}")
        st.caption(temp_note)
    run_store = st.session_state.setdefault("phreeqc_si_runs", {})
    with col_run:
        st.write("")
        if st.button("🧪 计算饱和指数 SI", type="primary",
                     key=f"si_run:{state_key}"):
            with st.spinner("正在调用 PHREEQC 计算饱和指数…"):
                run_store[state_key] = _derived_wrap(
                    run_si(app_home, profiles, float(temperature)), binding,
                    si_current_options(app_home, float(temperature)))
        _csv_button("ready")
    result = run_store.get(state_key)
    if not result:
        return
    # 批 08：绑定/温度选项不一致的旧 SI 标历史，停止展示与下载。
    _is_current, _changed = _derived_classify(
        result.get('binding'), binding, 'si',
        record_options=result.get('options'),
        current_options=si_current_options(app_home, float(temperature)))
    if not _is_current:
        st.warning('已有 SI 结果已成为历史（' + '、'.join(_changed)
                   + '已变化；原件保留），不再作为当前结果展示或下载，'
                   '请按当前输入与温度重新计算。')
        return
    for warn in result.get("warnings", []):
        st.caption("⚠️ " + str(warn))
    for fail in result.get("failures", []):
        st.error(f"样品「{fail.get('sample')}」未算出：{fail.get('error')}")
    rows = result.get("rows", [])
    if rows:
        st.caption(provenance_line(result.get("provenance"))
                   + " · SI 为参考结果"
                   + (" · 部分样品失败（见上），本表为部分结果"
                      if result.get("status") == "partial" else ""))
        st.dataframe(
            [{"样品编号": r["样品编号"],
              "pH来源": ph_label(r.get("pH_source")),
              "方解石 SI": r.get("Calcite"),
              "白云石 SI": r.get("Dolomite"),
              "石膏 SI": r.get("Gypsum"),
              "岩盐 SI": r.get("Halite"),
              "异常标记": r.get("标记") or ""}
             for r in rows],
            hide_index=True, width="stretch")
        flagged = [r for r in rows if r.get("标记")]
        if flagged:
            st.warning(f"{len(flagged)} 个样品有异常标记（阈值：方解石 "
                       f"|SI|>{FLAG_CALCITE}、白云石 |SI|>{FLAG_DOLOMITE}、"
                       "石膏/岩盐 SI>0），请结合原始数据复核；"
                       "标记只提示、不改数。")
        files = result.get("files", {})
        if "si_results.csv" in files:
            st.download_button(
                "⬇️ 下载 SI 结果 (CSV)",
                data=files["si_results.csv"],
                file_name="si_results.csv",
                mime="text/csv",
                key=f"si_dl:{state_key}:si_results.csv")
    elif not result.get("failures"):
        st.error("扩展运行结束但没有结果，详情见下方日志。")
    if result.get("log"):
        with st.expander("扩展运行日志"):
            st.code(result["log"], language=None)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(0)
