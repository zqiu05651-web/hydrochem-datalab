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
import math
import html as _html
import io
import json
import re
import stat
import struct
import subprocess
import sys
import tempfile
import zlib
import xml.etree.ElementTree as _ET
from pathlib import Path
from typing import Any

import streamlit as st

from anonymization import (filename_leaks, free_text_leaks, is_short_id,
                           pdf_leaks, svg_leaks)
from derived_binding import classify as _derived_classify, wrap_record as _derived_wrap

EXTENSION_REL = Path("extensions") / "academic_charts"

#: 与 charts.py 输入契约一致的列顺序（mg/L）。
# EC 已规范化为 µS/cm；来源标签列随 CSV 走，图件/下游不得丢标签（批 06）。
CSV_COLUMNS = ["Sample", "Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3",
               "CO3", "NO3", "F", "TDS", "EC", "pH",
               "EC_unit", "TDS_source", "EC_source", "provenance_labels"]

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


# ---------------------------------------------------------------- 只读检查/验真
# R10（Grok 三审）：输入 CSV 已匿名，输出清单/警告/文件名/SVG/PDF/PNG
# 不再按原编号改写，只做只读残留检查——发现残留拒绝相应产物或抑制
# 泄漏文本并标 partial，绝不替换后放行。绝对路径仍脱敏为 basename
# （路径不是样品编号），之后仍做残留检查。PDF 只读真正文本显示与
# 元数据，压缩流二进制不作文本；长编号残留检查保留。

_ABS_PATH_RE = re.compile(
    r"(?:\\[^\s\"'<>]+|[A-Za-z]:\\[^\s\"'<>]+"
    r"|/(?:home|Users|tmp|var|opt|mnt|root|private|etc)/[^\s\"'<>]*)")


def _basename_paths(text: str) -> str:
    return _ABS_PATH_RE.sub(
        lambda m: Path(m.group(0).replace("\\", "/")).name
        or "(路径已脱敏)", text)


def _text_residue(text: Any, sample_ids: list[str]) -> list[str]:
    """清单/警告/日志文本残留：指代式/整字段/长编号子串（共享规则），
    另查警告排除名单式裸编号（排除 1（缺测）），计数（排除 2 个样品）
    与范围数字（1-45000）不误报。"""
    body = str(text or "")
    leaks = free_text_leaks(body, sample_ids)
    for ident in sample_ids:
        if not is_short_id(ident) or ident in leaks:
            continue
        if re.search(r"(?<![A-Za-z0-9.])" + re.escape(ident)
                     + r"(?=\s*[（；、]|\s*$)", body) \
                and not re.search(re.escape(ident) + r"\s*个", body):
            # 裸编号后接括号/分号且非计数形态
            if re.search(r"(?:排除|：|:|；|、|\s)" + re.escape(ident)
                         + r"\s*[（；、]", body):
                leaks.append(ident)
    return leaks


def _sanitize_text(text: Any, id_map: dict[str, str] | None = None) -> str:
    """路径脱敏为 basename；匿名文本含原编号残留时整段抑制，
    不做编号替换（只读检查口径）。"""
    out = _basename_paths(str(text or ""))
    if id_map and _text_residue(out, list(id_map)):
        return "(含原样品编号残留，已抑制)"
    return out


_CHECK_KEEP_FIELDS = {"chart", "format", "extension", "meq_table",
                      "status", "charts_requested", "generated_at"}
_CHECK_ID_FIELDS = {"sample_id", "样品编号", "Sample", "sample"}
_CHECK_FILE_FIELDS = {"file", "input"}


