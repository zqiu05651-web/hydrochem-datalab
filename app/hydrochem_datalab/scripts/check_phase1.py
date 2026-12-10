"""阶段1 验收自查脚本（无界面）。

用法::

    python scripts/check_phase1.py

输出：黄金样品 A/B 的 ΣC、ΣA、CBE、状态；离子参与情况（ions_used / ions_excluded）；
样品 A 的逐项解释（explain_cbe）；以及"缺必需离子 / 全零行 / 非有限值"三种拒绝计算的现场。
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd  # noqa: E402

from core.cbe import cbe_notes, compute_cbe, explain_cbe  # noqa: E402
from core.constants import CONSTANTS_VERSION, IONS, REQUIRED_IONS  # noqa: E402
from core.units import mg_to_meq  # noqa: E402

GOLDEN_A_MG = {
    "Na": 100.0,
    "K": 5.0,
    "Ca": 60.0,
    "Mg": 20.0,
    "HCO3": 300.0,
    "Cl": 90.0,
    "SO4": 80.0,
    "NO3": 10.0,
    "F": 1.0,
}


def to_meq(values_mg: dict) -> pd.DataFrame:
    return pd.DataFrame([{ion: mg_to_meq(mg, ion) for ion, mg in values_mg.items()}])


def show(title: str, frame: pd.DataFrame) -> None:
    out = compute_cbe(frame)
    row = out.iloc[0]
    cbe_text = "nan（不可计算）" if pd.isna(row["cbe_pct"]) else f"{row['cbe_pct']:+.4f} %"
    print(f"\n=== {title} ===")
    print(f"ΣC = {row['sum_cation']:.6f} meq/L")
    print(f"ΣA = {row['sum_anion']:.6f} meq/L")
    print(f"CBE = {cbe_text}")
    print(f"状态 = {row['status']}")
    if str(row["status_detail"]):
        print(f"行级原因 = {row['status_detail']}")
    if str(row["missing_ions"]):
        print(f"缺失离子 = {row['missing_ions']}（类型：{row['missing_type'] or '—'}）")
    print(f"参与离子 = {row['ions_used'] or '—'}")
    print(f"未参与 = {row['ions_excluded'] or '—'}")
    # 整表提示只打印一次（缺列、默认未纳入的离子等），不随样品重复
    for note in cbe_notes(out):
        print(f"整表提示 = {note}")


def show_explanation() -> None:
    raw = pd.DataFrame([dict(GOLDEN_A_MG)])
    out = compute_cbe(
        to_meq(GOLDEN_A_MG),
        source=raw,
        source_units={ion: "mg/L" for ion in GOLDEN_A_MG},
    )
    explanation = explain_cbe(out.iloc[0])
    print("\n=== 样品 A 逐项解释（explain_cbe，常数版本 "
          f"{explanation['constants_version']}）===")
    for item in explanation["ions"]:
        print(
            f"  {item['ion']:5s} {item['raw_value']:8.2f} {item['raw_unit']:6s}"
            f" × {item['factor_z_over_m']:.6f} = {item['meq_per_l']:.6f} meq/L"
            f"  [{item['category']}]"
        )
    print(f"  {explanation['formula']['cation']}")
    print(f"  {explanation['formula']['anion']}")
    print(f"  {explanation['formula']['cbe']}")
    print(f"  阈值 = {explanation['thresholds']}；状态 = {explanation['status']}")
    for item in explanation["excluded"]:
        print(f"  未参与：{item['symbol']}（{item['reason']}：{item['reason_text']}）")


def main() -> None:
    print("HydroChem DataLab — 阶段1 计算内核自查")
    print(f"常数版本 CONSTANTS_VERSION = {CONSTANTS_VERSION}")
    print("当量质量（M/|z|，现算）：")
    for key in ("Ca", "Mg", "SO4", "Na", "HCO3"):
        ion = IONS[key]
        print(
            f"  {key:5s} M={ion.molar_mass:7.3f} |z|={ion.charge}"
            f" -> {ion.equivalent_weight:.4f} g/eq"
        )
    print(f"必需离子：{', '.join(REQUIRED_IONS)}（缺一即不可计算）")

    show("样品 A（Na=100 mg/L）", to_meq(GOLDEN_A_MG))
    b_values = dict(GOLDEN_A_MG)
    b_values["Na"] = 300.0
    show("样品 B（Na=300 mg/L）", to_meq(b_values))
    show("样品 A 去掉 SO4 列（缺必需离子）", to_meq(GOLDEN_A_MG).drop(columns=["SO4"]))
    show(
        "全零行（ΣC+ΣA=0）",
        pd.DataFrame(
            [{"Na": 0.0, "K": 0.0, "Ca": 0.0, "Mg": 0.0, "HCO3": 0.0, "Cl": 0.0, "SO4": 0.0}]
        ),
    )
    inf_frame = to_meq(GOLDEN_A_MG)
    inf_frame["Na"] = float("inf")
    show("样品 A 的 Na = +inf（非有限值）", inf_frame)

    show_explanation()


if __name__ == "__main__":
    main()