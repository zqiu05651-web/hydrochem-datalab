"""学术图件（论文用）扩展的前端接入层。

扩展本体位于程序根目录 ``extensions/academic_charts/``（WQChartPy 渲染器，
独立 .venv，不属于主程序锁定依赖）。本模块只负责三件事：

1. 检测扩展状态（未放入 / 已放入未安装 / 已就绪）；
2. 把结果页已核验的样品剖面（profiles，mg/L）导出为扩展输入 CSV；
3. 已就绪时以子进程调用扩展 venv 的 charts.py，并把产物以
   st.download_button 逐个提供下载；失败如实展示，不伪造结果。

扩展未就绪时仍提供 CSV 数据包下载，供用户手动运行 charts.py。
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

EXTENSION_REL = Path("extensions") / "academic_charts"

#: 与 charts.py 输入契约一致的列顺序（mg/L）。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH"]

CHART_LABELS = {
    "piper": "Piper 三线图",
    "gibbs": "Gibbs 图",
    "durov": "Durov 图",
    "schoeller": "Schoeller 图",
    "stiff": "Stiff 图（逐样品）",
}
DEFAULT_CHARTS = ["piper", "gibbs"]

_MIME = {".pdf": "application/pdf", ".svg": "image/svg+xml",
         ".png": "image/png", ".csv": "text/csv", ".json": "application/json"}


# ---------------------------------------------------------------- 检测

def extension_dir(app_home: Path) -> Path:
    return Path(app_home) / EXTENSION_REL


def venv_python(ext_dir: Path) -> Path | None:
    """扩展独立 venv 的解释器（Windows / POSIX 两种布局）。"""
    for cand in (ext_dir / ".venv" / "Scripts" / "python.exe",
                 ext_dir / ".venv" / "bin" / "python"):
        if cand.is_file():
            return cand
    return None


def detect_extension(app_home: Path) -> dict[str, Any]:
    """返回 {'status': 'ready'|'venv_missing'|'absent', ...}。

    ready        : 目录、extension.json、charts.py 与 .venv 解释器俱全；
    venv_missing : 扩展已放入，但 .venv 尚未建立（未运行 setup.bat）；
    absent       : 扩展目录不存在。
    """
    ext = extension_dir(app_home)
    info: dict[str, Any] = {"status": "absent", "dir": ext, "python": None,
                            "meta": None}
    if not ext.is_dir():
        return info
    meta_path = ext / "extension.json"
    if meta_path.is_file():
        try:
            info["meta"] = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            info["meta"] = None
    py = venv_python(ext)
    info["python"] = py
    if py is not None and (ext / "charts.py").is_file():
        info["status"] = "ready"
    else:
        info["status"] = "venv_missing"
    return info


def status_label(status: str) -> str:
    """检测状态 → 侧边栏「扩展功能」区的状态文案（与本页提示口径一致）。"""
    return {
        "ready": "🟢 已就绪",
        "venv_missing": "🟡 未就绪（扩展已放入，尚未安装 .venv）",
        "absent": "⚪ 未就绪（未检测到扩展）",
    }.get(status, "⚪ 未就绪")


# ---------------------------------------------------------------- CSV

def profiles_to_rows(profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """profiles（extract_sample_profiles 的 mg/L 剖面）→ CSV 行。

    数值取 profile['mg'] 的实测/换算 mg/L；缺失留空，由 charts.py
    按其契约处理（补 0 / 估算并警告），前端不擅自填数。
    """
    rows = []
    for p in profiles:
        mg = p.get("mg") or {}
        row: dict[str, Any] = {"Sample": p.get("sample_id", "")}
        for col in CSV_COLUMNS[1:]:
            val = mg.get(col)
            row[col] = "" if val is None else round(float(val), 4)
        rows.append(row)
    return rows


def samples_csv_bytes(profiles: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(profiles_to_rows(profiles))
    # utf-8-sig：Excel 直接打开不乱码，pandas 读取亦兼容。
    return buf.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------- 运行

def run_charts(app_home: Path, profiles: list[dict[str, Any]],
               charts: list[str], timeout: int = 600) -> dict[str, Any]:
    """调用扩展渲染图件。返回 {'ok', 'files': {name: bytes},
    'failures': [...], 'warnings': [...], 'log': str}。

    任何失败都如实进入返回值，绝不伪造产物文件。
    """
    state = detect_extension(app_home)
    if state["status"] != "ready":
        return {"ok": False, "files": {}, "failures":
                [{"chart": "(扩展)", "error": f"扩展状态为 {state['status']}，未运行"}],
                "warnings": [], "log": ""}
    ext = state["dir"]
    result: dict[str, Any] = {"ok": False, "files": {}, "failures": [],
                              "warnings": [], "log": ""}
    with tempfile.TemporaryDirectory(prefix="hydrochem_charts_") as td:
        work = Path(td)
        csv_path = work / "samples.csv"
        csv_path.write_bytes(samples_csv_bytes(profiles))
        out_dir = work / "out"
        cmd = [str(state["python"]), str(ext / "charts.py"),
               "--input", str(csv_path), "--out", str(out_dir),
               "--charts", ",".join(charts)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout, cwd=str(ext))
        except subprocess.TimeoutExpired:
            result["failures"] = [{"chart": "(扩展)", "error": f"渲染超时（>{timeout} 秒）"}]
            return result
        except Exception as exc:
            result["failures"] = [{"chart": "(扩展)", "error": f"子进程启动失败：{exc}"}]
            return result
        result["log"] = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:]
        manifest_path = out_dir / "manifest.json"
        if not manifest_path.is_file():
            tail = (proc.stderr or proc.stdout or "").strip()[-500:]
            result["failures"] = [{"chart": "(扩展)",
                                    "error": f"扩展未生成清单（退出码 {proc.returncode}）：{tail}"}]
            return result
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        result["failures"] = manifest.get("failures", [])
        result["warnings"] = manifest.get("warnings", [])
        files: dict[str, bytes] = {}
        for item in manifest.get("produced", []):
            f = out_dir / item["file"]
            if f.is_file():
                files[item["file"]] = f.read_bytes()
        meq = out_dir / "meq_percent.csv"
        if meq.is_file():
            files["meq_percent.csv"] = meq.read_bytes()
        files["manifest.json"] = manifest_path.read_bytes()
        result["files"] = files
        result["ok"] = bool(files) and proc.returncode == 0
    return result


# ---------------------------------------------------------------- UI

def render_academic_charts_block(profiles: list[dict[str, Any]], *,
                                 app_home: Path, state_key: str) -> None:
    """结果页「学术图件（论文用）」区块。三种扩展状态都有真实可用内容。"""
    st.subheader("🎓 学术图件（论文用 · WQChartPy 扩展）")
    st.caption("期刊级图件由可插拔扩展 WQChartPy 渲染（PDF / SVG / 300 dpi PNG）；"
               "页内手绘 SVG 仍供屏幕浏览，两者数据同源（当前批次已核验结果）。")
    state = detect_extension(app_home)
    csv_data = samples_csv_bytes(profiles)

    def _csv_button(key_suffix: str) -> None:
        st.download_button(
            "⬇️ 下载图件数据包 (CSV)",
            data=csv_data,
            file_name="academic_charts_samples.csv",
            mime="text/csv",
            key=f"ac_csv:{state_key}:{key_suffix}",
        )

    if state["status"] == "absent":
        st.info("未检测到学术图件扩展（程序目录下无 extensions/academic_charts）。"
                "可先下载数据包，之后放入扩展并运行其 setup.bat 再回来导出图件。")
        _csv_button("absent")
        return
    if state["status"] == "venv_missing":
        st.warning("学术图件扩展已放入，但尚未安装（未找到扩展的 .venv）。"
                   "请双击 extensions\\academic_charts\\setup.bat 完成一次性安装"
                   "（在本目录内建独立环境，不改动主程序依赖），然后刷新本页。")
        _csv_button("venv_missing")
        return

    meta = state.get("meta") or {}
    st.success(f"扩展已就绪：{meta.get('display_name', 'academic_charts')}"
               f" v{meta.get('version', '?')}（WQChartPy 渲染）")
    chosen = st.multiselect(
        "选择要导出的图种",
        list(CHART_LABELS),
        default=[c for c in DEFAULT_CHARTS if c in CHART_LABELS],
        format_func=lambda c: CHART_LABELS[c],
        key=f"ac_charts:{state_key}",
    )
    col_run, col_csv = st.columns([1, 1])
    with col_csv:
        _csv_button("ready")
    run_store = st.session_state.setdefault("academic_charts_runs", {})
    with col_run:
        if st.button("🖨️ 导出学术图件", type="primary",
                     disabled=not chosen, key=f"ac_run:{state_key}"):
            with st.spinner("正在调用扩展渲染图件…"):
                run_store[state_key] = run_charts(app_home, profiles, chosen)
    result = run_store.get(state_key)
    if not result:
        return
    for warn in result.get("warnings", []):
        st.caption("⚠️ " + str(warn))
    for fail in result.get("failures", []):
        st.error(f"图种「{fail.get('chart')}」未生成：{fail.get('error')}")
    files: dict[str, bytes] = result.get("files", {})
    if files:
        st.success(f"已生成 {len(files)} 个文件，逐个下载：")
        names = sorted(files)
        cols = st.columns(3)
        for i, name in enumerate(names):
            mime = _MIME.get(Path(name).suffix.lower(), "application/octet-stream")
            with cols[i % 3]:
                st.download_button(
                    f"⬇️ {name}", data=files[name], file_name=name, mime=mime,
                    key=f"ac_dl:{state_key}:{name}")
    elif not result.get("failures"):
        st.error("扩展运行结束但没有产物，详情见下方日志。")
    if result.get("log"):
        with st.expander("扩展运行日志"):
            st.code(result["log"], language=None)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(0)