def _check_obj(obj: Any, id_map: dict[str, str] | None = None,
               key: str | None = None) -> tuple[Any, bool]:
    """清单只读检查：返回 (对外副本, 是否发现残留)。残留值抑制为
    占位并标 partial，不改写为匿名名放行；traceback 不对外。"""
    id_map = id_map or {}
    sample_ids = list(id_map)
    if isinstance(obj, dict):
        out, residue = {}, False
        for k, v in obj.items():
            if k == "traceback":
                continue
            if id_map and (str(k) in id_map or _text_residue(str(k), sample_ids)) and (
                    key in {"per_sample", "by_sample", "samples"} or
                    k not in _CHECK_KEEP_FIELDS | _CHECK_ID_FIELDS | _CHECK_FILE_FIELDS):
                residue = True
                continue
            checked, found = _check_obj(v, id_map, k)
            out[k] = checked
            residue = residue or found
        return out, residue
    if isinstance(obj, list):
        out, residue = [], False
        for v in obj:
            checked, found = _check_obj(v, id_map, key)
            out.append(checked)
            residue = residue or found
        return out, residue
    if isinstance(obj, str):
        if key in _CHECK_KEEP_FIELDS or not sample_ids:
            return _basename_paths(obj), False
        if key in _CHECK_FILE_FIELDS:
            name = _basename_paths(obj)
            if filename_leaks(name, sample_ids):
                return "(文件名含原编号，已抑制)", True
            return name, False
        if key in _CHECK_ID_FIELDS and obj in id_map:
            return "(原编号已抑制)", True
        cleaned = _basename_paths(obj)
        if _text_residue(cleaned, sample_ids):
            return "(含原样品编号残留，已抑制)", True
        return cleaned, False
    return obj, False


def _png_text_strings(data: bytes) -> list[str]:
    texts: list[str] = []
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if len(chunk) < length:
            break
        try:
            if ctype == b"tEXt":
                texts.append(chunk.split(b"\x00", 1)[-1]
                             .decode("latin-1", "replace"))
            elif ctype == b"zTXt":
                texts.append(zlib.decompress(
                    chunk.split(b"\x00", 1)[-1][1:])
                    .decode("latin-1", "replace"))
            elif ctype == b"iTXt":
                texts.append(chunk.decode("utf-8", "replace"))
        except Exception:
            pass
        pos += 12 + length
    return texts


def _binary_leak(data: bytes, suffix: str,
                 id_map: dict[str, str]) -> bool:
    """PDF/PNG 只读残留：PDF 查文本显示与元数据（不扫压缩流
    二进制），PNG 查文本块；长编号与指代式短编号均拦截，
    刻度/对象号等纯数字不误报。"""
    sample_ids = list(id_map)
    if suffix == "pdf":
        return bool(pdf_leaks(data, sample_ids))
    if suffix == "png":
        for text in _png_text_strings(data):
            if _text_residue(text, sample_ids):
                return True
            if text.strip() in sample_ids \
                    and not text.strip().isdigit():
                return True
    return False


def _process_meq(data: bytes, profiles: list[dict[str, Any]],
                 anonymous: bool,
                 id_map: dict[str, str]) -> tuple[bytes | None, str | None]:
    """meq_percent.csv 只读核对：匿名时样品列必须是匿名名序列
    样品1..样品N（原编号列直接拒绝，不改写），非匿名须与输入
    样品逐行一致；其余单元格查残留。原样返回字节，不重写。"""
    try:
        text = data.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
    except Exception as exc:
        return None, f"meq_percent.csv 无法解析：{exc}"
    while rows and (not rows[-1] or all(not c.strip() for c in rows[-1])):
        rows.pop()
    if not rows or not rows[0]:
        return None, "meq_percent.csv 无法解析：无表头"
    header = rows[0]
    sample_idx = next(
        (i for i, h in enumerate(header)
         if h.strip() in ("Sample", "样品编号", "样品", "sample_id",
                          "sample")), None)
    if sample_idx is None:
        return None, "meq_percent.csv 无法解析：缺样品列（Sample）"
    body = rows[1:]
    if any(len(r) != len(header) for r in body):
        return None, "meq_percent.csv 无法解析：行列数不一致"
    values = [r[sample_idx].strip() for r in body]
    original = [str(p.get("sample_id", "") or "") for p in profiles]
    anon_seq = [f"样品{i}" for i in range(1, len(profiles) + 1)]
    expected = anon_seq if anonymous else original
    if values != expected:
        return None, (f"meq_percent.csv 样品列与"
                      f"{'匿名名序列' if anonymous else '输入样品'}不一致"
                      f"（表内 {len(values)} 行，输入 {len(original)} 个"
                      "样品），拒绝下载")
    if anonymous:
        for row in body:
            for j, cell in enumerate(row):
                if j == sample_idx or not cell:
                    continue
                try:
                    float(cell)
                    continue
                except ValueError:
                    pass
                if _text_residue(cell, list(id_map)):
                    return None, ("meq_percent.csv 非样品列含原编号残留，"
                                  "拒绝下载")
    return data, None


