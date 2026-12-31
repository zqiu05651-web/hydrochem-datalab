"""批 15（任务 15 图件校准 + Piper 标名，验收 K7）。

期望独立计算（R06 同尺度直投口径更新，2026-12-28 新复审包推荐）：
菱形 cx=324、cy_bot=667-36√3≈604.6（批 B 真投影交点）、dx=105、dy=181.865（轴向量长 210、±60°，
不再纵向压缩 0.5），x=cx+(u+v-1)dx、y=cy_bot-(1-u+v)dy
（u=Na+K 分数，v=SO4+Cl 分数）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app"
sys.path.insert(0, str(APP / "interface"))
sys.path.insert(0, str(APP / "hydrochem_datalab"))

import hydrochem_insights as hi  # noqa: E402
import report_generator as rg  # noqa: E402


def _prof(sid, cat, ani, **kw):
    p = {"sample_id": sid, "cbe_pct": 0.0, "status": "合格", "water_type": "X",
         "tds": 500.0, "tds_estimated": False, "tds_source": "实测",
         "cation_pct": cat, "anion_pct": ani,
         "gibbs_cat_ratio": 0.5, "gibbs_ani_ratio": 0.5,
         "provenance_labels": [], "gb14848": {"summary": "", "exceeded": [], "ok": True}}
    p.update(kw)
    return p


def _dia(svg):
    return [(float(x), float(y)) for x, y in
            re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="5\.8"', svg)]


def test_k7_piper_endmembers_left_bottom_right_top():
    cases = [
        ({"Ca": 100, "Mg": 0, "Na+K": 0}, {"HCO3+CO3": 100, "SO4": 0, "Cl": 0}, (219.0, 422.8)),
        ({"Ca": 0, "Mg": 0, "Na+K": 100}, {"HCO3+CO3": 100, "SO4": 0, "Cl": 0}, (324.0, 604.6)),
        ({"Ca": 0, "Mg": 0, "Na+K": 100}, {"HCO3+CO3": 0, "SO4": 0, "Cl": 100}, (429.0, 422.8)),
        ({"Ca": 100, "Mg": 0, "Na+K": 0}, {"HCO3+CO3": 0, "SO4": 0, "Cl": 100}, (324.0, 240.9)),
        # 非对称混合 u=v=0.3 -> (282.0, 422.8)
        ({"Ca": 60, "Mg": 10, "Na+K": 30}, {"HCO3+CO3": 70, "SO4": 20, "Cl": 10}, (282.0, 422.8)),
        # u=0.8, v=0.1 -> x=324-10.5, y=604.6-0.3*181.865=550.1
        ({"Ca": 10, "Mg": 10, "Na+K": 80}, {"HCO3+CO3": 90, "SO4": 5, "Cl": 5}, (313.5, 550.1)),
    ]
    for cat, ani, exp in cases:
        pts = _dia(hi.render_piper_svg([_prof("001", cat, ani)]))
        assert len(pts) == 1
        assert abs(pts[0][0] - exp[0]) < 0.6 and abs(pts[0][1] - exp[1]) < 0.6, (pts, exp)


def test_piper_labels_default_on_diamond_only_and_switch():
    profiles = [_prof("001", {"Ca": 60, "Mg": 10, "Na+K": 30},
                      {"HCO3+CO3": 70, "SO4": 20, "Cl": 10}),
                _prof("002", {"Ca": 20, "Mg": 10, "Na+K": 70},
                      {"HCO3+CO3": 20, "SO4": 30, "Cl": 50})]
    svg = hi.render_piper_svg(profiles)
    labels = re.findall(r'class="hc-piper-sample-label"[^>]*>([^<]+)</text>', svg)
    assert labels == ["001", "002"]  # 不丢零；仅菱形区一处可见名
    assert "data-tip" in svg  # 悬停卡保留
    off = hi.render_piper_svg(profiles, show_labels=False)
    assert "hc-piper-sample-label" not in off
    # HTML 报告与结果页同开关（默认开）
    doc = rg.build_html_report(project_name="P", batch_name="b", actor="t",
                               profiles=profiles)
    assert re.findall(r'class="hc-piper-sample-label"[^>]*>([^<]+)</text>', doc) == ["001", "002"]
    doc_off = rg.build_html_report(project_name="P", batch_name="b", actor="t",
                                   profiles=profiles, show_piper_labels=False)
    assert "hc-piper-sample-label" not in doc_off


def test_piper_label_truncation_and_overlap_avoidance():
    profiles = [_prof("VERY-LONG-SAMPLE-ID-001", {"Ca": 60, "Mg": 10, "Na+K": 30},
                      {"HCO3+CO3": 70, "SO4": 20, "Cl": 10}),
                _prof("002", {"Ca": 60, "Mg": 10, "Na+K": 30},
                      {"HCO3+CO3": 70, "SO4": 20, "Cl": 10})]
    svg = hi.render_piper_svg(profiles)
    labels = re.findall(r'class="hc-piper-sample-label" x="([\d.]+)" y="([\d.]+)"[^>]*>([^<]+)</text>', svg)
    assert len(labels) == 2 and labels[0][2].endswith("…")
    assert (labels[0][0], labels[0][1]) != (labels[1][0], labels[1][1])


def test_missing_major_ion_not_fabricated():
    r = hi.classify_shukarev({"Mg": 1, "Na": 1, "K": 0, "HCO3": 2, "SO4": 1, "Cl": 1})
    assert r["water_type"] == "数据不足"
    svg = hi.render_piper_svg([_prof("003", {"Ca": 0, "Mg": 0, "Na+K": 0},
                                     {"HCO3+CO3": 0, "SO4": 0, "Cl": 0})])
    assert _dia(svg) == [] and "未绘制" in svg and "003" in svg


def test_gibbs_axis_matches_k_co3_formula_and_caveat():
    g = hi.render_gibbs_svg([_prof("001", {"Ca": 60, "Mg": 10, "Na+K": 30},
                                   {"HCO3+CO3": 70, "SO4": 20, "Cl": 10})])
    assert "(Na⁺+K⁺) / (Na⁺+K⁺+Ca²⁺)" in g
    assert "Cl⁻ / (Cl⁻+HCO₃⁻+CO₃²⁻)" in g
    assert "meq/L" in g and "不能单独证明成因" in g


def test_gibbs_out_of_range_marked_not_silently_clamped():
    profiles = [_prof("LOW", {"Ca": 60, "Mg": 10, "Na+K": 30},
                      {"HCO3+CO3": 70, "SO4": 20, "Cl": 10}, tds=5.0),
                _prof("HIGH", {"Ca": 60, "Mg": 10, "Na+K": 30},
                      {"HCO3+CO3": 70, "SO4": 20, "Cl": 10}, tds=200000.0)]
    g = hi.render_gibbs_svg(profiles)
    assert g.count("hc-gibbs-out-of-range") == 4  # 两面板各一
    assert "超界" in g and "LOW" in g and "HIGH" in g


def test_provenance_badge_visible_on_charts():
    p = _prof("001", {"Ca": 60, "Mg": 10, "Na+K": 30},
              {"HCO3+CO3": 70, "SO4": 20, "Cl": 10},
              provenance_labels=["模拟记录", "Ca:未核实"])
    assert "含未核实/模拟/估算来源" in hi.render_piper_svg([p])
    assert "含未核实/模拟/估算来源" in hi.render_gibbs_svg([p])


def test_academic_csv_preserves_id_and_precision():
    import academic_charts_ext as ace
    rows = ace.profiles_to_rows([{"sample_id": "001",
                                  "mg": {"Ca": 0.123456789, "Na": 1.0}}])
    assert rows[0]["Sample"] == "001" and rows[0]["Ca"] == 0.123456789
    assert rows[0]["K"] == ""  # 缺失留空，不填数
