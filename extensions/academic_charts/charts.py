# -*- coding: utf-8 -*-
"""HydroChem 学术图件扩展（WQChartPy）独立渲染器。

用法:
    python charts.py --input samples.csv --out <输出目录> \
        --charts piper,gibbs,durov,schoeller,stiff

输入 CSV（浓度单位 mg/L）:
    必需列: Sample, Na, K, Ca, Mg, Cl, SO4, HCO3
    可选列: CO3, NO3, F, TDS, EC, pH
    - CO3 缺失按 0 处理; TDS 缺失按离子总和估算（Gibbs/Durov 需要）;
      pH 缺失按 7.0 填充（Durov 需要），均在 manifest 中注明。
    - 单元格缺失按 0 处理；负值截断为 0 并计数警告。

输出: 每种图各一份 PDF / SVG / 300 dpi PNG（Stiff 为逐样品一份），
外加 meq_percent.csv（本脚本计算的毫克当量与 meq%）与 manifest.json
（产物清单 + 失败清单 + 警告）。单个图种失败不影响其余图种。

期刊样式: 在导入 wqchartpy 之前统一设置衬线字体栈（Times 系优先），
字号整体放大；注意 wqchartpy 个别图种在绘图函数内部会再改个别
rcParams（如 Piper 的 font.size），本脚本无法完全覆盖，已在 README 注明。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path

# ---------- 期刊样式（必须在导入 wqchartpy / pyplot 之前设置） ----------
import matplotlib

matplotlib.use("Agg")
import matplotlib as mpl

mpl.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "Liberation Serif", "STIXGeneral", "DejaVu Serif"],
    # Gibbs 图内部把分区标注写死为 cursive 家族，重定向到同一衬线栈，
    # 避免落到 Comic Sans 等手写体回退。
    "font.cursive": ["Times New Roman", "Liberation Serif", "STIXGeneral", "DejaVu Serif"],
    "mathtext.fontset": "stix",          # 与 Times 协调的数学字体
    "font.size": 12,
    "axes.labelsize": 13,
    "xtick.labelsize": 11,
    "ytick.labelsize": 11,
    "legend.fontsize": 11,
    "axes.linewidth": 0.9,
    "svg.fonttype": "none",              # SVG 保留文字为文本，便于后期编辑
})

import numpy as np
import pandas as pd

# 摩尔质量 (g/mol) 与电荷数；meq/L = mg/L / 摩尔质量 * |电荷|
MOLAR = {
    "Ca": (40.078, 2), "Mg": (24.305, 2), "Na": (22.990, 1), "K": (39.098, 1),
    "Cl": (35.450, 1), "SO4": (96.060, 2), "HCO3": (61.016, 1), "CO3": (60.008, 2),
    "NO3": (62.004, 1), "F": (18.998, 1),
}
CATIONS = ["Ca", "Mg", "Na", "K"]
ANIONS = ["HCO3", "CO3", "SO4", "Cl", "NO3", "F"]
REQUIRED = ["Na", "K", "Ca", "Mg", "Cl", "SO4", "HCO3"]
OPTIONAL = ["CO3", "NO3", "F", "TDS", "EC", "pH"]

# 标签分组调色（Okabe-Ito 色盲友好色板）与标记循环
PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00",
           "#56B4E9", "#F0E442", "#000000", "#8C564B", "#17BECF"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*", "h", "<"]

CHART_MODULES = {
    "piper": "wqchartpy.triangle_piper",
    "gibbs": "wqchartpy.gibbs",
    "durov": "wqchartpy.durvo",      # wqchartpy 模块名拼写即 durvo
    "schoeller": "wqchartpy.schoeller",
    "stiff": "wqchartpy.stiff",
}
FORMATS = ("pdf", "svg", "png")


def to_meq(df: pd.DataFrame, ion: str) -> pd.Series:
    mw, z = MOLAR[ion]
    return df[ion] / mw * z


def prepare(df_raw: pd.DataFrame, warnings: list[str]) -> pd.DataFrame:
    if "Sample" not in df_raw.columns:
        raise ValueError("输入 CSV 缺少 Sample 列")
    df = pd.DataFrame()
    df["Sample"] = df_raw["Sample"].astype(str).str.strip()
    if df["Sample"].eq("").any():
        raise ValueError("输入 CSV 存在空的 Sample 值")
    for col in REQUIRED:
        if col not in df_raw.columns:
            warnings.append(f"必需列 {col} 缺失，已按 0 处理（请核对输入数据）")
            df[col] = 0.0
        else:
            df[col] = pd.to_numeric(df_raw[col], errors="coerce")
    for col in OPTIONAL:
        if col in df_raw.columns:
            df[col] = pd.to_numeric(df_raw[col], errors="coerce")
    ion_cols = [c for c in MOLAR if c in df.columns]
    nan_count = int(df[ion_cols].isna().sum().sum())
    if nan_count:
        warnings.append(f"离子浓度有 {nan_count} 个缺失/非数值单元格，已按 0 处理")
    df[ion_cols] = df[ion_cols].fillna(0.0)
    neg = df[ion_cols] < 0
    if bool(neg.any().any()):
        warnings.append(f"离子浓度有 {int(neg.sum().sum())} 个负值，已截断为 0")
        df[ion_cols] = df[ion_cols].clip(lower=0.0)
    if "CO3" not in df.columns:
        df["CO3"] = 0.0
    if "TDS" not in df.columns or df["TDS"].isna().all():
        # 与主程序口径一致：TDS 缺失时按离子总和估算（HCO3 计一半）
        est = sum(df[c] for c in ("Ca", "Mg", "Na", "K", "Cl", "SO4") if c in df.columns)
        for c in ("NO3", "F"):
            if c in df.columns:
                est = est + df[c]
        est = est + 0.5 * df["HCO3"] + df["CO3"]
        df["TDS"] = est
        warnings.append("TDS 缺失，已按离子总和估算（HCO3 计 0.5）后用于 Gibbs/Durov 图")
    else:
        df["TDS"] = df["TDS"].fillna(0.0)
    if "pH" not in df.columns or df["pH"].isna().all():
        df["pH"] = 7.0
        warnings.append("pH 缺失，已按 7.0 填充（仅 Durov 图使用，不代表实测值）")
    else:
        df["pH"] = df["pH"].fillna(7.0)
    if df["pH"].nunique() <= 1:
        warnings.append("全部样品 pH 相同，Durov 图的 pH 轴缩放可能异常（wqchartpy 已知行为）")

    # ---- WQChartPy 必需的样式列：按样品编号字母前缀分组 ----
    def group_of(s: str) -> str:
        m = re.match(r"[A-Za-z]+", s)
        return m.group(0) if m else "Sample"

    labels = df["Sample"].map(group_of)
    groups = list(dict.fromkeys(labels))
    color_of = {g: PALETTE[i % len(PALETTE)] for i, g in enumerate(groups)}
    marker_of = {g: MARKERS[i % len(MARKERS)] for i, g in enumerate(groups)}
    df["Label"] = labels
    df["Color"] = labels.map(color_of)
    df["Marker"] = labels.map(marker_of)
    df["Size"] = 60
    df["Alpha"] = 0.9
    return df


def meq_table(df: pd.DataFrame) -> pd.DataFrame:
    """计算各离子 meq/L 与阳/阴离子 meq%（供核查与随图存档）。"""
    out = pd.DataFrame({"Sample": df["Sample"]})
    for ion in CATIONS + ANIONS:
        if ion in df.columns:
            out[f"{ion}_meq"] = to_meq(df, ion).round(4)
    cat = sum(out[f"{c}_meq"] for c in CATIONS if f"{c}_meq" in out)
    ani = sum(out[f"{a}_meq"] for a in ANIONS if f"{a}_meq" in out)
    out["sum_cation_meq"] = cat.round(4)
    out["sum_anion_meq"] = ani.round(4)
    for c in CATIONS:
        if f"{c}_meq" in out:
            out[f"{c}_meq%"] = (out[f"{c}_meq"] / cat.replace(0, np.nan) * 100).round(2)
    for a in ANIONS:
        if f"{a}_meq" in out:
            out[f"{a}_meq%"] = (out[f"{a}_meq"] / ani.replace(0, np.nan) * 100).round(2)
    return out


def render_chart(name: str, df: pd.DataFrame, out_dir: Path) -> list[Path]:
    import importlib

    import matplotlib.pyplot as plt

    module = importlib.import_module(CHART_MODULES[name])
    produced: list[Path] = []
    for fmt in FORMATS:
        before = set(out_dir.glob(f"{name}*.{fmt}"))
        module.plot(df.copy(), "mg/L", str(out_dir / name), fmt)
        plt.close("all")
        after = set(out_dir.glob(f"{name}*.{fmt}"))
        produced.extend(sorted(after - before))
    return produced


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HydroChem 学术图件扩展（WQChartPy）")
    parser.add_argument("--input", required=True, help="样品 CSV（mg/L）")
    parser.add_argument("--out", required=True, help="输出目录")
    parser.add_argument("--charts", default="piper,gibbs",
                        help="逗号分隔: piper,gibbs,durov,schoeller,stiff")
    args = parser.parse_args(argv)

    in_path = Path(args.input)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    requested = [c.strip().lower() for c in args.charts.split(",") if c.strip()]
    unknown = [c for c in requested if c not in CHART_MODULES]
    if unknown:
        print(f"未知图种: {', '.join(unknown)}（可选: {', '.join(CHART_MODULES)}）",
              file=sys.stderr)
        return 1
    if not in_path.is_file():
        print(f"输入文件不存在: {in_path}", file=sys.stderr)
        return 1

    warnings: list[str] = []
    failures: list[dict] = []
    produced: list[dict] = []
    try:
        raw = pd.read_csv(in_path, encoding="utf-8-sig")
        df = prepare(raw, warnings)
    except Exception as exc:  # 输入不可用：如实失败，不伪造产物
        print(f"输入数据处理失败: {exc}", file=sys.stderr)
        return 1

    meq_path = out_dir / "meq_percent.csv"
    meq_table(df).to_csv(meq_path, index=False, encoding="utf-8-sig")

    for name in requested:
        try:
            files = render_chart(name, df, out_dir)
            if not files:
                failures.append({"chart": name, "error": "未生成任何文件"})
            for f in files:
                produced.append({"chart": name, "format": f.suffix.lstrip("."),
                                 "file": f.name, "bytes": f.stat().st_size})
        except Exception as exc:
            failures.append({"chart": name,
                             "error": f"{type(exc).__name__}: {exc}",
                             "traceback": traceback.format_exc(limit=3)})
            print(f"[失败] {name}: {exc}", file=sys.stderr)

    try:
        import wqchartpy
        wq_ver = getattr(wqchartpy, "__version__", "0.1.10")
    except Exception:
        wq_ver = "unknown"
    manifest = {
        "extension": "academic_charts",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "input": str(in_path),
        "samples": int(len(df)),
        "charts_requested": requested,
        "produced": produced,
        "failures": failures,
        "warnings": warnings,
        "meq_table": meq_path.name,
        "versions": {"wqchartpy": wq_ver, "matplotlib": mpl.__version__,
                     "pandas": pd.__version__, "numpy": np.__version__},
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"produced": len(produced), "failures": failures,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if produced else 2


if __name__ == "__main__":
    raise SystemExit(main())
