"""水化学分析与质控 HTML 报告生成器（自包含、可打印/另存为 PDF）。"""
from __future__ import annotations

from datetime import datetime
import html
from typing import Any

from hydrochem_insights import (assess_data_quality, render_cbe_balance_svg,
                               render_gibbs_svg, render_piper_svg)


def _fmt(val: float | None, fmt: str = ".2f") -> str:
    if val is None:
        return "—"
    return format(val, fmt)


def _badge(status: str) -> str:
    colors = {
        "合格": ("#dcfce7", "#166534"),
        "警告": ("#fef3c7", "#92400e"),
        "不合格": ("#fee2e2", "#991b1b"),
    }
    bg, fg = colors.get(status, ("#f1f5f9", "#334155"))
    return f'<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;background:{bg};color:{fg};">{html.escape(status or "未知")}</span>'


def build_html_report(
    *,
    project_name: str,
    batch_name: str,
    actor: str,
    profiles: list[dict[str, Any]],
    region: str = "",
    water_body: str = "地下水",
    qc_findings: list[dict[str, Any]] | None = None,
    ai_diagnosis: str = "",
    dual_verify: dict[str, Any] | None = None,
    dual_verify_batch: list[dict[str, Any]] | None = None,
    dual_verify_batch_runs: int | None = None,
    phreeqc_si: dict[str, Any] | None = None,
    object_id: str = "",
    revision_id: str = "",
    notice_lines: list[str] | None = None,
) -> str:
    """生成高颜值、自包含的 HTML 水化学分析报告，浏览器打开即可打印或另存为 PDF。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total = len(profiles)
    passed = sum(1 for p in profiles if p.get("status") == "合格")
    warned = sum(1 for p in profiles if p.get("status") == "警告")
    failed = sum(1 for p in profiles if p.get("status") == "不合格")
    pass_rate = (passed / total * 100.0) if total else 0.0
    dq = assess_data_quality(profiles, qc_findings)

    # 统计主要水化学类型
    type_counts: dict[str, int] = {}
    for p in profiles:
        wt = p.get("water_type") or "未知"
        type_counts[wt] = type_counts.get(wt, 0) + 1
    top_type = max(type_counts.items(), key=lambda x: x[1])[0] if type_counts else "—"

    piper_svg = render_piper_svg(profiles)
    gibbs_svg = render_gibbs_svg(profiles)
    cbe_svg = render_cbe_balance_svg(profiles)

    def _src_badge(source: str | None) -> str:
        if source == "实测":
            return '<span style="display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;background:#dcfce7;color:#166534;">实测</span>'
        if source == "估算":
            return '<span style="display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;background:#fef3c7;color:#92400e;">估算</span>'
        return '<span style="font-size:11px;color:#94a3b8;">缺失</span>'

    rows_html = []
    for p in profiles:
        gb = p.get("gb14848") or {}
        gb_text = html.escape(gb.get("summary") or "—")
        gb_color = "#166534" if gb.get("ok") is True else ("#b91c1c" if gb.get("ok") is False else "#64748b")
        tds_source = p.get("tds_source") or ("估算" if p.get("tds_estimated") else ("实测" if p.get("tds") is not None else None))
        ec_source = p.get("ec_source") or ("实测" if p.get("EC") is not None else None)
        rows_html.append(
            f"<tr>"
            f"<td><strong>{html.escape(p['sample_id'])}</strong></td>"
            f"<td>{html.escape(p.get('water_body') or water_body)}</td>"
            f"<td>{_badge(p.get('status', ''))}</td>"
            f"<td>{_fmt(p.get('cbe_pct'), '+.2f')}%</td>"
            f"<td>{_fmt(p.get('sum_cation'))}</td>"
            f"<td>{_fmt(p.get('sum_anion'))}</td>"
            f"<td><span style='font-weight:600;color:#0f172a;'>{html.escape(p.get('water_type', '—'))}</span></td>"
            f"<td>{_fmt(p.get('tds'), '.1f')} {_src_badge(tds_source)}</td>"
            f"<td>{_fmt(p.get('EC'), '.1f')} {_src_badge(ec_source)}</td>"
            f"<td>{_fmt(p.get('pH'), '.2f')}</td>"
            f"<td style='color:{gb_color};font-size:12px;'>{gb_text}</td>"
            f"</tr>"
        )

    qc_list = list(qc_findings or [])
    qc_section = ""
    if qc_list:
        non_pass = [f for f in qc_list if str(f.get("status") or "").lower() not in ("pass", "ok", "通过")]
        shown_qc = (non_pass or qc_list)[:30]
        qc_rows = "".join(
            f"<tr><td>{html.escape(str(f.get('rule_id', '')))}</td>"
            f"<td>{html.escape(str(f.get('sample_id', '')))}</td>"
            f"<td>{html.escape(str(f.get('status', '')))}</td>"
            f"<td>{html.escape(str(f.get('message', '')))}</td></tr>"
            for f in shown_qc
        )
        qc_section = f"""
        <section class="card">
          <h2>四、质量检查（QC）摘要</h2>
          <p class="muted">共 {len(qc_list)} 项检查记录，其中非通过/提示项 {len(non_pass)} 项（仅展示前 {len(shown_qc)} 项）。</p>
          <table>
            <thead><tr><th>规则</th><th>样品</th><th>状态</th><th>说明</th></tr></thead>
            <tbody>{qc_rows}</tbody>
          </table>
        </section>
        """

    ai_block = ""
    if ai_diagnosis.strip():
        paragraphs = "".join(
            f"<p>{html.escape(line)}</p>" if line.strip() else ""
            for line in ai_diagnosis.strip().splitlines()
        )
        ai_block = f"""
        <section class="card ai-card">
          <h2>三、DeepSeek AI 辅助诊断与成因解读</h2>
          <p class="muted">以下内容由 DeepSeek 基于本批已核验摘要生成，仅作为分析排查参考，不替代正式计算或水质评价结论。</p>
          <div class="ai-body">{paragraphs}</div>
        </section>
        """

    dual_block = ""
    if dual_verify and dual_verify.get("ok"):
        dv = dual_verify
        dual_block = f"""
        <section class="card" style="border-color:#c7d2fe;background:#eef2ff;">
          <h2>四、AI 独立演算与软件内核双重验证（样品：{html.escape(str(dv.get('sample_id', '')))}）</h2>
          <p class="muted">由 DeepSeek 仅根据原始离子浓度独立换算 meq/L 并计算 CBE，与软件确定性内核结果交叉比对。</p>
          <table>
            <thead><tr><th>指标</th><th>软件内核精确值</th><th>AI 独立演算值</th><th>绝对差值</th></tr></thead>
            <tbody>
              <tr><td>阳离子总量 ΣC (meq/L)</td><td>{_fmt(dv.get('sw_cat'))}</td><td>{_fmt(dv.get('ai_cat'))}</td><td>{_fmt(dv.get('diff_cat'))}</td></tr>
              <tr><td>阴离子总量 ΣA (meq/L)</td><td>{_fmt(dv.get('sw_ani'))}</td><td>{_fmt(dv.get('ai_ani'))}</td><td>{_fmt(dv.get('diff_ani'))}</td></tr>
              <tr><td>CBE (%)</td><td>{_fmt(dv.get('sw_cbe'), '+.2f')}%</td><td>{_fmt(dv.get('ai_cbe'), '+.2f')}%</td><td>{_fmt(dv.get('diff_cbe'))}%</td></tr>
              <tr><td>水化学类型</td><td>{html.escape(str(dv.get('sw_type', '—')))}</td><td>{html.escape(str(dv.get('ai_type', '—')))}</td><td>{html.escape(str(dv.get('verdict', '—')))}</td></tr>
            </tbody>
          </table>
        </section>
        """

    if dual_verify_batch:
        _cols = ['样品编号', '软件 ΣC', 'AI ΣC', 'ΔΣC', '软件 ΣA', 'AI ΣA', 'ΔΣA',
                 '软件 CBE%', 'AI CBE%', 'ΔCBE', '分级', 'CBE极差', '一致率%', '采用', '异常值排除', '结论']
        _rows = "".join(
            "<tr>" + "".join(
                f"<td>{html.escape(str(r.get(c))) if r.get(c) is not None else '—'}</td>" for c in _cols
            ) + "</tr>"
            for r in dual_verify_batch)
        _batch_n = dual_verify_batch_runs if isinstance(dual_verify_batch_runs, int) \
            and dual_verify_batch_runs > 0 else None
        _runs_phrase = f"独立演算 {_batch_n} 次" if _batch_n else "独立演算多次"
        if _batch_n and _batch_n >= 4:
            _excl_phrase = (f"；{_batch_n} 次整体不稳定时，允许排除 1 次异常值后以其余 "
                            f"{_batch_n - 1} 次按同一判据重判，排除情况在「采用」「异常值排除」"
                            "列标明，不静默处理。")
        else:
            _excl_phrase = "；不稳定或差异超限的中位数不予采用，原因在问题清单中逐项列明，不静默处理。"
        dual_block += f"""
        <section class="card" style="border-color:#c7d2fe;background:#eef2ff;">
          <h2>批量双重验证汇总（一键全部核算）</h2>
          <p class="muted">全批每个样品均由 DeepSeek 按原始值与 raw_unit {_runs_phrase}、取中位数后与软件内核比对；一致率% = 100 − min(|ΔCBE|, 5) / 5 × 100；分级：|ΔCBE| ≤ 0.2 一致、0.2–1.0 近似一致、&gt; 1.0 差异；中位数须过稳定性闸（ΣC/ΣA 相对极差 ≤ 3% 且 CBE 极差不超分档阈值）与差异闸才采用{_excl_phrase}</p>
          <table>
            <thead><tr>{''.join(f'<th>{c}</th>' for c in _cols)}</tr></thead>
            <tbody>{_rows}</tbody>
          </table>
        </section>
        """
        _prob = [r for r in dual_verify_batch
                 if str(r.get('采用', '')).startswith(('未采用', '未发送'))]
        if _prob:
            _prows = "".join(
                "<tr>"
                f"<td>{html.escape(str(r.get('样品编号', '—')))}</td>"
                f"<td>{_fmt(r.get('AI CBE%'), '+.2f')}</td>"
                f"<td>{_fmt(r.get('软件 CBE%'), '+.2f')}</td>"
                f"<td>{_fmt(r.get('ΔCBE'))}</td>"
                f"<td>{_fmt(r.get('CBE极差'))}</td>"
                f"<td>{html.escape(str(r.get('未采用原因', '') or '—'))}</td>"
                "</tr>"
                for r in _prob)
            dual_block += f"""
        <section class="card" style="border-color:#fecaca;background:#fef2f2;">
          <h2>批量双重验证 · 问题清单（中位数未采用 / 未发送）</h2>
          <p class="muted">以下样品的 AI 中位数未被采用为验证结论（AI 不稳定、差异·重点复核或单位缺失未发送），请逐项复核；判定以软件内核结果为准。</p>
          <table>
            <thead><tr><th>样品编号</th><th>AI 中位数 CBE (%)</th><th>软件 CBE (%)</th><th>ΔCBE</th><th>CBE 极差</th><th>未采用原因</th></tr></thead>
            <tbody>{_prows}</tbody>
          </table>
        </section>
        """

    si_block = ""
    if phreeqc_si and phreeqc_si.get("rows"):
        prov = phreeqc_si.get("provenance") or {}
        si_rows = "".join(
            "<tr>"
            f"<td>{html.escape(str(r.get('样品编号', '')))}</td>"
            f"<td>{_fmt(r.get('Calcite'), '.4f')}</td>"
            f"<td>{_fmt(r.get('Dolomite'), '.4f')}</td>"
            f"<td>{_fmt(r.get('Gypsum'), '.4f')}</td>"
            f"<td>{_fmt(r.get('Halite'), '.4f')}</td>"
            f"<td>{html.escape(str(r.get('标记') or ''))}</td>"
            "</tr>"
            for r in phreeqc_si["rows"])
        si_block = f'''
        <section class="card">
          <h2>饱和指数（PHREEQC 扩展计算，参考结果）</h2>
          <p class="muted">由 PHREEQC {html.escape(str(prov.get('version', '')))}（数据库 {html.escape(str(prov.get('database', 'phreeqc.dat')))}）对本批已核验数据计算，温度 {html.escape(str(prov.get('temperature_c', '')))} °C、pH 实测、pe = 4。SI 为参考结果，不进入审计链；异常标记阈值：方解石 |SI|&gt;1.5、白云石 |SI|&gt;2、石膏/岩盐 SI&gt;0。</p>
          <table>
            <thead><tr><th>样品编号</th><th>方解石 SI</th><th>白云石 SI</th><th>石膏 SI</th><th>岩盐 SI</th><th>异常标记</th></tr></thead>
            <tbody>{si_rows}</tbody>
          </table>
        </section>
        '''

    dq_notes = "".join(f"<li>{html.escape(n)}</li>" for n in dq["notes"])
    dq_remed = "".join(
        f"<li>【{html.escape(str(r.get('level', '')))}】{html.escape(str(r.get('text', '')))}</li>"
        for r in (dq.get("remediation") or []))
    dq_remed_block = (f'<p style="margin:10px 0 0;font-size:13px;"><strong>分级整改建议：</strong></p>'
                      f'<ul style="margin:6px 0 0 18px;font-size:13px;color:#334155;">{dq_remed}</ul>') if dq_remed else ""
    dq_block = f"""
    <section class="card">
      <h2>数据可用性与准确性评估</h2>
      <p><strong>综合评级：</strong><span style="color:#0369a1;font-weight:700;">{html.escape(dq['grade'])}</span>
      &nbsp;|&nbsp; <strong>准确性评分：</strong>{dq['accuracy_score']}/100
      &nbsp;|&nbsp; <strong>可用性评分：</strong>{dq['usability_score']}/100</p>
      <p class="muted">CBE 合格率：{dq['cbe_pass_rate']}% &nbsp;|&nbsp; 平均 |CBE|：{dq['mean_abs_cbe']}% &nbsp;|&nbsp; 最大 |CBE|：{dq['max_abs_cbe']}% &nbsp;|&nbsp; 主要八大离子覆盖率：{dq['ion_coverage_pct']}% &nbsp;|&nbsp; 实测 TDS 覆盖率：{dq['measured_tds_pct']}% &nbsp;|&nbsp; 实测 EC 覆盖率：{dq.get('measured_ec_pct', 0.0)}% &nbsp;|&nbsp; 系统偏差：{html.escape(dq['bias_direction'])} &nbsp;|&nbsp; QC 摘要：{html.escape(dq['qc_summary'])}</p>
      <ul style="margin:6px 0 0 18px;font-size:13px;color:#334155;">{dq_notes}</ul>
      {dq_remed_block}
    </section>
    """

    notice_html = ""
    if notice_lines:
        items = "".join(f"<li>{html.escape(line)}</li>" for line in notice_lines if line)
        notice_html = f'<div class="notice"><strong>声明与边界提示：</strong><ul>{items}</ul></div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>HydroChem 水化学分析报告 - {html.escape(project_name)}</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --accent:#0284c7; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:28px 18px 48px; background:var(--bg); color:var(--text);
         font-family:"PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif; line-height:1.6; }}
  .container {{ max-width:1080px; margin:0 auto; }}
  .hero {{ background:linear-gradient(135deg,#0f172a 0%,#0369a1 100%); color:#fff; border-radius:14px;
           padding:26px 30px; margin-bottom:20px; display:flex; justify-content:space-between; align-items:flex-start; gap:16px; }}
  .hero h1 {{ margin:0 0 6px; font-size:24px; letter-spacing:0.3px; }}
  .hero .meta {{ font-size:13px; color:#bae6fd; }}
  .print-btn {{ background:#ffffff; color:#0369a1; border:none; border-radius:8px; padding:9px 16px; font-size:13px;
                font-weight:700; cursor:pointer; white-space:nowrap; }}
  .print-btn:hover {{ background:#e0f2fe; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); gap:12px; margin-bottom:20px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px 16px; }}
  .kpi .label {{ font-size:12px; color:var(--muted); }}
  .kpi .value {{ font-size:22px; font-weight:700; margin-top:4px; color:var(--text); }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:20px 22px; margin-bottom:18px; }}
  .card h2 {{ margin:0 0 12px; font-size:17px; border-left:4px solid var(--accent); padding-left:10px; }}
  .ai-card {{ border-color:#bae6fd; background:#f0f9ff; }}
  .ai-body p {{ margin:6px 0; font-size:14px; color:#1e293b; }}
  .muted {{ font-size:12.5px; color:var(--muted); margin:0 0 12px; }}
  .charts {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(380px,1fr)); gap:16px; align-items:start; }}
  .chart-box {{ text-align:center; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:9px 10px; border-bottom:1px solid var(--border); }}
  th {{ background:#f8fafc; font-weight:600; color:#334155; }}
  .notice {{ background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:12px 16px; font-size:12.5px; color:#92400e; margin-bottom:18px; }}
  .notice ul {{ margin:6px 0 0 18px; padding:0; }}
  .footer {{ text-align:center; font-size:12px; color:var(--muted); margin-top:24px; }}
  @media print {{
    body {{ background:#fff; padding:0; }}
    .print-btn {{ display:none; }}
    .card, .kpi {{ break-inside:avoid; }}
  }}
</style>
</head>
<body>
<div class="container">
  <header class="hero">
    <div>
      <h1>💧 HydroChem 水化学分析与质控报告</h1>
      <div class="meta">项目：{html.escape(project_name)} &nbsp;|&nbsp; 批次：{html.escape(batch_name)} &nbsp;|&nbsp; 地区：{html.escape(region or '未指定')} &nbsp;|&nbsp; 水体类型：{html.escape(water_body)} &nbsp;|&nbsp; 操作者：{html.escape(actor)} &nbsp;|&nbsp; 生成时间：{now_str}</div>
    </div>
    <button class="print-btn" onclick="window.print()">🖨️ 打印 / 另存为 PDF</button>
  </header>

  {notice_html}

  <section class="kpi-grid">
    <div class="kpi"><div class="label">分析样品总数</div><div class="value">{total}</div></div>
    <div class="kpi"><div class="label">CBE 合格率</div><div class="value" style="color:#059669;">{pass_rate:.1f}% <span style="font-size:13px;color:#64748b;">({passed}/{total})</span></div></div>
    <div class="kpi"><div class="label">准确性 / 可用性</div><div class="value" style="font-size:18px;color:#0284c7;">{dq['accuracy_score']} / {dq['usability_score']}</div></div>
    <div class="kpi"><div class="label">主导水化学类型</div><div class="value" style="font-size:17px;">{html.escape(top_type)}</div></div>
  </section>

  {dq_block}

  <section class="card">
    <h2>一、水化学专业图件</h2>
    <p class="muted">所有图件基于已核验数据实时绘制（鼠标悬停数据点可查看样品编号与指标详情）。</p>
    <div class="charts">
      <div class="chart-box">{piper_svg}</div>
      <div class="chart-box">{gibbs_svg}</div>
    </div>
    <div class="chart-box" style="margin-top:16px;">{cbe_svg}</div>
  </section>

  <section class="card">
    <h2>二、样品水化学指标与标准参考明细</h2>
    <p class="muted">舒卡列夫分类按主要阴阳离子毫克当量 ≥25% 规则确定；国标参考按每个样品的水体类型匹配（地下水 GB/T 14848-2017 III类、地表水 GB 3838-2002 III类、饮用水 GB 5749-2022），仅作快速筛查参考，不替代正式评价。TDS/EC 徽章区分实测（来自导入表）与估算（缺实测时按离子总和近似，仅 TDS）。</p>
    <div style="overflow-x:auto;">
      <table>
        <thead>
          <tr><th>样品编号</th><th>水体类型</th><th>CBE 判定</th><th>CBE (%)</th><th>ΣC (meq/L)</th><th>ΣA (meq/L)</th><th>舒卡列夫类型</th><th>TDS (mg/L)</th><th>EC (µS/cm)</th><th>pH</th><th>国标参考（按水体类型）</th></tr>
        </thead>
        <tbody>{''.join(rows_html)}</tbody>
      </table>
    </div>
  </section>

  {ai_block}
  {dual_block}
  {si_block}
  {qc_section}

  <footer class="footer">
    HydroChem DataLab &nbsp;·&nbsp; 结果对象 ID：{html.escape(object_id or '—')} &nbsp;·&nbsp; 项目修订版本：{html.escape(revision_id or '—')}
  </footer>
</div>
</body>
</html>"""