def _content_ok(name: str, data: bytes) -> bool:
    """R09 产物真实性：按扩展名验文件头/结构，junk 内容拒绝。"""
    suffix = Path(name).suffix.lower()
    if suffix == ".svg":
        try:
            root = _ET.fromstring(data)
        except Exception:
            return False
        return root.tag.rsplit("}", 1)[-1] == "svg"
    if suffix == ".pdf":
        return data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]
    if suffix == ".png":
        return (data.startswith(b"\x89PNG\r\n\x1a\n")
                and data[12:16] == b"IHDR")
    if suffix == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(
                data.decode("utf-8-sig"))))
        except Exception:
            return False
        return bool(rows and rows[0])
    return bool(data)


def _is_external_link(path: Path, out_dir: Path) -> bool:
    # A linked output directory would make both resolve() calls point
    # outside our temporary root. A hard link has no symlink flag.
    try:
        if out_dir.is_symlink() or out_dir.is_junction():
            return True
        info = path.lstat()
        return (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or path.is_junction() or path.resolve().parent != out_dir.resolve())
    except (OSError, RuntimeError):
        return True


# ---------------------------------------------------------------- CSV

def profiles_to_rows(profiles: list[dict[str, Any]],
                     anonymous: bool = False) -> list[dict[str, Any]]:
    """profiles（extract_sample_profiles 的 mg/L 剖面）→ CSV 行。

    数值取 profile['mg'] 的实测/换算 mg/L；缺失留空，由 charts.py
    按图判定必需项并排除缺测样品（不补 0/7、不估算 TDS），前端不擅自填数。
    批 15：样品编号原样保留（如 001 不丢零），数值不舍入、保留输入精度。
    R10：anonymous 时生成 CSV 前即替换为样品1、样品2…，图例前缀、
    Stiff 文件名、meq_percent.csv 与清单警告均只见匿名编号。
    """
    rows = []
    for i, p in enumerate(profiles, start=1):
        mg = p.get("mg") or {}
        row: dict[str, Any] = {
            "Sample": f"样品{i}" if anonymous else str(p.get("sample_id", ""))}
        for col in CSV_COLUMNS[1:14]:
            val = mg.get(col)
            row[col] = "" if val is None else float(val)
        row["EC_unit"] = "µS/cm" if row.get("EC") != "" else ""
        row["TDS_source"] = p.get("tds_source") or ""
        row["EC_source"] = p.get("ec_source") or ""
        if anonymous:
            # Construct a separate export projection. Raw text and trace identifiers
            # must never enter it, even when no structured label is available.
            allowed = {"实测", "声明为实测·未核实", "未核实", "模拟", "估算", "公式派生",
                       "外部处理·公式派生·未独立核实", "外部处理·未独立核实",
                       "公式派生·未独立核实", "选源不唯一·未采用", "单位未声明·未换算"}
            labels = []
            trace = False
            for item in p.get("raw_ions") or []:
                ion = item.get("ion")
                if ion not in (*CSV_COLUMNS[1:14], "NH4", "NO2"):
                    continue
                corr = item.get("correction") or {}
                if corr:
                    value = corr.get("corrected_value")
                    try:
                        number = float(value)
                        display = str(number) if math.isfinite(number) else "未核实"
                    except (TypeError, ValueError, OverflowError):
                        display = "未核实"
                    labels.append(f"{ion}更正:{display}")
                source = item.get("source_label")
                if source != "实测":
                    labels.append(f"{ion}:" + (source if source in allowed else "未核实"))
                trace = trace or bool(corr or item.get("trace_id") or item.get("has_selected_trace"))
            for metric in ("TDS", "EC"):
                field = metric + "_source"
                if row[field] not in allowed:
                    row[field] = "未核实" if row[field] or row.get(metric) != "" else ""
                if row[field] and row[field] != "实测":
                    labels.append(metric + ":" + row[field])
            if trace:
                labels.append(f"追溯:样品{i}")
            row["provenance_labels"] = "；".join(dict.fromkeys(labels))
        else:
            row["provenance_labels"] = "；".join(p.get("provenance_labels") or [])
        rows.append(row)
    return rows


