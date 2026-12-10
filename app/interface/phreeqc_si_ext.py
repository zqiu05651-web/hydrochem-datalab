"""饱和指数 SI（PHREEQC 扩展）的前端接入层。

扩展本体位于程序根目录 ``extensions/phreeqc_si/``（随包附带 USGS 官方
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
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import streamlit as st

EXTENSION_REL = Path("extensions") / "phreeqc_si"

#: 与扩展输入契约一致的列顺序（mg/L），同 academic_charts_ext.CSV_COLUMNS。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH"]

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
    源数据全精度（黄金 pqi 为 %.15g 全精度值）。缺失留空，前端不填数。
    """
    rows = []
    for p in profiles:
        mg = p.get("mg") or {}
        row: dict[str, Any] = {"Sample": p.get("sample_id", "")}
        for col in CSV_COLUMNS[1:]:
            val = mg.get(col)
            row[col] = "" if val is None else repr(float(val))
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

def run_si(app_home: Path, profiles: list[dict[str, Any]],
           temperature: float = 25.0, timeout: int = 600) -> dict[str, Any]:
    """调用扩展计算 SI。返回 {'ok', 'rows', 'provenance', 'failures',
    'warnings', 'files', 'log'}。任何失败如实返回，绝不伪造数值。"""
    state = detect_extension(app_home)
    result: dict[str, Any] = {"ok": False, "rows": [], "provenance": None,
                              "failures": [], "warnings": [], "files": {},
                              "log": ""}
    if state["status"] != "ready":
        result["failures"] = [{"sample": "(扩展)",
                               "error": f"扩展状态为 {state['status']}，未运行"}]
        return result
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
                                   "error": f"子进程启动失败：{exc}"}]
            return result
        result["log"] = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:]
        manifest_path = out_dir / "manifest.json"
        if not manifest_path.is_file():
            tail = (proc.stderr or proc.stdout or "").strip()[-500:]
            result["failures"] = [{"sample": "(扩展)",
                                   "error": f"扩展未生成清单（退出码 {proc.returncode}）：{tail}"}]
            return result
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        result["failures"] = manifest.get("failures", [])
        result["warnings"] = manifest.get("warnings", [])
        result["provenance"] = {
            "version": manifest.get("phreeqc_version", PHREEQC_VERSION),
            "database": manifest.get("database", "phreeqc.dat"),
            "temperature_c": manifest.get("temperature_c", temperature),
        }
        rows = []
        for item in manifest.get("results", []):
            row: dict[str, Any] = {"样品编号": item.get("sample", "")}
            for m in MINERALS:
                row[m] = item.get(m)
            row["标记"] = "；".join(si_flags(item))
            rows.append(row)
        result["rows"] = rows
        files: dict[str, bytes] = {}
        for name in ("si_results.csv", "phreeqc_input.pqi", "manifest.json"):
            f = out_dir / name
            if f.is_file():
                files[name] = f.read_bytes()
        result["files"] = files
        result["ok"] = bool(rows)
    return result


def provenance_line(prov: dict[str, Any] | None) -> str:
    """出处行：报告与页面共用同一表述。"""
    if not prov:
        return ""
    return (f"PHREEQC {prov.get('version', PHREEQC_VERSION)} · "
            f"{prov.get('database', 'phreeqc.dat')} · "
            f"温度 {prov.get('temperature_c', 25)} °C · pH 实测")


# ---------------------------------------------------------------- UI

def _measured_temps(profiles: list[dict[str, Any]]) -> set[float]:
    temps: set[float] = set()
    for p in profiles:
        val = (p.get("mg") or {}).get("TEMP")
        if val is not None:
            temps.add(float(val))
    return temps


def render_phreeqc_si_block(profiles: list[dict[str, Any]], *,
                            app_home: Path, state_key: str) -> None:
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
        temp_note = f"本批各样品实测水温一致（{default_temp:g} °C），已预填；如需可改。"
    elif temps:
        default_temp = 25.0
        temp_note = ("本批样品实测水温不一致，扩展按统一温度计算；"
                     "默认 25 °C 为假设值，请按研究口径设定。")
    else:
        default_temp = 25.0
        temp_note = "本批无实测水温，下方温度为假设值（默认 25 °C）。"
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
                run_store[state_key] = run_si(app_home, profiles,
                                              float(temperature))
        _csv_button("ready")
    result = run_store.get(state_key)
    if not result:
        return
    for warn in result.get("warnings", []):
        st.caption("⚠️ " + str(warn))
    for fail in result.get("failures", []):
        st.error(f"样品「{fail.get('sample')}」未算出：{fail.get('error')}")
    rows = result.get("rows", [])
    if rows:
        st.caption(provenance_line(result.get("provenance"))
                   + " · SI 为参考结果")
        st.dataframe(
            [{"样品编号": r["样品编号"],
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