def samples_csv_bytes(profiles: list[dict[str, Any]],
                      anonymous: bool = False) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(profiles_to_rows(profiles, anonymous=anonymous))
    # utf-8-sig：Excel 直接打开不乱码，pandas 读取亦兼容。
    return buf.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------- 运行

def run_charts(app_home: Path, profiles: list[dict[str, Any]],
               charts: list[str], timeout: int = 600,
               anonymous: bool = False) -> dict[str, Any]:
    """调用扩展渲染图件。返回 {'ok', 'status', 'files': {name: bytes},
    'failures': [...], 'warnings': [...], 'log': str}。

    R09 三态：complete=请求图种全部产出、每图 PDF/SVG/PNG 三格式齐全
    且内容验真通过、meq_percent.csv 必备齐全；partial=部分可用
    （ok=False，成功产物仍可下载并明示失败）；failed=无可用产物，
    files 清空。未请求图种/未声明文件/符号链接指向外部/junk 内容/
    长度不符/坏 JSON 一律转 failures，绝不伪造产物。
    R10：anonymous 时输入 CSV 先匿名，产物清单/警告/文件名/SVG/
    PDF/PNG 只做只读残留检查（不改写），残留拒绝产物或抑制文本
    并标 partial；绝对路径脱敏为 basename。
    """
    result: dict[str, Any] = {"ok": False, "status": "failed", "files": {},
                              "failures": [], "warnings": [], "log": ""}
    charts = list(charts or [])
    if not charts or len(set(charts)) != len(charts) \
            or any(c not in CHART_LABELS for c in charts):
        result["failures"] = [{"chart": "(扩展)",
                               "error": f"请求图种不符：{charts!r}"}]
        return result
    id_map: dict[str, str] = {}
    if anonymous:
        for i, p in enumerate(profiles, start=1):
            orig = str(p.get("sample_id", "") or "")
            if orig and orig not in id_map:
                id_map[orig] = f"样品{i}"
    state = detect_extension(app_home)
    if state["status"] != "ready":
        result["failures"] = [{"chart": "(扩展)",
                               "error": f"扩展状态为 {state['status']}，未运行"}]
        return result
    ext = state["dir"]
    with tempfile.TemporaryDirectory(prefix="hydrochem_charts_") as td:
        work = Path(td)
        csv_path = work / "samples.csv"
        csv_path.write_bytes(samples_csv_bytes(profiles, anonymous=anonymous))
        out_dir = work / "out"
        worker = Path(__file__).resolve().with_name("chart_worker.py")
        # Isolated mode ignores PYTHONUTF8. Keep the JSON and pipe encoding
        # deterministic even on a Windows installation with a legacy code page.
        cmd = [str(Path(state["python"]).absolute()), "-I", "-B", "-X", "utf8", str(worker),
               str(ext.absolute() / "charts.py"),
               "--input", str(csv_path), "--out", str(out_dir),
               "--charts", ",".join(charts)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  timeout=timeout, cwd=str(ext))
        except subprocess.TimeoutExpired:
            result["failures"] = [{"chart": "(扩展)",
                                   "error": f"渲染超时（>{timeout} 秒）"}]
            return result
        except Exception as exc:
            result["failures"] = [{"chart": "(扩展)",
                                   "error": _sanitize_text(
                                       f"子进程启动失败：{exc}", id_map)}]
            return result
        if proc.returncode == 78 and "HC_CHART_SYMLINK_DENIED" in (proc.stderr or "").splitlines():
            result["failures"] = [{"chart": "(扩展)", "code": "symlink_attempt",
                                   "error": "图件进程尝试创建符号链接，已在写入前阻断，本次产物全部拒收。"}]
            return result
        _raw_log = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:]
        _log_residue = bool(id_map and _text_residue(
            _basename_paths(_raw_log), list(id_map)))
        result["log"] = _sanitize_text(_raw_log, id_map)
        manifest_path = out_dir / "manifest.json"
        if not manifest_path.is_file() or _is_external_link(
                manifest_path, out_dir):
            tail = _sanitize_text(
                (proc.stderr or proc.stdout or "").strip()[-500:], id_map)
            result["failures"] = [{"chart": "(扩展)",
                                   "error": f"扩展未生成清单（退出码 "
                                            f"{proc.returncode}）：{tail}"}]
            return result
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            result["failures"] = [{"chart": "(扩展)",
                                   "error": _sanitize_text(
                                       f"扩展清单 JSON 损坏，未采信任何产物：{exc}",
                                       id_map)}]
            return result
        if not isinstance(manifest, dict) \
                or not isinstance(manifest.get("produced"), list) \
                or not isinstance(manifest.get("failures", []), list) \
                or not isinstance(manifest.get("warnings", []), list):
            result["failures"] = [{"chart": "(扩展)",
                                   "error": "扩展清单结构不符（produced/failures/"
                                            "warnings 须为列表），未采信任何产物"}]
            return result
        # R10 只读检查：清单副本去 traceback、路径脱敏为 basename，
        # 残留值抑制并记 failure（partial），不改写编号放行。
        manifest_out, _manifest_residue = _check_obj(manifest, id_map)
        failures = [f if isinstance(f, dict) else
                    {"chart": "(扩展)", "error": str(f)}
                    for f in manifest_out.get("failures", [])]
        result["warnings"] = [str(w)
                              for w in manifest_out.get("warnings", [])]
        if _manifest_residue:
            failures.append({"chart": "(扩展)",
                             "error": "清单/警告含原样品编号残留，已抑制，"
                                      "产物按部分结果处理"})
        if _log_residue:
            failures.append({"chart": "(扩展)",
                             "error": "扩展日志含原样品编号残留，已抑制，"
                                      "产物按部分结果处理"})
        files: dict[str, bytes] = {}
        formats_of: dict[str, set[str]] = {c: set() for c in charts}
        declared_names: set[str] = set()
        accepted_name: dict[int, str] = {}
        for item_idx, item in enumerate(manifest.get("produced", [])):
            if not isinstance(item, dict):
                failures.append({"chart": "(扩展)",
                                 "error": "产物声明不符："
                                          + _sanitize_text(repr(item),
                                                           id_map)})
                continue
            name = item.get("file")
            chart = str(item.get("chart") or "(扩展)")
            shown = (name if isinstance(name, str)
                     and not (anonymous
                              and filename_leaks(name, list(id_map)))
                     else "(文件名含原编号，已抑制)"
                     if isinstance(name, str) else repr(name))
            if chart not in charts:
                failures.append({"chart": chart,
                                 "error": f"未请求图种产物拒绝：{shown}"})
                continue
            if not isinstance(name, str) or not name \
                    or Path(name).name != name:
                failures.append({"chart": chart,
                                 "error": f"产物文件名不符：{shown}"})
                continue
            if name in declared_names:
                failures.append({"chart": chart,
                                 "error": f"产物重复声明：{shown}"})
                continue
            declared_names.add(name)
            suffix = Path(name).suffix.lower().lstrip(".")
            if suffix not in ("pdf", "svg", "png") \
                    or item.get("format") not in (None, suffix) \
                    or not (name == f"{chart}.{suffix}"
                            or name.startswith((f"{chart}_", f"{chart}-"))):
                failures.append({"chart": chart,
                                 "error": f"产物格式/命名不符：{shown}"})
                continue
            f = out_dir / name
            if not f.is_file():
                failures.append({"chart": chart,
                                 "error": f"清单声明产物缺失：{shown}"})
                continue
            if _is_external_link(f, out_dir):
                failures.append({"chart": chart,
                                 "error": f"产物为符号链接、硬链接或指向外部，拒绝：{shown}"})
                continue
            data = f.read_bytes()
            declared = item.get("bytes")
            if not isinstance(declared, int) or isinstance(declared, bool) \
                    or declared != len(data) or not data:
                failures.append({"chart": chart,
                                 "error": f"产物长度核对不符：{shown}"
                                          f"（声明 {declared!r}，实际 {len(data)}）"})
                continue
            if not _content_ok(name, data):
                failures.append({"chart": chart,
                                 "error": f"产物内容验真不符（文件头/结构）：{shown}"})
                continue
            out_name = name
            if anonymous and filename_leaks(name, list(id_map)):
                failures.append({"chart": chart,
                                 "error": "匿名产物文件名含原样品编号，"
                                          "拒绝下载（不改名放行）"})
                continue
            if out_name in files:
                failures.append({"chart": chart,
                                 "error": f"产物文件名冲突，拒绝下载：{shown}"})
                continue
            if anonymous and id_map:
                if suffix == "svg":
                    if svg_leaks(data, list(id_map)):
                        failures.append({"chart": chart,
                                         "error": "匿名 SVG 含原样品编号"
                                                  f"残留，拒绝下载：{shown}"})
                        continue
                elif _binary_leak(data, suffix, id_map):
                    failures.append({"chart": chart,
                                     "error": f"匿名产物仍含原样品编号，"
                                              f"拒绝下载：{shown}"})
                    continue
            files[out_name] = data
            accepted_name[item_idx] = out_name
            formats_of[chart].add(suffix)
        # meq_percent.csv 必备：清单须声明、文件须存在且样品列一致。
        meq_name = manifest.get("meq_table")
        if meq_name != "meq_percent.csv":
            failures.append({"chart": "(扩展)",
                             "error": "清单 meq_table 缺失或不符"
                                      f"（须为 meq_percent.csv）：{meq_name!r}"})
        else:
            declared_names.add(meq_name)
            meq = out_dir / meq_name
            if not meq.is_file() or not meq.stat().st_size:
                failures.append({"chart": "(扩展)",
                                 "error": f"清单声明产物缺失或为空：{meq_name}"})
            elif _is_external_link(meq, out_dir):
                failures.append({"chart": "(扩展)",
                                 "error": f"产物为符号链接、硬链接或指向外部，拒绝：{meq_name}"})
            else:
                data = meq.read_bytes()
                if not _content_ok(meq_name, data):
                    failures.append({"chart": "(扩展)",
                                     "error": f"产物内容验真不符：{meq_name}"})
                else:
                    # R09 样品列核对真正实现：不一致/无法解析不进下载。
                    processed, meq_error = _process_meq(
                        data, profiles, anonymous, id_map)
                    if meq_error is not None:
                        failures.append({"chart": "(扩展)",
                                         "error": meq_error})
                    else:
                        files[meq_name] = processed
        # 未声明文件（额外夹带）拒绝，不进下载清单。
        if out_dir.is_dir():
            for extra in sorted(out_dir.iterdir()):
                if extra.name not in declared_names | {"manifest.json"}:
                    failures.append({"chart": "(扩展)",
                                     "error": "未请求/未声明文件拒绝："
                                              + ("(文件名含原编号，已抑制)"
                                                 if anonymous and filename_leaks(
                                                     extra.name, list(id_map))
                                                 else extra.name)})
        for chart in charts:
            missing = {"pdf", "svg", "png"} - formats_of[chart]
            if missing and not any(f.get("chart") == chart
                                   for f in failures):
                failures.append({"chart": chart,
                                 "error": "请求图种三格式不齐全，缺："
                                          + "、".join(sorted(missing))})
            elif missing and formats_of[chart]:
                failures.append({"chart": chart,
                                 "error": "请求图种三格式不齐全，缺："
                                          + "、".join(sorted(missing))})
        if proc.returncode != 0:
            failures.append({"chart": "(扩展)",
                             "error": f"扩展退出码 {proc.returncode}，"
                                      "产物仅按部分结果处理"})
        verified = [c for c in charts
                    if formats_of[c] == {"pdf", "svg", "png"}]
        if files and verified:
            # 清单 produced 回填实际下载名（被拒产物文件名已抑制）。
            for idx, entry in enumerate(
                    manifest_out.get("produced", [])):
                if isinstance(entry, dict) and idx in accepted_name:
                    entry["file"] = accepted_name[idx]
            files["manifest.json"] = json.dumps(
                manifest_out, ensure_ascii=False, indent=2).encode("utf-8")
        result["failures"] = failures
        if verified and len(verified) == len(charts) and not failures \
                and proc.returncode == 0 and "meq_percent.csv" in files:
            result["status"] = "complete"
            result["files"] = files
        elif verified or (files and any(
                Path(n).suffix.lower() in (".pdf", ".svg", ".png")
                for n in files)):
            result["status"] = "partial"
            result["files"] = files
        else:
            result["status"] = "failed"
            result["files"] = {}
        result["ok"] = result["status"] == "complete"
    return result


# ---------------------------------------------------------------- UI

def render_academic_charts_block(profiles: list[dict[str, Any]], *,
                                 app_home: Path, state_key: str,
                                 binding: dict | None = None) -> None:
    """结果页「学术图件（论文用）」区块。三种扩展状态都有真实可用内容。"""
    st.subheader("🎓 学术图件（论文用 · WQChartPy 扩展）")
    st.caption("期刊级图件由可插拔扩展 WQChartPy 渲染（PDF / SVG / 300 dpi PNG）；"
               "页内手绘 SVG 仍供屏幕浏览，两者数据同源（当前批次已核验结果）。")
    state = detect_extension(app_home)
    # R10：学术扩展匿名选项——生成 CSV 前替换编号，图例/Stiff 文件名/
    # meq_percent.csv/清单警告均只见样品N，可单独下载分享。
    anonymous = st.toggle(
        "匿名导出（样品编号改为样品1、样品2…）", value=False,
        key=f"ac_anonymous:{state_key}",
        help="开启后数据包与图件不含原样品编号；来源治理标签保留。")
    csv_data = samples_csv_bytes(profiles, anonymous=anonymous)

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
                run_store[state_key] = _derived_wrap(
                    run_charts(app_home, profiles, chosen,
                               anonymous=anonymous), binding,
                    {'charts': sorted(chosen), 'anonymous': anonymous})
    result = run_store.get(state_key)
    if not result:
        return
    # 批 08：绑定/图种选项不一致的旧图件标历史，停止下载。
    _is_current, _changed = _derived_classify(
        result.get('binding'), binding, 'charts',
        record_options=result.get('options'),
        current_options={'charts': sorted(chosen), 'anonymous': anonymous})
    if not _is_current:
        st.warning('已有图件已成为历史（' + '、'.join(_changed)
                   + '已变化；原件保留），不再提供下载，请按当前输入与图种重新导出。')
        return
    for warn in result.get("warnings", []):
        st.caption("⚠️ " + str(warn))
    for fail in result.get("failures", []):
        st.error(f"图种「{fail.get('chart')}」未生成：{fail.get('error')}")
    files: dict[str, bytes] = result.get("files", {})
    if files:
        if result.get("status") == "partial":
            st.warning(f"部分图种未生成（见上），以下 {len(files)} 个文件为"
                       "部分结果，逐个下载：")
        else:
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
