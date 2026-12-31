"""Four clear tasks; all scientific writes remain explicit audited commands."""
from __future__ import annotations

import copy
from contextlib import contextmanager
import html
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import streamlit as st
import streamlit.components.v1 as components
from openpyxl.utils import get_column_letter

from application import storage
from core.reporting_basis import (BASIS_SENSITIVE_IONS, allowed_bases, basis_label,
                                  resolve_declaration_basis)
from application.errors import ValidationError
from application.preparation_codecs import load_report, load_cleaning
from batch5.export_service import ExportService, windows_export_length
from batch5.export_dependencies import content_status, semantic_identity as export_identity
import deepseek_service as ds
from error_messages import humanize_error
from hydrochem_insights import (assess_data_quality, extract_sample_profiles,
    render_cbe_balance_svg, render_gibbs_svg, render_piper_svg,
    resolve_cbe_thresholds, share_precheck_text)
from derived_binding import (classify as derived_classify, derived_key,
    historical_session_records, input_key as derived_input_key, make_binding,
    qc_identity as derived_qc_identity, si_identity as derived_si_identity,
    wrap_record as derived_wrap)
from phreeqc_si_ext import si_current_options
from quality_codecs import load_quality, load_diagnostics
from quality_dependencies import artifact_current as quality_current
from quality_service import QualityService
from report_generator import build_html_report
from water_rules import (DEFAULT_RULES, MATCH_TYPES, STANDARD_BY_WATER_BODY, WATER_BODY_TYPES,
    inherit_overrides, merge_scoped_overrides, normalize_overrides, normalize_rules,
    resolve_water_bodies, scoped_overrides, summarize_water_bodies, validate_rules)
from workspace_runtime import (VerifiedViewCache, preparation, input_columns, pending_axes,
    selected_cbe, qc_review_status, batch_label, snapshot_table, save_structure, declare_inputs,
    prepare_inputs, create_demo_file, read_local_preferences, write_local_preferences, save_export_to_folder,
    stage_uploaded_file, local_preferences_corrupt)

APP_HOME = Path(__file__).resolve().parents[2]
# Program resources are fixed. Data paths are resolved once per process, so
# navigation and Streamlit reruns cannot replace an active preference store.
PROGRAM_HOME = Path(__file__).resolve().parents[2]
LOGO_PATH = Path(__file__).resolve().parent / 'assets' / 'hydrochem_logo.png'
_DATA_HOME = (Path(os.environ['HYDROCHEM_DATA_HOME']).resolve()
              if os.environ.get('HYDROCHEM_DATA_HOME') else None)
PREFERENCES = (_DATA_HOME or APP_HOME) / 'local_preferences.json'
DEFAULT_PROJECTS = Path.home() / 'Documents' / 'Codex' / 'HydroChemProjects'
DEFAULT_EXPORTS = Path.home() / 'Documents' / 'Codex' / 'HydroChemExports'


def _default_dirs():
    # Only the launcher's own store inherits its private data directories.
    if _DATA_HOME and PREFERENCES == _DATA_HOME / 'local_preferences.json':
        return _DATA_HOME / 'projects', _DATA_HOME / 'exports'
    return DEFAULT_PROJECTS, DEFAULT_EXPORTS


PROJECTS, EXPORTS = _default_dirs()
#: 用户选定父目录后，软件在其下自动建立的总文件夹名与两个子目录名。
DATA_ROOT_DIRNAME = 'HydroChem数据'
DATA_ROOT_PROJECTS_SUBDIR = '项目'
DATA_ROOT_EXPORTS_SUBDIR = '导出'
_DATA_ROOT_KEY = 'data_root'


def _software_reference(profile):
    """批 17：程序内核参考值（样品/总量/CBE/逐离子 meq），供 AI
    演算机械对账；AI 只是多双眼睛核对，永无正式写入权。"""
    return {
        'sample_id': profile.get('sample_id'),
        'sum_cation_meq': profile.get('sum_cation'),
        'sum_anion_meq': profile.get('sum_anion'),
        'cbe_pct': profile.get('cbe_pct'),
        'ions': [{'ion': i.get('ion'), 'meq_per_l': i.get('meq_per_l')}
                 for i in (profile.get('raw_ions') or [])],
    }


def get_data_root():
    """读取已持久化的自定义数据根目录（「HydroChem数据」总文件夹路径）；
    未设置或读取失败时返回 None（回退默认位置）。设置存放在本地偏好文件
    （PREFERENCES，位于程序目录之外的运行时位置）中，与导航登记同处保存。"""
    try:
        raw = read_local_preferences(PREFERENCES).get(_DATA_ROOT_KEY)
    except Exception:
        return None
    return Path(raw) if raw else None


def resolve_data_dirs():
    """当前生效的 (PROJECTS, EXPORTS)：设了自定义根目录时为
    (<根>/项目, <根>/导出)；未设置时为默认位置（与 v4.3 之前完全一致）。"""
    root = get_data_root()
    if root is not None:
        return root / DATA_ROOT_PROJECTS_SUBDIR, root / DATA_ROOT_EXPORTS_SUBDIR
    return _default_dirs()


def apply_data_root():
    """把模块级 PROJECTS/EXPORTS 同步到当前设置。未设置自定义根目录时
    不触碰全局量——保持默认行为，也兼容测试对 PROJECTS/EXPORTS 的替换。"""
    global PROJECTS, EXPORTS
    root = get_data_root()
    if root is not None:
        PROJECTS, EXPORTS = root / DATA_ROOT_PROJECTS_SUBDIR, root / DATA_ROOT_EXPORTS_SUBDIR


def set_data_root(parent_dir):
    """在用户选定的父目录下建立「HydroChem数据」总文件夹（内含「项目」
    「导出」两个子目录），逐个子目录做可写性校验，通过后把总文件夹路径
    持久化为数据根目录并立即生效，返回总文件夹路径。路径为空、建夹或
    写入校验失败时抛异常，由界面给出明确报错，原有设置不被改动。"""
    global PROJECTS, EXPORTS
    parent_text = str(parent_dir or '').strip()
    if not parent_text:
        raise ValidationError('请先填写或选择父目录')
    # 批 11：偏好文件损坏先拒绝，不建夹不改设置，原文件保留。
    corrupt = local_preferences_corrupt(PREFERENCES)
    if corrupt:
        raise ValidationError('本地偏好文件已损坏，未更改数据保存位置：' + corrupt
                              + '。请修复或手动删除该文件后重试。')
    root = Path(parent_text).expanduser() / DATA_ROOT_DIRNAME
    projects = root / DATA_ROOT_PROJECTS_SUBDIR
    exports = root / DATA_ROOT_EXPORTS_SUBDIR
    try:
        projects.mkdir(parents=True, exist_ok=True)
        exports.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValidationError(f'数据文件夹无法建立（路径冲突或不可写），已有设置未被改动：{exc}') from exc
    for folder in (projects, exports):
        if not folder.is_dir():
            raise ValidationError(f'路径冲突：{folder} 已存在且不是文件夹，已有设置未被改动')
        # 排他创建唯一探针文件：同名既有文件/其他服务配置/历史
        # 项目一律不覆盖不删除，只清理自己刚创建的探针。
        probe = folder / ('.hydrochem_write_test_' + uuid4().hex)
        try:
            with probe.open('xb') as fh:
                fh.write(b'ok')
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            raise ValidationError(f'数据文件夹不可写，已有设置未被改动：{folder}（{exc}）') from exc
        finally:
            probe.unlink(missing_ok=True)
    prefs = read_local_preferences(PREFERENCES)
    prefs[_DATA_ROOT_KEY] = str(root)
    write_local_preferences(PREFERENCES, prefs)
    PROJECTS, EXPORTS = projects, exports
    return root


def effective_dirs_label() -> str:
    """R12：实际生效目录说明（新建/重开/失败时以此为准，不写死默认路径）。"""
    projects, exports = resolve_data_dirs()
    root = get_data_root()
    kind = '自定义数据根目录' if root else '默认位置'
    return (f'{kind}：项目目录 {projects}；导出目录 {exports}')


def clear_data_root():
    """恢复默认位置：清除自定义根目录设置，并把 PROJECTS/EXPORTS 复位
    为默认常量。已有项目文件不做任何移动或删除。"""
    global PROJECTS, EXPORTS
    prefs = read_local_preferences(PREFERENCES)
    if _DATA_ROOT_KEY in prefs:
        prefs.pop(_DATA_ROOT_KEY)
        write_local_preferences(PREFERENCES, prefs)
    PROJECTS, EXPORTS = _default_dirs()


def pick_folder_dialog():
    """弹系统原生文件夹选择框：软件在本机桌面运行时，服务端进程与桌面
    同机，可用 tkinter 的 filedialog.askdirectory 弹原生对话框。
    tkinter 不可用、无显示环境或用户取消时一律返回 None，绝不抛异常——
    界面据此静默回退为手动输入路径。"""
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        try:
            root.withdraw()
            try:
                root.attributes('-topmost', True)
            except Exception:
                pass
            chosen = filedialog.askdirectory(title='选择数据保存位置（父目录）')
        finally:
            root.destroy()
        return chosen or None
    except Exception:
        return None
TABS = ['1  导入数据', '2  核对输入', '3  计算 CBE', '4  结果与导出']


@contextmanager
def _doc_section():
    """Document-flow section wrapper (v3): a hairline rule, then flat
    content. Replaces the bordered card containers; the section heading
    is rendered by the first statement inside the block, unchanged."""
    st.divider()
    yield


@contextmanager
def _flat():
    """Plain grouping that keeps indentation/widget order, no box."""
    yield


def _steps_html(current_idx):
    """Four-step progress indicator (v4 visual layer, display only).

    Steps before ``current_idx`` are checked, the current step is
    highlighted; no buttons, no state reads or writes.
    """
    parts = ['<div class="hc-steps">']
    for i, name in enumerate(['导入数据', '核对输入', '计算 CBE', '结果与导出']):
        if i < current_idx:
            cls, mark = ' done', '✓'
        elif i == current_idx:
            cls, mark = ' now', str(i + 1)
        else:
            cls, mark = '', str(i + 1)
        parts.append(f'<div class="hc-step{cls}"><div class="hc-step-dot">{mark}</div>'
                     f'<div class="hc-step-name">{name}</div></div>')
        if i < 3:
            parts.append('<div class="hc-step-line%s"></div>'
                         % (' todo' if i >= current_idx else ''))
    parts.append('</div>')
    return ''.join(parts)


def _score_ring(score, label, color):
    """Inline SVG progress ring for a 0-100 score (display only)."""
    try:
        val = float(score)
    except (TypeError, ValueError):
        val = 0.0
    val = max(0.0, min(100.0, val))
    circ = 2 * 3.14159265 * 26
    dash = circ * val / 100.0
    shown = f'{val:g}'
    return (f'<div class="hc-ring"><svg width="72" height="72" viewBox="0 0 72 72">'
            f'<circle cx="36" cy="36" r="26" fill="none" stroke="rgba(110,145,170,.25)" stroke-width="7"/>'
            f'<circle cx="36" cy="36" r="26" fill="none" stroke="{color}" stroke-width="7" '
            f'stroke-linecap="round" stroke-dasharray="{dash:.1f} {circ:.1f}" '
            f'transform="rotate(-90 36 36)"/>'
            f'<text x="36" y="41" text-anchor="middle" font-size="17" font-weight="700" '
            f'fill="#17384c">{shown}</text></svg>'
            f'<div class="hc-ring-cap">{label} / 100</div></div>')


def _tile_html(label, value, sub=''):
    """One frosted-glass highlight tile (display only)."""
    value_html = f'<div class="hc-tile-value">{value}</div>' if value else ''
    sub_html = f'<div class="hc-tile-sub">{sub}</div>' if sub else ''
    return (f'<div class="hc-tile"><div class="hc-tile-label">{label}</div>'
            f'{value_html}{sub_html}</div>')


_WB_COLORS = {'地下水': '#0e7490', '地表水': '#2563eb', '饮用水': '#f59e0b'}


def _donut_svg(counts):
    """Inline SVG donut of water-body counts (display only)."""
    total = sum(counts.values())
    if total <= 0:
        return ''
    circ = 2 * 3.14159265 * 40
    segs = []
    offset = 0.0
    for name in ('地下水', '地表水', '饮用水'):
        n = counts.get(name, 0)
        if n <= 0:
            continue
        frac = n / total
        segs.append(
            f'<circle cx="55" cy="55" r="40" fill="none" stroke="{_WB_COLORS[name]}" '
            f'stroke-width="15" stroke-dasharray="{frac * circ:.1f} {circ:.1f}" '
            f'stroke-dashoffset="{-offset:.1f}" transform="rotate(-90 55 55)"/>')
        offset += frac * circ
    legend = ''.join(
        f'<div style="margin:.18rem 0;"><span style="display:inline-block;width:.6rem;'
        f'height:.6rem;border-radius:50%;background:{_WB_COLORS[name]};'
        f'margin-right:.4rem;"></span>{name} · {counts.get(name, 0)} 个</div>'
        for name in ('地下水', '地表水', '饮用水'))
    return ('<div style="display:flex;align-items:center;gap:1.2rem;flex-wrap:wrap;'
            'margin:.4rem 0 .2rem;">'
            f'<svg width="110" height="110" viewBox="0 0 110 110">{"".join(segs)}'
            f'<text x="55" y="61" text-anchor="middle" font-size="17" font-weight="700" '
            f'fill="#17384c">{total}</text></svg>'
            f'<div>{legend}</div></div>')


def cbe_bars_caption(pass_limit, warn_limit) -> str:
    """R07：偏差一览说明用当前 CBE 结果阈值，不写死 ±5%。"""
    return ('**CBE 偏差一览**（横条长度按 |CBE| 比例，竖线为 0 与 '
            f'±{float(pass_limit):g}% 参考线；判级：合格 '
            f'|CBE|≤{float(pass_limit):g}%、警告 ≤{float(warn_limit):g}%）')


def anonymous_report_precheck(report_html, profiles, *, project_title="",
                              project_path="", region="",
                              batch_filename="", actor="", object_id="",
                              revision_id=""):
    """R10 工作台下载入口预检：样品编号分区判定，项目/批次/操作人/
    地区/对象/修订即使很短亦按长标识整文检查。"""
    regions = region if isinstance(region, (list, tuple)) else [region]
    long_ids = [project_title or "",
                Path(project_path or "").name if project_path else "",
                *regions, batch_filename or "", actor or "",
                object_id or "", revision_id or ""]
    return share_precheck_text(
        report_html,
        [str(p.get('sample_id', '')) for p in profiles],
        long_identifiers=[i for i in long_ids if i])


def _cbe_bars_html(frame, pass_limit=None):
    """Diverging CBE bar list (display only; the dataframe is untouched)."""
    vals = []
    for sid, row in frame.iterrows():
        try:
            v = float(row['cbe_pct'])
        except (TypeError, ValueError):
            continue
        vals.append((str(sid), v, str(row.get('status', ''))))
    if not vals:
        return ''
    scale = max(10.0, max(abs(v) for _, v, _ in vals))
    colors = {'合格': '#10b981', '警告': '#f59e0b', '不合格': '#ef4444'}
    # R07：参考线用当前 CBE 结果合格阈值（frame attrs 或显式传入）
    if pass_limit is None:
        _attrs = getattr(frame, 'attrs', {}) or {}
        _th = _attrs.get('cbe_thresholds') or {}
        pass_limit, _warn = resolve_cbe_thresholds(
            [], _th.get('pass_limit_pct'), _th.get('warn_limit_pct'))
    ref = float(pass_limit) / scale * 50.0
    parts = ['<div style="margin:.3rem 0 .6rem;">']
    for sid, v, status in vals:
        w = abs(v) / scale * 50.0
        left = 50.0 if v >= 0 else 50.0 - w
        color = colors.get(status, '#64748b')
        parts.append(
            '<div style="display:flex;align-items:center;gap:.6rem;margin:.22rem 0;">'
            f'<div style="width:5.4rem;text-align:right;font-size:.85rem;">{html.escape(sid)}</div>'
            '<div style="position:relative;flex:1;height:13px;'
            'background:rgba(110,145,170,.14);border-radius:4px;">'
            f'<div style="position:absolute;top:0;bottom:0;left:{50.0 - ref:.1f}%;'
            'width:1px;background:rgba(90,110,130,.55);"></div>'
            f'<div style="position:absolute;top:0;bottom:0;left:{50.0 + ref:.1f}%;'
            'width:1px;background:rgba(90,110,130,.55);"></div>'
            '<div style="position:absolute;top:0;bottom:0;left:50%;width:1px;'
            'background:rgba(90,110,130,.8);"></div>'
            f'<div style="position:absolute;top:2px;height:9px;left:{left:.1f}%;'
            f'width:{w:.1f}%;background:{color};border-radius:3px;"></div>'
            '</div>'
            f'<div style="width:4.2rem;font-size:.85rem;">{v:+.1f}%</div></div>')
    parts.append('</div>')
    return ''.join(parts)


# 批 06：声明性质与核实状态分开——选「原始实测」是声明，不等于已独立
# 核实；正式核对记录保存后才标实测，批准使用不等于依据核实。
NATURES = {'请选择来源性质': None, '原始实测（声明为实测，且没有公式）': 'measured',
           '外部处理结果（批准使用，依据未独立核实）': 'external',
           '模拟 / 测试数据（非实测）': 'synthetic'}
COLUMN_NATURES = {'跟随本批共同来源': None, '原始实测（声明）': 'measured',
                  '公式派生 / 外部处理（批准使用，未独立核实）': 'external',
                  '模拟 / 测试数据（非实测）': 'synthetic'}
_NATURE_LABEL = {'measured': '声明为实测', 'formula_derived': '公式派生',
                 'unverified': '未核实', None: '待核对'}


def revoke_download_ready(session_state):
    """R08：下载预检失败撤销本次就绪状态，旧 ZIP/回执按钮不再显示。

    只清会话内的就绪标记，不删历史导出文件与本地保存记录。
    """
    return session_state.pop('workspace_download', None) is not None


def provenance_summary(prep, adopted_columns=(), approved_columns=()):
    """溯源状态汇总（纯展示推导，只读已核验状态，不新增任何判定逻辑）。

    供顶部状态胶囊与导出前自查清单共用。返回 None 表示尚无输入列。
    待补齐项 = 指标/单位/来源三轴中尚未正式确认者；已登记/已批准的
    外部处理列不重复计入「来源待确认」，单列说明其未独立核实状态。
    """
    cols = input_columns(prep)
    if not cols:
        return None
    adopted = set(adopted_columns)
    approved = set(approved_columns)
    external_idx = adopted | approved
    axis_labels = {'metric': '指标', 'unit': '单位', 'source_nature': '来源'}
    pending = []
    for d in cols:
        for axis, label in axis_labels.items():
            if d['effective'].get(axis) is None:
                if axis == 'source_nature' and d['column_index'] in external_idx:
                    continue
                pending.append(f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：{label}待确认")
    items = list(pending)
    for d in cols:
        if d['column_index'] in approved:
            items.append(f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：外部处理结果（已批准用于计算），修正依据未独立核实")
        elif d['column_index'] in adopted:
            items.append(f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：外部处理结果（已登记），修正依据未独立核实")
    for d in cols:
        if d['column_index'] in external_idx:
            continue
        nature = d['effective'].get('source_nature')
        if nature == 'formula_derived':
            items.append(f"{d['column_letter']} · {d['metric_selection'] or '未映射'}：公式派生（非实测，不计入实测覆盖率）")
    if pending:
        label, level = f"溯源待补齐 · 缺 {len(pending)} 项声明/核实", 'pending'
    elif external_idx:
        label, level = '外部处理 · 依据未独立核实', 'warn'
    elif all(d['effective'].get('source_nature') == 'measured' for d in cols):
        label, level = '原始实测 · 声明已确认', 'ok'
    else:
        label, level = '声明已确认 · 含公式派生列', 'ok'
    return {'label': label, 'level': level, 'items': items,
            'pending_count': len(pending),
            'external_count': sum(1 for d in cols if d['column_index'] in external_idx),
            'total': len(cols)}


def provenance_for_batch(batch, project_id, batch_id):
    """当前批次的溯源汇总；外部登记/批准列集合按页面 6 的同一口径推导。

    展示专用：任何推导异常都退化为 None，绝不阻断工作台主流程。
    """
    try:
        prep = preparation(batch)
        adopted, approved = (), ()
        try:
            from ui_external_inputs import registered_columns
            from ui_approved_calculation import current_authorizations
            adopted = registered_columns(prep, project_id, batch_id)
            approved = {c for g in current_authorizations(prep, project_id, batch_id)
                        for c in g['columns']}
        except Exception:
            pass
        return provenance_summary(prep, adopted, approved)
    except Exception:
        return None


def preferences(ctx):
    return {k: ctx.get(k) for k in ('project_path', 'project_id', 'actor', 'batch_id', 'workspace_tab', 'workspace_title', 'synthetic_sources', 'last_opened_at', 'region', 'water_body', 'water_body_rules', 'water_body_overrides')}


def remember(ctx):
    # Optional application navigation state; project data is never written here.
    try:
        previous = read_local_preferences(PREFERENCES)
        registry = previous.get('workspaces', {})
        current = preferences(ctx)
        if ctx.get('project_id'):
            current['last_opened_at'] = datetime.now().isoformat(timespec='seconds')
            registry[ctx['project_id']] = {**registry.get(ctx['project_id'], {}), **current}
            st.query_params['workspace'] = ctx['project_id']
        else:
            st.query_params.pop('workspace', None)
        payload = {'last': current, 'workspaces': registry}
        if previous.get(_DATA_ROOT_KEY):
            payload[_DATA_ROOT_KEY] = previous[_DATA_ROOT_KEY]
        write_local_preferences(PREFERENCES, payload)
    except OSError:
        st.caption('本次导航未记住；项目已经保存的内容不受影响。')


def go(ctx, tab):
    ctx['workspace_tab'] = TABS[tab]
    st.session_state['workspace_next_tab'] = TABS[tab]
    remember(ctx)
    st.rerun()


def action(ctx, label, fn, *, tab=None, batch_id=None):
    cache = st.session_state['workspace_cache']
    cache.clear()
    try:
        with st.status(label, expanded=True) as status:
            result = fn()
            blocked = getattr(result, 'outcome', None) == 'blocked'
            status.update(label='操作被门禁阻断，已保留记录' if blocked else '已完成并保存',
                          state='error' if blocked else 'complete', expanded=False)
        if batch_id:
            ctx['batch_id'] = batch_id
            st.session_state['workspace_next_batch'] = (ctx['project_id'], batch_id)
        if getattr(result, 'revision_id', None):
            ctx['last_read_revision'] = result.revision_id
        ctx['workspace_notice'] = ('计算被门禁阻断，尚无可用的新结果。请查看问题说明。' if blocked else label.removeprefix('正在') + '：已保存。')
        ctx['workspace_notice_kind'] = 'warning' if blocked else 'success'
        if tab is not None:
            ctx['workspace_tab'] = TABS[tab]
            # Navigation widget was already constructed in this run.
            st.session_state['workspace_next_tab'] = TABS[tab]
        remember(ctx)
        st.rerun()
    except Exception as exc:
        st.error('本次操作未完成：' + humanize_error(str(exc)))
        st.info('已保存的前序步骤仍保留。未成功的步骤不会显示为完成，请按提示核对后重试。')
    finally:
        cache.clear()


def adopt(ctx, service, actor, *, saved=None):
    view = service.get_project_view()
    if view.state is None or not view.writes_allowed:
        raise ValidationError('；'.join(view.blockers) or '项目证据不可核验')
    saved = saved or {}
    if saved.get('project_id') not in (None, view.project_id):
        raise ValidationError('最近项目登记与实际项目身份不一致，请核对原件')
    batches = view.state['batches']
    bid = saved.get('batch_id')
    if bid not in batches:
        bid = next(iter(batches)) if len(batches) == 1 else None
    tab = saved.get('workspace_tab')
    tab = tab if tab in TABS else TABS[0]
    ctx.clear()
    ctx.update(project_path=str(view.path), project_id=view.project_id, actor=actor,
               batch_id=bid, last_read_revision=view.revision_id, drafts={},
               workspace_tab=tab, workspace_title=saved.get('workspace_title'),
               synthetic_sources=saved.get('synthetic_sources'),
               region=saved.get('region') or '',
               water_body=saved.get('water_body') if saved.get('water_body') in WATER_BODY_TYPES else '地下水',
               water_body_rules=normalize_rules(saved.get('water_body_rules')) if saved.get('water_body_rules') is not None else None,
               water_body_overrides=normalize_overrides(saved.get('water_body_overrides')))
    st.session_state['workspace_next_tab'] = tab
    st.session_state['workspace_next_batch'] = (view.project_id, bid)
    st.session_state['workspace_cache'].clear()
    remember(ctx)


def render_recent(ctx):
    registry = read_local_preferences(PREFERENCES).get('workspaces', {})
    recent = [(pid, p) for pid, p in registry.items()
              if isinstance(p, dict) and p.get('project_path') and p.get('actor')
              and not p.get('hidden_from_recent')]
    if not recent:
        return
    recent = sorted(reversed(recent), key=lambda item: item[1].get('last_opened_at') or '', reverse=True)
    st.subheader('最近项目 · 继续上次工作')
    st.caption('返回首页或切换项目不会删除已保存的数据和结果。选择原项目继续，无需重新导入。')
    for pid, saved in recent[:8]:
        with _doc_section():
            name = saved.get('workspace_title') or Path(saved['project_path']).name
            st.write('**' + name + '**')
            st.caption('上次步骤：' + (saved.get('workspace_tab') or '导入数据') +
                       ' · 操作者：' + saved['actor'])
            st.caption('保存位置：' + saved['project_path'])
            available = Path(saved['project_path']).is_dir()
            if not available:
                st.warning('保存位置暂不可用；未删除登记，请检查文件夹位置。')
            if st.button('继续处理', key='resume_workspace:' + pid, type='primary', disabled=not available):
                try:
                    with st.spinner('正在核验并恢复已保存的项目…'):
                        adopt(ctx, QualityService(saved['project_path'], actor=saved['actor']),
                              saved['actor'], saved={**saved, 'project_id': pid})
                    st.rerun()
                except Exception as exc:
                    st.error('项目未能恢复：' + str(exc))
                    st.info('未自动迁移或重算，请保留原件。')


def render_data_root_setting(ctx):
    """首页「数据保存位置」设置卡（v4.3）。未设置过时引导用户选父目录，
    软件自动在其下建立「HydroChem数据」总文件夹；已设置时显示当前数据
    位置，并可更改或恢复默认。更改只影响之后新建的项目与导出，已有项目
    仍在原位置、不会自动移动（界面文案明示）。"""
    # 对话框/快捷按钮回填输入框：须在输入控件实例化之前写入 session_state
    _pending = st.session_state.pop('data_root_pending', None)
    if _pending is not None:
        st.session_state['data_root_parent'] = _pending
    root = get_data_root()
    if root is not None and 'data_root_parent' not in st.session_state:
        st.session_state['data_root_parent'] = str(root.parent)
    with _doc_section():
        st.subheader('数据保存位置')
        if root is None:
            st.write('新项目与导出文件现在保存在默认位置（' + effective_dirs_label() + '）。'
                     '你也可以指定一个位置：选好父目录后，软件会自己在里面建一个'
                     '「HydroChem数据」文件夹（内含「项目」「导出」两个子文件夹），'
                     '之后新建的项目和导出都放进去，用完时整个文件夹删掉即可。')
        else:
            st.write('当前数据位置：**' + str(root) + '**')
            st.caption('新建项目放在「项目」子文件夹，导出写入「导出」子文件夹。'
                       '「最近项目」按登记的绝对路径打开，不受位置设置影响。')
        _notice = st.session_state.pop('data_root_notice', None)
        if _notice:
            st.info(_notice)
        with st.expander('更改数据保存位置' if root is not None else '设置数据保存位置',
                         expanded=root is None):
            st.text_input('父目录（软件将在其下建立「HydroChem数据」文件夹）',
                          key='data_root_parent',
                          placeholder='选择可写的本机文件夹')
            _pick_col, _desk_col = st.columns(2)
            if _pick_col.button('📁 选择文件夹…', key='data_root_pick', width='stretch'):
                _picked = pick_folder_dialog()
                if _picked:
                    st.session_state['data_root_pending'] = _picked
                else:
                    st.session_state['data_root_notice'] = ('没有选到文件夹：当前环境可能无法弹出系统对话框，'
                                                            '请手动填写父目录路径，或使用「使用桌面」。')
                st.rerun()
            if _desk_col.button('使用桌面', key='data_root_desktop', width='stretch'):
                st.session_state['data_root_pending'] = str(Path.home() / 'Desktop')
                st.rerun()
            if st.button('在此建立「HydroChem数据」文件夹并使用', type='primary',
                         key='data_root_apply', width='stretch'):
                try:
                    _new_root = set_data_root(st.session_state.get('data_root_parent', ''))
                    st.session_state['data_root_notice'] = '数据保存位置已设为：' + str(_new_root)
                    st.rerun()
                except Exception as exc:
                    st.error('数据保存位置未能设置：' + str(exc))
                    st.info('请确认父目录存在且可写，或换一个位置重试。已有设置未被改动。')
            st.caption('更改位置只影响之后新建的项目与导出；已有项目仍在原位置，不会自动移动。'
                       '若切换位置后暂时找不到默认位置的项目，可点下方「恢复默认位置」回到默认位置。')
            if root is not None and st.button('恢复默认位置', key='data_root_reset'):
                clear_data_root()
                st.session_state['data_root_notice'] = (
                    '已恢复默认位置。' + effective_dirs_label())
                st.rerun()


def _fits_new_project(root):
    # A corrected CBE needs the longest standard path for a new project.
    member = 'batches/' + '0' * 36 + '/cbe/corrected_precise.json'
    return os.name != 'nt' or windows_export_length(root.absolute(), [member]) < 260


def suggest_project_path(folder, category):
    stamp = datetime.now().strftime('%m%d_%H%M%S')
    if category == 'demo':
        name = 'demo_' + stamp + '_' + uuid4().hex[:4]
        compact = 'demo_'
    else:
        name = 'project_' + stamp
        compact = 'p_'
    proposed = folder / name
    if _fits_new_project(proposed):
        return proposed
    # Only the suggested leaf is shortened. Never change a user-specified
    # folder, move an existing project or abbreviate the evidence names.
    return folder / (compact + uuid4().hex[:6])


def render_home(ctx):
    st.markdown('<div class="hc-eyebrow">水样分析工作台</div>', unsafe_allow_html=True)
    st.title('从一份水样表，到可追溯的分析结果')
    st.markdown('<div class="hc-intro">导入 Excel，核对样品、单位和来源，然后计算电荷平衡。'
                '每一步会告诉你还缺什么；正式结果由已验证的计算模块产生。</div>', unsafe_allow_html=True)
    st.markdown('<div class="hc-flow"><span>1 导入数据</span> → <span>2 核对输入</span> → '
                '<span>3 计算 CBE</span> → <span>4 查看与导出</span></div>', unsafe_allow_html=True)
    render_recent(ctx)
    render_data_root_setting(ctx)
    left, right = st.columns([1.1, 1], gap='large')
    with left, _flat():
        st.subheader('先用两个模拟水样体验')
        st.write('不需要实验资料。自动新建一个独立体验项目，随后由你核对输入再计算。')
        st.caption('DEMO-A1、DEMO-A2 · 非实测 · 预期 CBE 均约 −1.1786%')
        if st.button('新建模拟体验项目', type='primary', key='new_demo', width='stretch'):
            actor = '模拟体验用户'
            root = suggest_project_path(PROJECTS, 'demo')
            try:
                if not _fits_new_project(root):
                    raise ValidationError('保存位置过长，无法保证完整导出。请先选择较短的本机保存位置。')
                with st.spinner('正在建立独立模拟项目…'):
                    raw = create_demo_file((_DATA_HOME or APP_HOME) / 'inputs' / uuid4().hex / '演示水样_模拟数据.xlsx')
                    svc = QualityService.create_project(root, actor=actor, command_id=str(uuid4()))
                    v = svc.get_project_view()
                    batch_id = str(uuid4())
                    result = svc.register_source(raw, batch_id=batch_id, command_id=str(uuid4()), expected_revision=v.revision_id)
                    adopt(ctx, svc, actor)
                    ctx['batch_id'] = batch_id
                    st.session_state['workspace_next_batch'] = (ctx['project_id'], batch_id)
                    ctx['synthetic_sources'] = {batch_id: storage.file_sha256(raw)}
                    ctx['workspace_notice'] = '模拟项目已新建。先读取工作表，再核对范围、单位和来源。'
                    remember(ctx)
                st.rerun()
            except Exception as exc:
                st.error('模拟项目未能建立：' + str(exc))
    with right, _flat():
        st.subheader('使用自己的数据')
        with st.form('create_workspace'):
            actor = st.text_input('实际操作者', key='new_actor')
            name = st.text_input('项目名称', value='我的水样项目', key='new_name')
            with st.expander('项目保存位置'):
                root = st.text_input('新项目文件夹', value=str(suggest_project_path(PROJECTS, 'project')), key='new_root')
            submitted = st.form_submit_button('创建项目，开始导入', width='stretch')
        if submitted:
            try:
                if not actor.strip() or not name.strip():
                    raise ValidationError('请填写实际操作者和项目名称')
                svc = QualityService.create_project(root.strip(), actor=actor.strip(), command_id=str(uuid4()))
                adopt(ctx, svc, actor.strip())
                ctx['workspace_title'] = name.strip()
                if not _fits_new_project(svc.repository.root):
                    ctx['workspace_notice'] = '项目已创建。所选路径较长，部分结果可能无法导出。建议使用较短的本机保存位置。'
                    ctx['workspace_notice_kind'] = 'warning'
                remember(ctx)
                st.rerun()
            except Exception as exc:
                st.error('项目未能创建：' + str(exc))
    render_open(ctx)
    st.caption('AI 是可选辅助功能；全部计算、保存和导出均在本机完成。未核实的实验修正不会被界面自动确认。')


def render_open(ctx):
    with st.expander('打开已有项目', expanded=False):
        with st.form('open_workspace'):
            root = st.text_input('项目文件夹路径', key='open_root')
            actor = st.text_input('本次操作者', value=ctx.get('actor') or '', key='open_actor')
            submitted = st.form_submit_button('打开并核验项目')
        if submitted:
            try:
                # Constructor has no project I/O; inspect runs once in adopt.
                adopt(ctx, QualityService(root.strip(), actor=actor.strip()), actor.strip())
                st.rerun()
            except Exception as exc:
                st.error('项目未能打开：' + str(exc))


def render_import(ctx, svc, view, batch):
    st.header('导入数据')
    st.write('添加一份 Excel，然后选择要分析的工作表。原始文件不会被改写。')
    with st.expander('添加 Excel 文件', expanded=batch is None):
        upload = st.file_uploader('选择水样数据表', type=['xlsx', 'xlsm', 'xls'], key='source_upload')
        with st.expander('也可以填写本机文件路径'):
            source_path = st.text_input('Excel 完整路径', key='source_path')
        if st.button('导入此文件', type='primary', disabled=upload is None and not source_path.strip(), key='import_source'):
            def register():
                if upload is not None:
                    # 批 11：排他暂存副本（原件不触碰，basename only，
                    # 路径成分剥离）；登记后项目内副本与暂存副本可区分。
                    target = stage_uploaded_file(upload.name, upload.getvalue(),
                                                 (_DATA_HOME or APP_HOME) / 'inputs')
                else:
                    target = Path(source_path.strip())
                batch_id = str(uuid4())
                result = svc.register_source(target, batch_id=batch_id, command_id=str(uuid4()), expected_revision=view.revision_id)
                ctx['batch_id'] = batch_id
                return result
            action(ctx, '正在登记原始文件', register)
    if batch is None:
        st.info('导入后，这里会显示原表预览和下一步。')
        return
    st.subheader(batch['source']['filename'])
    imported = batch.get('import_parse')
    if not imported:
        # Only run the expensive sheet read on this task, never every page.
        sheets = svc.list_source_sheets(ctx['batch_id'])
        with st.form('read_sheet_' + ctx['batch_id']):
            sheet = st.selectbox('要分析的工作表', sheets)
            submitted = st.form_submit_button('读取工作表并预览', type='primary')
        if submitted:
            action(ctx, '正在读取工作表', lambda: svc.parse_source(ctx['batch_id'], sheet,
                command_id=str(uuid4()), expected_revision=view.revision_id), tab=1)
    else:
        st.dataframe(snapshot_table(batch), hide_index=True, width='stretch')
        st.caption('预览显示原文和公式；只截取前 12 行，不代表自动排除了其他样品。')
        if st.button('下一步：核对输入', type='primary', key='go_review'):
            go(ctx, 1)


def render_mapping(ctx, svc, view, batch, prep):
    snap = batch['import_parse']['snapshot']
    settings = (prep.get('mapping') or {}).get('settings', {})
    suggested = snap.get('automatic_layout', {})
    st.subheader('样品范围与字段')
    st.caption('建议值仅用于预览；请核对表头、单位行和样品编号列后保存。每行对应一个样品。')
    st.dataframe(snapshot_table(batch, 7), hide_index=True, width='stretch')
    prefix = 'map:' + ctx['batch_id'] + ':' + view.revision_id
    with st.form(prefix):
        a, b, c = st.columns(3)
        header = a.number_input('表头行', 1, snap['max_row'], value=settings.get('header_row', (suggested.get('header_rows') or [1])[-1]), key=prefix+'h')
        start = b.number_input('首个样品行', 1, snap['max_row'], value=settings.get('data_start_row', suggested.get('data_start_row') or min(2, snap['max_row'])), key=prefix+'s')
        end = c.number_input('最后样品行', 1, snap['max_row'], value=settings.get('data_end_row', suggested.get('data_end_row') or snap['max_row']), key=prefix+'e')
        a, b = st.columns(2)
        sample = a.selectbox('样品编号列', list(range(1, snap['max_column'] + 1)),
            format_func=get_column_letter, index=(settings.get('sample_column') or 1) - 1, key=prefix+'id')
        unitrow = b.selectbox('单位行', [None, *range(1, snap['max_row'] + 1)],
            format_func=lambda n: '没有单独单位行' if n is None else str(n),
            index=settings.get('unit_row', suggested.get('unit_row')) or 0, key=prefix+'u')
        submitted = st.form_submit_button('预览字段映射', type='primary')
    if submitted:
        try:
            config = {'header_row': int(header), 'data_start_row': int(start), 'data_end_row': int(end),
                      'sample_column': sample, 'unit_row': unitrow}
            proposal = svc.preview_mapping(ctx['batch_id'], config)
            st.session_state['mapping_proposal'] = {'revision': view.revision_id, 'batch': ctx['batch_id'],
                                                   'settings': config, 'proposal': proposal}
        except Exception as exc:
            st.error('结构预览未完成：' + str(exc))
    proposed = st.session_state.get('mapping_proposal')
    if not proposed or proposed['revision'] != view.revision_id or proposed['batch'] != ctx['batch_id']:
        return
    proposal = proposed['proposal']
    rows = [{'列': c['letter'], '原表头': c['header'], '指标': c['field'] or '参考列（不计算）'}
            for c in proposal['columns'] if c['column'] != sample]
    with st.form(prefix+'fields'):
        edited = st.data_editor(rows, hide_index=True, disabled=['列', '原表头'], width='stretch',
            column_config={'指标': st.column_config.SelectboxColumn('指标',
                options=['参考列（不计算）', *svc.get_preparation_options()['fields']], required=True)}, key=prefix+'editor')
        st.write('纳入范围的物理行：', proposal['included_rows'])
        if proposal['excluded_rows']:
            st.warning('以下行为排除候选，保存前必须核对：' + str(proposal['excluded_rows']))
        ack = st.checkbox('我已核对样品范围、字段和全部排除行', key=prefix+'ack')
        save = st.form_submit_button('确认范围与字段', type='primary')
    if save:
        if not ack:
            st.warning('请先核对并勾选确认。')
            return
        columns = {r['列']: None if r['指标'] == '参考列（不计算）' else r['指标'] for r in edited}
        body = {'settings': proposed['settings'], 'column_fields': {
            str(c['column']): None if c['column'] == proposed['settings']['sample_column'] else columns[c['letter']]
            for c in proposal['columns']}, 'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': True}
        action(ctx, '正在保存范围与字段', lambda: save_structure(svc, ctx['batch_id'], body,
                                                              expected_revision=view.revision_id))


def render_review(ctx, svc, view, batch):
    st.header('核对输入')
    if 'import_parse' not in batch:
        st.info('还没有读取工作表，请先完成导入。')
        if st.button('返回导入'): go(ctx, 0)
        return
    prep = preparation(batch)
    if not prep.get('mapping') or not prep.get('mapping_valid'):
        render_mapping(ctx, svc, view, batch, prep)
        return
    cols = input_columns(prep)
    st.success(f"已保存范围：{prep['mapping']['sample_row_count']} 个样品，{len(cols)} 个输入指标。")
    st.dataframe([{'列': d['column_letter'], '指标': d['metric_selection'], '已确认单位': d['effective']['unit'] or '待选择',
                   '已确认报告基准': (basis_label(d['metric_selection'], d['effective']['reporting_basis'])
                                      if d['effective'].get('reporting_basis') else '待选择'),
                   '来源状态': _NATURE_LABEL.get(d['effective']['source_nature'], '待核对'),
                   '公式格数': len(d['source_observations']['formula_rows'])} for d in cols], hide_index=True, width='stretch')
    with st.expander('查看原表或重新选择样品范围'):
        st.dataframe(snapshot_table(batch), hide_index=True, width='stretch')
        if st.button('重新核对结构', key='remap'):
            st.session_state['force_mapping'] = (ctx['batch_id'], view.revision_id)
    if st.session_state.get('force_mapping') == (ctx['batch_id'], view.revision_id):
        render_mapping(ctx, svc, view, batch, prep)
        return
    if not pending_axes(prep):
        st.info('当前单位和来源已保存。修改这些声明可能使原计算结果成为历史结果。')
        if st.button('下一步：计算 CBE', type='primary', key='review_next'): go(ctx, 2)
    st.subheader('单位和数据来源')
    st.caption('单位必须由你明确选择。来源批准仅表示允许使用，不等于独立核实了实验方法。')
    prefix = 'declare:' + ctx['batch_id'] + ':' + view.revision_id
    own_demo = (ctx.get('synthetic_sources') or {}).get(ctx['batch_id']) == batch['source']['sha256']
    # 批 B（R02）：基准选择与冲突理由在表单外渲染，改选即时刷新
    # 理由框，提交前可见；表单内改选不刷新、理由框失败后才见。
    # B2: 基准敏感列逐列声明报告基准（表头建议预填，仍须用户核对保存；
    # 总碱度列不得自动填成 HCO3- 实测，须选 CaCO3/滴定碱度派生身份）。
    basis_selections = {}
    basis_override_reasons = {}
    sensitive_cols = [d for d in cols if d['metric_selection'] in BASIS_SENSITIVE_IONS]
    if sensitive_cols:
        st.caption('报告基准：硝酸盐/铵/亚硝酸盐以离子计还是以元素 N 计相差数倍，'
                   '总碱度以 CaCO3 计与 HCO3- 实测不同；请逐列核对实验室报告口径。')
        for d in sensitive_cols:
            options = [None, *allowed_bases(d['metric_selection'])]
            current = (d['effective'].get('reporting_basis')
                       or d.get('reporting_basis_selection')
                       or d.get('reporting_basis_suggestion'))
            basis_selections[d['column_index']] = st.selectbox(
                d['column_letter'] + ' · ' + d['metric_selection'] + ' 报告基准',
                options, index=options.index(current) if current in options else 0,
                format_func=lambda v, m=d['metric_selection']: '请选择基准' if v is None else basis_label(m, v),
                key=prefix + 'basis' + str(d['column_index']))
            # R02 界面冲突理由入口：表头明示基准与所选声明不一致时，
            # 逐列填写专门理由；无理由保存将被服务层阻断。
            _sel = basis_selections[d['column_index']]
            if _sel:
                _probe = dict(d)
                _probe['reporting_basis_override_reason'] = None
                _resolved = resolve_declaration_basis(
                    _probe, [], effective_basis=_sel)
                if _resolved['basis_conflict']:
                    st.warning(
                        d['column_letter'] + ' 列基准冲突：'
                        + _resolved['basis_conflict']['header_evidence']
                        + '，但声明为 ' + basis_label(d['metric_selection'], _sel)
                        + '。请改按表头证据声明，或填写覆盖理由说明依据。')
                    basis_override_reasons[d['column_index']] = st.text_input(
                        d['column_letter'] + ' · ' + d['metric_selection']
                        + ' 基准冲突覆盖理由（必填）',
                        value=d.get('reporting_basis_override_reason') or '',
                        key=prefix + 'basisreason' + str(d['column_index']),
                        help='例如：已核对实验室原始记录，表头为误标，'
                             '数值确按所选基准报告。通用来源说明不能代替此理由。')
    with st.form(prefix):
        preset = st.selectbox('单位方案', ['请选择方案或在下方逐项指定',
            '常用方案：离子和 TDS = mg/L；pH = 无量纲；EC = µS/cm；温度 = °C'], key=prefix+'preset')
        st.caption('单独选择的单位优先；留空才使用已明确选择的共同方案。没有选方案时，不会默认补单位。')
        ion_options = [None, *svc.get_preparation_options()['units']]
        ion_value = st.selectbox('离子列共同单位', ion_options, format_func=lambda s: s or '请选择单位', key=prefix+'ion')
        reference_units = {}
        for metric in ('TDS', 'pH', 'EC', 'TEMP'):
            if any(d['metric_selection'] == metric for d in cols):
                reference_units[metric] = st.selectbox(metric + ' 单位', [None, *svc.get_reference_unit_options(metric)],
                    format_func=lambda s: s or '请选择单位', key=prefix+metric)
        with st.expander('各离子单位不同？逐列指定（留空使用上面的共同单位）'):
            overrides = {d['column_index']: st.selectbox(d['column_letter']+' · '+d['metric_selection'], ion_options,
                format_func=lambda s: s or '使用共同单位', key=prefix+'override'+str(d['column_index']))
                for d in cols if d['metric_selection'] not in ('TDS', 'pH', 'EC', 'TEMP')}
        nature = st.selectbox('本批数据来源', list(NATURES), index=3 if own_demo else 0, key=prefix+'nature')
        with st.expander('各列来源不同？逐列指定（公式派生列不要标实测）'):
            st.caption('例如 TDS 由公式派生、其余离子为实测时，只把 TDS 列选为公式派生/外部处理；'
                       '该列将按批准使用保存并标未独立核实，不计入实测覆盖率。模拟列同理单独标模拟。')
            column_natures = {d['column_index']: st.selectbox(
                d['column_letter'] + ' · ' + str(d['metric_selection']) + ' 来源',
                list(COLUMN_NATURES), key=prefix + 'colnature' + str(d['column_index']))
                for d in cols}
        # 批量操作影响逐列显示：保存前看清每列将被标成什么。
        _mode_label = {'measured': '声明为实测（正式核对后标实测）',
                       'external': '外部处理·未独立核实（不计实测覆盖率）',
                       'synthetic': '模拟（非实测，不计实测覆盖率）', None: '未选择'}
        st.dataframe([{'列': d['column_letter'], '指标': d['metric_selection'],
                       '本次来源': _mode_label[COLUMN_NATURES[column_natures[d['column_index']]] or NATURES[nature]],
                       '公式格数': len(d['source_observations']['formula_rows'])}
                      for d in cols], hide_index=True, width='stretch')
        provider = st.text_input('提供者（外部或模拟数据必填）', value='软件自带模拟数据' if own_demo else '', key=prefix+'provider')
        reason = st.text_area('来源说明 / 采用理由', value='软件内置合成样品，仅用于体验与测试，不是实测科研数据。' if own_demo else '', key=prefix+'reason',
            help='如为外部结果，可以如实写依据尚未独立核实；不要补造实验说明。')
        ack = st.checkbox('我已核对本批全部输入列、单位、报告基准和上述来源，批准按这些条件使用', key=prefix+'ack')
        submitted = st.form_submit_button('保存单位、报告基准与来源', type='primary')
    if submitted:
        units = {d['column_index']: reference_units.get(d['metric_selection']) if d['metric_selection'] in reference_units
                 else overrides.get(d['column_index']) or ion_value for d in cols}
        if preset.startswith('常用方案'):
            for d in cols:
                if units[d['column_index']] is None:
                    units[d['column_index']] = {'pH': '无量纲', 'EC': 'µS/cm', 'TEMP': '°C'}.get(d['metric_selection'], 'mg/L')
        missing_basis = [d['column_letter'] + '·' + d['metric_selection']
                         for d in cols if d['metric_selection'] in BASIS_SENSITIVE_IONS
                         and not basis_selections.get(d['column_index'])]
        if missing_basis:
            st.error('以下列报告基准未选择，未保存：' + '、'.join(missing_basis)
                     + '。请逐列声明以离子计/以元素 N 计/总碱度以 CaCO3 计/滴定碱度。')
        else:
            action(ctx, '正在保存单位、报告基准与来源', lambda: declare_inputs(
                svc, view, ctx['batch_id'], units=units, bases=basis_selections,
                basis_override_reasons=basis_override_reasons,
                mode=NATURES[nature], provider=provider, reason=reason, acknowledged=ack,
                column_modes={c: COLUMN_NATURES[v] for c, v in column_natures.items()
                              if COLUMN_NATURES[v]}), tab=2)


def render_calculate(ctx, svc, view, batch):
    st.header('计算电荷平衡（CBE）')
    st.write('软件使用保存的分析浓度完成换算和 CBE。缺失值、未确认项及失效输入会阻断计算。')
    prep = preparation(batch)
    reasons = pending_axes(prep)
    if not prep.get('mapping'):
        reasons.insert(0, '尚未保存样品范围和字段')
    if reasons:
        st.warning('还需要完成：\n\n' + '\n\n'.join('• ' + r for r in reasons))
        if st.button('返回核对输入', type='primary'): go(ctx, 1)
        return
    current = selected_cbe(view, ctx['batch_id'])
    if current:
        st.success('本批已经有保存成功的当前 CBE 结果。无需重复计算。')
        if st.button('查看本批结果', type='primary'): go(ctx, 3)
    cleaning = prep.get('artifacts', {}).get('cleaning', {})
    if cleaning.get('status') == 'completed':
        report = svc._report(batch, view.state, 'raw')
        pending = [i for i in report.items if i.requires_manual_confirmation and not i.resolved]
        st.caption(f'已保存清洗；当前报告还有 {len(pending)} 项待处理问题。')
        if pending:
            with st.expander('查看待处理问题'):
                st.dataframe([{'问题': i.error_type, '工作表': i.sheet, '指标': i.ion or '工作表级',
                               '样品': i.sample_id or '范围级', '说明': i.message} for i in pending], hide_index=True)
    st.info('公式的使用批准与科学依据核实分开。H12、J16、J25 等扣减若无实验依据，仍不能宣称 GM-01 已通过。') if any(
        d['source_observations']['formula_rows'] for d in input_columns(prep)) else None
    if st.button('准备输入并检查计算条件', type='primary', key='prepare_inputs'):
        def prepare():
            revision, preview = prepare_inputs(svc, view, ctx['batch_id'])
            if not preview['ready']:
                raise ValidationError('；'.join(preview['reasons']))
            ctx['input_prepared_for'] = {'batch_id': ctx['batch_id'], 'revision_id': revision}
        action(ctx, '正在建立追溯、清洗并预检', prepare)
    if cleaning.get('status') == 'completed':
        st.caption('本页计算使用默认阈值：|CBE| ≤ 5% 合格；5%–10% 警告；> 10% 不合格（结果页按实际判级阈值显示）。')
        with st.form('calculate:' + ctx['batch_id'] + ':' + view.revision_id):
            ack = st.checkbox('使用本批当前已保存的输入执行正式 CBE，并保存计算与追溯记录', key='calculate_ack:'+view.revision_id)
            submitted = st.form_submit_button('计算并保存 CBE', type='primary')
        if submitted:
            if not ack:
                st.warning('请先核对并勾选计算确认。')
            else:
                action(ctx, '正在通过验证入口计算并保存 CBE', lambda: svc.run_cbe_verified(ctx['batch_id'],
                    {'branch': 'raw'}, command_id=str(uuid4()), expected_revision=view.revision_id), tab=3)
    st.caption('有 ND、检出限、重复来源或双表配对？使用左侧“特殊问题”，保留原门禁逐项处理。')



def _render_send_preview(preview, key_prefix):
    """外发预览+授权确认（批 11）：展示实际发送字段与完整消息，
    用户勾选后才返回 True；预览内容变化（digest 变）须重新勾选。
    未勾选时调用方禁用发送按钮，服务层授权门再兜底零请求。"""
    st.caption(f"外发预览：将发送到 {preview['endpoint']} · 模型 {preview['model']}"
               f" · 调用 {preview['runs']} 次。以下字段与消息即实际发送内容，"
               "确认无误并勾选后才能发送。")
    if preview.get('fields'):
        st.json(preview['fields'], expanded=False)
    messages = preview.get('messages') or preview.get('context_messages') or []
    with st.expander('查看实际发送的完整消息文本', expanded=False):
        for msg in messages:
            st.caption('角色：' + str(msg.get('role')))
            st.code(str(msg.get('content', '')), language=None)
    for blocked in preview.get('blocked') or []:
        st.warning('未发送原因：' + str(blocked))
    return st.checkbox(
        '我已核对以上实际发送字段，确认发送到该接口地址',
        key=key_prefix + ':' + preview['digest'][:16])


def _ai_send_block_reason(cfg):
    """配置层发送阻断原因（损坏/端点未确认），无阻断返回空串。"""
    if cfg.get('config_error') and cfg.get('key_source') == 'secrets':
        return '本机 DeepSeek 配置文件已损坏，已阻止使用文件来源密钥发送：' + cfg['config_error']
    if cfg.get('endpoint_confirmation_required'):
        return (f"接口地址 {cfg['base_url']} 尚未与当前 API Key 同批确认，"
                '已阻止发送。请在左侧「AI 辅助分析（可选）」页核对并勾选确认该地址。')
    return ''


def render_results(ctx, svc, view, batch):
    st.header('结果与导出')
    selected = selected_cbe(view, ctx['batch_id'])
    if not selected:
        # 批 08：无当前 CBE 时扩展快照即历史，清除当前快照（派生原件保留）。
        _snap = st.session_state.get('workspace_current_batch') or {}
        if (_snap.get('binding') or {}).get('batch_id') == ctx['batch_id']:
            st.session_state.pop('workspace_current_batch', None)
        st.info('当前批次没有有效且已保存的 CBE 结果。不会显示其他批次的结果。')
        historical = batch.get('analysis', {}).get('current', {}).get('cbe')
        if historical:
            a = batch['analysis']['artifacts'][historical]
            st.warning('本批上次计算已失效或被阻断：' + '；'.join(a.get('reasons', [])))
        if st.button('返回计算', type='primary'): go(ctx, 2)
        return
    artifact = selected['artifact']
    frame = selected['result'].cbe
    if artifact.get('external_input_notice'):
        st.warning(artifact['external_input_notice'])
        if any(isinstance(g, dict) and g.get('source_classification') in ('synthetic', 'simulated') for g in artifact.get('external_input_authorizations', [])):  # R11 结构化判定，备注不翻转
            st.info('这是模拟 / 测试数据，不是实测科研结果。')
    st.caption('来源：' + batch['source']['filename'] + ' · 批次 ' + ctx['batch_id'][:8] +
               ' · 结果对象 ' + selected['object_id'][:8])
    statuses = frame['status'].value_counts()
    st.markdown(f'<div class="hc-inlinestats">{len(frame)} 个样品 · '
                f'<span class="hc-sdot ok"></span>{int(statuses.get("合格", 0))} 合格 · '
                f'<span class="hc-sdot warn"></span>{int(statuses.get("警告", 0))} 警告 · '
                f'<span class="hc-sdot bad"></span>{int(statuses.get("不合格", 0))} 不合格</div>', unsafe_allow_html=True)
    _hl_slot = st.empty()  # 数据亮点条占位：dq 在下方算出后回填，纯展示
    labels = {'cbe_pct': 'CBE (%)', 'status': '判定', 'sum_cation': '阳离子总量 (meq/L)',
              'sum_anion': '阴离子总量 (meq/L)'}
    shown = frame[list(labels)].rename(columns=labels).copy()
    shown.index.name = '样品编号'
    st.dataframe(shown, width='stretch')
    st.caption('电荷平衡合格只评价这一项指标，不等于水质安全或上游修正方法已核实。')
    _req_th = ((artifact.get('request') or {}).get('thresholds')
               or (getattr(frame, 'attrs', {}) or {}).get('cbe_thresholds')
               or {})
    _pass_limit, _warn_limit = resolve_cbe_thresholds(
        [], _req_th.get('pass_limit_pct'), _req_th.get('warn_limit_pct'))
    _cbe_bars = _cbe_bars_html(frame, pass_limit=_pass_limit)
    if _cbe_bars:
        st.markdown(cbe_bars_caption(_pass_limit, _warn_limit))
        st.markdown(_cbe_bars, unsafe_allow_html=True)

    # ---------- 采样背景与多水体类型（地区 + 批量规则 + 手动覆盖） ----------
    sample_ids = [str(s) for s in frame.index]
    if ctx.get('water_body_rules') is None:
        ctx['water_body_rules'] = [dict(r) for r in DEFAULT_RULES]
    rules = normalize_rules(ctx.get('water_body_rules'))
    # 批 07：手动覆盖按批次作用域，同号样品跨批不串用；批量规则为
    # 项目级共享配置（按编号规律匹配，界面明示），优先级不变。
    overrides = scoped_overrides(ctx.get('water_body_overrides'), ctx['batch_id'])
    default_wb = ctx.get('water_body') if ctx.get('water_body') in WATER_BODY_TYPES else '地下水'
    resolved_map = resolve_water_bodies(sample_ids, rules, ctx.get('water_body_overrides'),
                                        default=default_wb, batch_id=ctx['batch_id'])
    wb_summary = summarize_water_bodies(resolved_map)

    with _doc_section():
        st.subheader('📍 采样背景与水体类型（同批可多类型并存）')
        new_region = st.text_input(
            '采样地区 / 流域（可选，AI 分析与报告生成会自动带入）',
            value=ctx.get('region') or '',
            placeholder='例如：山东济南岩溶区 / 鄂尔多斯盆地 / 长江中下游',
            key='ctx_region_input:' + ctx['batch_id'],
        )
        if new_region.strip() != (ctx.get('region') or ''):
            ctx['region'] = new_region.strip()
            remember(ctx)
        st.caption('当前分配：' + wb_summary + '。优先级：手动覆盖 > 后定义的规则 > 先定义的规则 > 默认类型；'
                   '手动覆盖只对本批生效（同号样品跨批不串用），批量规则为项目级共享；'
                   '国标自动匹配：地下水 → GB/T 14848-2017 III类，地表水 → GB 3838-2002 III类，饮用水 → GB 5749-2022。')
        _rule_errors = validate_rules(ctx.get('water_body_rules'))
        for _err in _rule_errors:
            st.warning('已保存规则表达式非法（未生效，请修正）：' + _err['message'])
        _legacy = {k: v for k, v in scoped_overrides(ctx.get('water_body_overrides'), None).items()
                   if k in sample_ids and k not in overrides}
        if _legacy:
            st.warning('检测到历史无作用域手动覆盖（' + '、'.join(sorted(_legacy))
                       + '），为防同号跨批串用已不自动生效；确认属于本批后可显式继承。')
            if st.button('显式继承历史覆盖到本批', key='wb_inherit_legacy:' + ctx['batch_id']):
                ctx['water_body_overrides'], _records = inherit_overrides(
                    ctx.get('water_body_overrides'), from_batch_id=None,
                    to_batch_id=ctx['batch_id'], sample_ids=sample_ids)
                remember(ctx)
                st.rerun()
        _wb_counts = {name: sum(1 for v in resolved_map.values() if v['water_body'] == name)
                      for name in ('地下水', '地表水', '饮用水')}
        _wb_donut = _donut_svg(_wb_counts)
        if _wb_donut:
            st.markdown(_wb_donut, unsafe_allow_html=True)
        with st.expander('批量规则定义器（按样品编号规律批量分配）', expanded=False):
            if rules:
                st.dataframe([{'#': i + 1, '匹配方式': r['match_type'], '匹配模式': r['pattern'],
                               '水体类型': r['water_body'], '对应国标': STANDARD_BY_WATER_BODY[r['water_body']]}
                              for i, r in enumerate(rules)], hide_index=True, width='stretch')
            else:
                st.caption('暂无规则，全部样品使用默认类型或手动覆盖。')
            with st.form('wb_rule_add:' + ctx['batch_id']):
                rc1, rc2, rc3 = st.columns(3)
                rule_type = rc1.selectbox('匹配方式', list(MATCH_TYPES),
                                          help='前缀/关键词/正则匹配样品编号；区间按编号中首个整数，如 1-50')
                rule_pattern = rc2.text_input('匹配模式', placeholder='如 GW、ZK、^SW\\d+、1-50')
                rule_body = rc3.selectbox('水体类型', list(WATER_BODY_TYPES))
                add_rule = st.form_submit_button('➕ 添加规则（追加在末尾，规则中优先级最高）')
            if add_rule:
                _candidate = {'match_type': rule_type, 'pattern': rule_pattern.strip(),
                              'water_body': rule_body}
                _errors = validate_rules([_candidate])
                if _errors:
                    # 非法表达式定位拒绝、不保存、不显示成功（批 07）。
                    st.warning('规则未添加：' + '；'.join(e['message'] for e in _errors))
                else:
                    rules.append(_candidate)
                    ctx['water_body_rules'] = rules
                    remember(ctx)
                    st.rerun()
            del_col, def_col = st.columns(2)
            if rules:
                del_idx = del_col.selectbox('删除规则', list(range(1, len(rules) + 1)),
                    format_func=lambda i: f"#{i} {rules[i - 1]['match_type']} {rules[i - 1]['pattern']} → {rules[i - 1]['water_body']}",
                    key='wb_rule_del:' + ctx['batch_id'])
                if del_col.button('🗑️ 删除所选规则', key='wb_rule_del_btn:' + ctx['batch_id']):
                    rules.pop(del_idx - 1)
                    ctx['water_body_rules'] = rules
                    remember(ctx)
                    st.rerun()
            # 默认水体类型选择器不依赖规则是否存在（删光规则后仍可改，修复批 A）
            new_default = def_col.selectbox('默认水体类型（未命中任何规则时）', list(WATER_BODY_TYPES),
                index=list(WATER_BODY_TYPES).index(default_wb), key='wb_default:' + ctx['batch_id'])
            if new_default != default_wb:
                ctx['water_body'] = new_default
                remember(ctx)
                st.rerun()
        st.caption('逐行核对每个样品的水体类型；直接改「水体类型」列即为手动覆盖（优先于全部规则），改回与规则一致即自动取消覆盖。')
        wb_rows = [{'样品编号': sid, '水体类型': resolved_map[sid]['water_body'],
                    '对应国标': resolved_map[sid]['standard'], '分配来源': resolved_map[sid]['source']}
                   for sid in sample_ids]
        edited_wb = st.data_editor(wb_rows, hide_index=True, width='stretch',
            disabled=['样品编号', '对应国标', '分配来源'],
            column_config={'水体类型': st.column_config.SelectboxColumn('水体类型', options=list(WATER_BODY_TYPES), required=True)},
            key='wb_editor:' + ctx['batch_id'] + ':' + view.revision_id)
        base_map = resolve_water_bodies(sample_ids, rules, {}, default=default_wb,
                                        batch_id=ctx['batch_id'])
        new_overrides = {row['样品编号']: row['水体类型'] for row in edited_wb
                         if row['水体类型'] != base_map[row['样品编号']]['water_body']}
        if new_overrides != overrides:
            # 只写回本批作用域，保留他批覆盖原样（批 07）。
            ctx['water_body_overrides'] = merge_scoped_overrides(
                ctx.get('water_body_overrides'), ctx['batch_id'], new_overrides)
            overrides = new_overrides
            remember(ctx)
            resolved_map = resolve_water_bodies(sample_ids, rules, ctx['water_body_overrides'],
                                                default=default_wb, batch_id=ctx['batch_id'])
            wb_summary = summarize_water_bodies(resolved_map)
            # 表格「对应国标/分配来源」列与上方摘要本轮已按旧值渲染，
            # 立即刷新避免滞后一次操作（修复批 A）
            st.rerun()
    new_wb = wb_summary

    # ---------- 扩展分析：带会话缓存，返回页面不卡顿 ----------
    prof_cache = st.session_state.setdefault('workspace_profiles_cache', {})
    prof_key = (view.project_id, ctx['batch_id'], selected['object_id'], view.revision_id,
                json.dumps(resolved_map, ensure_ascii=False, sort_keys=True))
    if prof_key not in prof_cache:
        prof_cache.clear()
        prof_cache[prof_key] = extract_sample_profiles(svc, view, ctx['batch_id'], selected,
                                                       water_body=default_wb, water_bodies=resolved_map)
    profiles = prof_cache[prof_key]
    # 最终版：把当前批次已核验结果存入会话，供左侧「扩展功能」三页
    # （学术图件 / 饱和指数 SI / 论文初稿）取用。state_key 与扩展运行
    # 结果的会话键（phreeqc_si_runs 等）口径完全一致，SI 在扩展页算完
    # 后下方报告仍按同一键取数，报告集成不变。
    # 批 08：派生结果按真实输入摘要+对象ID绑定。state_key 不再只是
    # 项目:批次:CBE对象——更正/撤销/重算/改地区/改分组都会换键，
    # 旧图件/SI/初稿/AI 解读随之标历史，不冒用旧结论。
    _binding = make_binding(project_id=view.project_id, batch_id=ctx['batch_id'],
        cbe_object_id=selected['object_id'], profiles=profiles,
        region=new_region, grouping=resolved_map,
        qc=derived_qc_identity(view.state, ctx['batch_id']))
    st.session_state['workspace_current_batch'] = {
        'state_key': derived_input_key(_binding),
        'binding': _binding,
        'profiles': profiles,
        'project_name': ctx.get('workspace_title') or Path(ctx['project_path']).name,
        'batch_name': batch['source']['filename'],
        'region': new_region,
    }
    _historical = historical_session_records(
        st.session_state, _binding, project_id=view.project_id,
        batch_id=ctx['batch_id'])
    _historical = [h for h in _historical if h['kind'] != 'snapshot']
    if _historical:
        st.warning('以下派生结果已因输入/地区/分组/QC变化成为历史（原件保留，'
                   '不再作为当前结论展示或纳入报告，请按当前输入重新生成）：'
                   + '、'.join(sorted({h['label'] for h in _historical})))

    with _doc_section():
        st.subheader('📊 水化学专业图件与分类（Piper / Gibbs / 舒卡列夫 / 国标参考）')
        tab_piper, tab_gibbs, tab_cbe, tab_cls = st.tabs([
            'Piper 三线图', 'Gibbs 图', 'CBE 偏差分布', '舒卡列夫分类与国标参考'
        ])
        with tab_piper:
            # 批 15 方案 B：仅菱形区可见样品名，开关默认开；HTML 报告同开关。
            show_piper_labels = st.toggle(
                '菱形区显示样品名', value=True,
                key='piper_show_labels:' + ctx['batch_id'])
            # R10：匿名分享与可见标名分治；关标名不等于匿名（悬停仍含编号）。
            anonymous_charts = st.toggle(
                '匿名分享图件（样品编号改为样品1、样品2…，含悬停）', value=False,
                key='anonymous_charts:' + ctx['batch_id'],
                help='开启后 Piper/Gibbs/CBE 图件及报告内图件不含原样品编号；'
                     '报告正文样品表仍含编号，整份报告分享前请另行核对。')
            components.html(render_piper_svg(
                profiles, show_labels=show_piper_labels,
                anonymous=anonymous_charts), height=760, scrolling=False)
        with tab_gibbs:
            components.html(render_gibbs_svg(profiles, anonymous=anonymous_charts),
                            height=445, scrolling=False)
        with tab_cbe:
            cbe_svg = render_cbe_balance_svg(profiles, anonymous=anonymous_charts)
            if cbe_svg:
                components.html(cbe_svg, height=590, scrolling=False)
            else:
                st.info('暂无可绘制的 CBE 数值。')
        with tab_cls:
            st.caption('舒卡列夫按主要阴阳离子毫克当量 ≥25% 规则分类；每个样品按其水体类型匹配对应国标参考。'
                       'TDS/EC 徽章按声明性质+核实+授权区分（实测/公式派生/模拟/外部·未独立核实/声明为实测·未核实/估算）；EC 已按声明单位换算为 µS/cm。')
            st.dataframe([
                {
                    '样品编号': p['sample_id'],
                    '水体类型': p.get('water_body') or default_wb,
                    '舒卡列夫类型': p['water_type'],
                    'TDS (mg/L)': round(p['tds'], 1) if p['tds'] is not None else None,
                    'TDS 来源': p.get('tds_source') or '缺失',
                    'EC (µS/cm)': round(p['EC'], 1) if p.get('EC') is not None else None,
                    'EC 来源': p.get('ec_source') or '缺失',
                    'EC 原报': (f"{p['ec_original_value']:g} {p['ec_original_unit']}"
                                if p.get('ec_original_value') is not None and p.get('ec_original_unit') else None),
                    '来源标签': '；'.join(p.get('provenance_labels') or []) or None,
                    'pH': round(p['pH'], 2) if p['pH'] is not None else None,
                    '国标参考': p['gb14848']['summary'],
                }
                for p in profiles
            ], hide_index=True, width='stretch')

    # ---------- 扩展功能（最终版起统一收进左侧边栏「扩展功能」区） ----------
    with _doc_section():
        st.subheader('🧩 扩展功能')
        st.caption('学术图件（WQChartPy）、饱和指数 SI（PHREEQC）与论文初稿已统一收进左侧边栏'
                   '「扩展功能」区，各自在独立页面打开使用，状态在侧边栏一并显示。'
                   'SI 在扩展页算完后仍会自动带入下方图文分析报告（会话键不变）。')

    with st.expander('查看某个样品的输入与追溯'):
        sample = st.selectbox('样品', list(frame.index), key='explain_sample:'+ctx['batch_id'])
        if st.button('读取本样品追溯', key='explain'):
            with st.spinner('正在核对结果及追溯…'):
                st.json(svc.get_cbe_explanation(ctx['batch_id'], selected['object_id'], sample, revision_id=view.revision_id))
    with st.expander('质量检查与诊断', expanded=False):
        st.caption('QC 是辅助复核；无法评估不会显示成通过，诊断提供排查线索。此处固定 raw 分支，'
                   'corrected 分支请到「QC与诊断」页明确选择后运行。')
        if st.button('运行本批 QC 检查（raw 分支）', key='run_qc'):
            action(ctx, '正在运行并保存 QC（raw 分支）', lambda: svc.run_quality_checks(ctx['batch_id'], {'branch': 'raw'},
                command_id=str(uuid4()), expected_revision=view.revision_id))
        q = batch.get('quality', {})
        qid = q.get('current', {}).get('quality')
        qa = q.get('artifacts', {}).get(qid)
        qc_findings = []
        review = qc_review_status(view.state, ctx['batch_id'], qid, branch='raw') if qid else None
        qc_ready = bool(qa and review and review['usable']
                        and quality_current(view.state, ctx['batch_id'], qa))
        if qc_ready:
            report = load_quality(qa['value'])
            qc_findings = [{'rule_id': f.rule_id, 'sample_id': f.sample_id, 'status': f.status, 'message': f.message}
                           for f in report.findings]
            st.caption(f'共 {len(report.findings)} 项记录；按状态逐项展示，不能以数量替代通过判定。')
            st.dataframe([{'规则': f.rule_id, '样品': f.sample_id, '状态': f.status, '说明': f.message}
                          for f in report.findings], hide_index=True, width='stretch')
            if st.button('生成本批诊断线索', key='run_diagnostics'):
                action(ctx, '正在生成诊断', lambda: svc.run_diagnostics(ctx['batch_id'], qid,
                    command_id=str(uuid4()), expected_revision=view.revision_id))
        elif review:
            prefix = 'QC 已执行，' if qa and qa['status'] == 'completed' else ''
            st.warning(prefix + review['notice'] + '结果仅供本地复核，不参与正式评估或诊断。')
        did = q.get('current', {}).get('diagnostics')
        da = q.get('artifacts', {}).get(did)
        if (qc_ready and da and da.get('source_quality_object_id') == qid
                and quality_current(view.state, ctx['batch_id'], da)):
            st.caption('诊断源于当前 QC 对象 ' + str(qid)[:8] + '（raw 分支）。')
            st.json(load_diagnostics(da['value']).to_dict(), expanded=False)
        elif da:
            st.caption('已有诊断源于旧 QC 或已失效，不作为当前诊断展示；请对当前 QC 重新生成。')

    # ---------- 数据可用性与准确性详细评估（文档流分节） ----------
    dq = assess_data_quality(profiles, qc_findings, thresholds=(artifact.get('request') or {}).get('thresholds'))
    with _hl_slot.container():
        _hl_cols = st.columns(4)
        _max_txt = f"{dq['max_abs_cbe']}%" if dq['max_abs_cbe'] is not None else '—'
        _hl_cols[0].markdown(_tile_html('最大偏差样品',
            html.escape(str(dq['max_abs_sample'] or '—')), f"|CBE| {_max_txt}"),
            unsafe_allow_html=True)
        _bias_main, _, _bias_rest = str(dq['bias_direction']).partition('（')
        _hl_cols[1].markdown(_tile_html('系统偏差方向', html.escape(_bias_main),
            html.escape('（' + _bias_rest) if _bias_rest else ''),
            unsafe_allow_html=True)
        _hl_cols[2].markdown(_tile_html('八大离子覆盖率', f"{dq['ion_coverage_pct']}%"),
                             unsafe_allow_html=True)
        _hl_cols[3].markdown(_tile_html('实测完整率', f"TDS {dq['measured_tds_pct']}%",
            f"EC {dq.get('measured_ec_pct', 0.0)}%"), unsafe_allow_html=True)
    with _doc_section():
        st.subheader('📋 数据可用性与准确性详细评估')
        _dq_mean = f"{dq['mean_abs_cbe']}%" if dq['mean_abs_cbe'] is not None else '—'
        _dq_max = f"{dq['max_abs_cbe']}%" if dq['max_abs_cbe'] is not None else '—'
        if dq.get('max_abs_sample'):
            _dq_max += '（最大偏差样品：' + dq['max_abs_sample'] + '）'
        st.markdown('<div class="hc-rings">'
                    + _score_ring(dq['accuracy_score'], '准确性评分', '#0e9490')
                    + _score_ring(dq['usability_score'], '可用性评分', '#2563eb')
                    + '</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="hc-inlinestats">CBE 合格率（合格 |CBE|≤{dq.get("cbe_pass_limit", 5):g}%、警告 ≤{dq.get("cbe_warn_limit", 10):g}%）{html.escape(dq.get("cbe_pass_rate_label") or (str(dq["cbe_pass_rate"]) + "%"))} · '
                    f'八大离子覆盖率 {dq["ion_coverage_pct"]}%</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="hc-inlinestats">平均 |CBE| {_dq_mean} · '
                    f'最大 |CBE| {_dq_max} · '
                    f'实测 TDS 完整率 {dq["measured_tds_pct"]}% · '
                    f'实测 EC 完整率 {dq.get("measured_ec_pct", 0.0)}%</div>', unsafe_allow_html=True)
        st.info(f"**综合评级**：{dq['grade']} ｜ **系统偏差方向**：{dq['bias_direction']} ｜ **QC 摘要**：{dq['qc_summary']}")
        for note in dq['notes']:
            st.caption('• ' + note)
        if dq.get('remediation'):
            st.write('**分级整改建议**')
            for item in dq['remediation']:
                st.caption(f"【{item['level']}】{item['text']}")

    # ---------- AI 一键诊断 + 独立演算双重验证 ----------
    diag_store = st.session_state.setdefault('workspace_ai_diagnosis', {})
    dual_store = st.session_state.setdefault('workspace_dual_verify', {})
    try:
        secrets_obj = st.secrets
    except Exception:
        secrets_obj = None
    ai_cfg = ds.resolve_config(ds.effective_secrets(secrets_obj),
                               overrides=st.session_state.get('ds_overrides'))
    # 批 08：AI 解读绑定地区/分组/QC/模型；双重验证绑定输入摘要。
    _binding_qc = {**_binding, 'qc_identity': derived_qc_identity(view.state, ctx['batch_id'])}
    diag_key = derived_key(_binding_qc, 'ai_diagnosis', {'model': ai_cfg.get('model')})
    dual_key = derived_key(_binding, 'dual_verify')

    with st.container(key='hc_ai_zone'):
        with st.expander('🤖 AI 一键诊断（结合地区与水体类型）', expanded=bool(diag_store.get(diag_key))):
            if not ai_cfg['configured']:
                st.info('尚未配置 DeepSeek API Key。可前往左侧「AI 辅助分析（可选）」输入密钥后再回来一键诊断，或直接生成不含 AI 段落的报告。')
                if ai_cfg.get('config_error'):
                    st.error('本机 DeepSeek 配置文件已损坏，未静默回退旧配置：' + ai_cfg['config_error'])
            else:
                _diag_block = _ai_send_block_reason(ai_cfg)
                if _diag_block:
                    st.warning(_diag_block)
                cbe_rows_summary = [
                    {
                        'sample_id': p['sample_id'],
                        'cbe_pct': p['cbe_pct'],
                        'sum_cation': p['sum_cation'],
                        'sum_anion': p['sum_anion'],
                        'status': f"{p['status']}（水体：{p.get('water_body') or default_wb}，舒卡列夫：{p['water_type']}）",
                        'provenance_labels': p.get('provenance_labels') or [],
                        'tds_source': p.get('tds_source'), 'ec_source': p.get('ec_source'),
                        'EC_us_cm': p.get('EC'), 'tds': p.get('tds'),
                    }
                    for p in profiles
                ]
                summary_txt = ds.format_analysis_summary(
                    ctx.get('workspace_title') or Path(ctx['project_path']).name,
                    batch['source']['filename'],
                    cbe_rows=cbe_rows_summary,
                    qc_findings=qc_findings,
                )
                context_prefix = (f"采样地区/流域：{new_region or '未指定'}\n"
                                  f"水体类型构成（按样品）：{new_wb}\n")
                prompt_txt = (
                    f"请结合【{new_region or '常规区域'}】的水文地质背景与各样品各自的水体类型（构成：{new_wb}），基于以上摘要给出专业解读：\n"
                    "1. 总体电荷平衡准确性、主导水化学类型及地区成因特征；\n"
                    "2. 若存在警告/不合格或超标样品，指出最可能的实验室/单位/漏测原因及排查建议；\n"
                    "3. 数据可用性评价与后续复核建议（控制在 350 字以内，条理清晰）。"
                )
                _diag_preview = ds.chat_preview(
                    'ai_diagnosis', prompt_txt, config=ai_cfg,
                    summary=ds.redact_summary(context_prefix + summary_txt),
                    fields=[{'project': ctx.get('workspace_title') or Path(ctx['project_path']).name,
                             'batch_file': batch['source']['filename'],
                             'region': new_region or '未指定',
                             'water_body_composition': new_wb,
                             'sample_ids': [p['sample_id'] for p in profiles],
                             'qc_finding_count': len(qc_findings)}])
                _diag_authorized = _render_send_preview(_diag_preview, 'diag_send_confirm')
                if st.button('✨ 生成本批 AI 专业解读与异常排查', key='run_ai_diag:' + diag_key,
                             disabled=bool(_diag_block) or not _diag_authorized):
                    with st.spinner('DeepSeek 正在结合地区与水体类型分析…'):
                        res = ds.chat(prompt_txt, config=ai_cfg,
                                      summary=ds.redact_summary(context_prefix + summary_txt),
                                      preview=_diag_preview,
                                      authorization=_diag_preview['digest'],
                                      require_authorization=True)
                    if res.ok:
                        diag_store[diag_key] = derived_wrap({'text': res.text}, _binding_qc,
                                                    {'model': ai_cfg.get('model')})
                    else:
                        st.error(res.error)
            _diag_rec = diag_store.get(diag_key)
            if isinstance(_diag_rec, dict) and _diag_rec.get('text') and derived_classify(
                    _diag_rec.get('binding'), _binding_qc, 'ai_diagnosis',
                    record_options=_diag_rec.get('options'),
                    current_options={'model': ai_cfg.get('model')})[0]:
                st.markdown(_diag_rec['text'])
                st.caption('以上为 AI 辅助意见，将自动附入下方导出的图文分析报告中。')

        with st.expander('🔬 AI 独立演算与软件内核双重验证', expanded=bool(dual_store.get(dual_key))):
            st.caption('将原始实测浓度发送给 DeepSeek 独立换算 meq/L 并计算 CBE(%)，与软件确定性内核结果逐项比对，实现双重验证。')
            st.caption('💡 建议使用思考模式模型（deepseek-reasoner 或 deepseek-flash）进行核算：非思考模式口算多步单位换算容易出错——实测 deepseek-chat 对 25 个真实样品一键核算曾 25/25 未采用（ΣC 系统性偏低）。模型在左侧「AI 辅助分析（可选）」页切换；AI 回复带逐离子清单时，系统会逐项对账，清单缺离子或逐项和对不上的演算将被判无效、不计入中位数。')
            _dv_runs = ds.normalize_dual_verify_runs(ai_cfg.get('dual_verify_runs'))
            if ai_cfg['configured'] and profiles:
                _dv_runs = st.selectbox(
                    '每样品验证次数', list(ds.DUAL_VERIFY_RUNS_OPTIONS),
                    index=list(ds.DUAL_VERIFY_RUNS_OPTIONS).index(_dv_runs),
                    key='dv_runs:' + dual_key,
                    help='每个样品由 AI 独立演算的次数；统计只用有效运行（逐离子清单无效的运行不计）。次数越多结论越稳、成本也越高——思考模型单次 token 消耗远高于非思考模型。选择会记入 DeepSeek 配置（与模型/Key 同一处保存），重启后保留。')
                if (st.session_state.get('ds_overrides') or {}).get('dual_verify_runs') != _dv_runs:
                    _ov = dict(st.session_state.get('ds_overrides') or {})
                    _ov['dual_verify_runs'] = _dv_runs
                    st.session_state['ds_overrides'] = _ov
            if not ai_cfg['configured']:
                st.info('配置 DeepSeek API Key 后可使用双重验证演算功能。')
            elif profiles:
                dv_sample = st.selectbox('选择要双重验证的样品', [p['sample_id'] for p in profiles], key='dv_sample:' + dual_key)
                _dv_target0 = next(p for p in profiles if p['sample_id'] == dv_sample)
                if _dv_target0.get('raw_ions'):
                    st.caption('本样品将发送给 AI 的原始输入（原始值与单位取自核验解释记录的 raw_unit，AI 与软件使用完全一致的输入单位）：')
                    st.dataframe([{'离子': i['ion'], '原始值': i['raw_value'],
                                   '原始单位 (raw_unit)': i.get('raw_unit') or i.get('unit'),
                                   '软件换算 (meq/L)': i.get('meq_per_l')} for i in _dv_target0['raw_ions']],
                                 hide_index=True, width='stretch')
                st.caption(f'本次将调用 API {_dv_runs} 次')
                _dv_block = _ai_send_block_reason(ai_cfg)
                if _dv_block:
                    st.warning(_dv_block)
                _dv_preview = ds.dual_verify_preview(
                    dv_sample, _dv_target0.get('raw_ions', []),
                    config=ai_cfg, runs=_dv_runs)
                _dv_authorized = _render_send_preview(_dv_preview, 'dv_send_confirm')
                if st.button('⚡ 启动 AI 独立演算与双重验证', key='run_dual_verify:' + dual_key,
                             disabled=bool(_dv_block) or
                             (not _dv_authorized and not _dv_preview.get('blocked'))):
                    target_p = next(p for p in profiles if p['sample_id'] == dv_sample)
                    _missing_single = ds.missing_unit_ions(target_p.get('raw_ions', []))
                    if _missing_single:
                        st.error(f"样品 {dv_sample} 缺少单位声明，**未发送**：离子 {'、'.join(_missing_single)} 没有 raw_unit/unit。"
                                 "请先回「核对输入」步骤补齐这些离子的单位声明，再运行双重验证。")
                        dv_res = {'ok': False, '_blocked': True}
                    else:
                        with st.spinner(f'正在让 DeepSeek 对样品 {dv_sample} 独立演算 {_dv_runs} 次（取中位数）并比对…'):
                            dv_res = ds.dual_verify_cbe_multi(dv_sample, target_p.get('raw_ions', []), config=ai_cfg,
                                                              runs=_dv_runs, software_cbe=target_p.get('cbe_pct'),
                                                              software_reference=_software_reference(target_p),
                                                              preview=_dv_preview,
                                                              authorization=_dv_preview['digest'],
                                                              require_authorization=True)
                    if dv_res.get('_blocked'):
                        pass
                    elif not dv_res.get('ok'):
                        st.error(dv_res.get('error', '演算失败'))
                    else:
                        ai_d = dv_res['data']
                        try:
                            ai_cat = float(ai_d.get('sum_cation_meq'))
                            ai_ani = float(ai_d.get('sum_anion_meq'))
                            ai_cbe = float(ai_d.get('cbe_pct'))
                        except (TypeError, ValueError):
                            ai_cat = ai_ani = ai_cbe = None
                        sw_cat, sw_ani, sw_cbe = target_p.get('sum_cation'), target_p.get('sum_anion'), target_p.get('cbe_pct')
                        diff_cat = abs(sw_cat - ai_cat) if (sw_cat is not None and ai_cat is not None) else None
                        diff_ani = abs(sw_ani - ai_ani) if (sw_ani is not None and ai_ani is not None) else None
                        diff_cbe = abs(sw_cbe - ai_cbe) if (sw_cbe is not None and ai_cbe is not None) else None
                        grade = ds.dual_grade(diff_cbe)
                        adopted = dv_res.get('adopted', True)
                        adopt_reason = dv_res.get('adopt_reason', '')
                        if not adopted and adopt_reason == 'incomplete_reconciliation':
                            verdict = '⚠️ 未完成复核：缺逐离子清单或对账未完成，不算已核对，中位数不予采用（结果仅供查看）'
                        elif not adopted and adopt_reason == 'spread_too_large':
                            verdict = f'🔴 AI 不稳定：{_dv_runs} 次演算离散度超限，中位数不予采用'
                        elif not adopted and adopt_reason == 'delta_too_large':
                            verdict = '⚠️ 差异·重点复核：中位数与软件 |ΔCBE| > 1.0，不算通过'
                        elif grade == '一致':
                            verdict = '✅ 双重验证一致'
                        elif grade == '近似一致':
                            verdict = '🟡 双重验证近似一致（差异在 AI 算术精度范围内，仍以软件精确核为准）'
                        elif diff_cbe is None:
                            verdict = '⚠️ AI 返回数值不完整'
                        else:
                            verdict = '⚠️ 存在演算差异（以软件精确核为准）'
                        if adopted and adopt_reason == 'outlier_excluded':
                            verdict += f'（已排除 1 次异常值，采用其余 {(dv_res.get("n_runs") or 1) - 1} 次中位数）'
                        if adopted and adopt_reason == 'single_run':
                            verdict += '（单次运行，未做稳定性判定）'
                        dual_store[derived_key(_binding, 'dual_verify',
                                               {'sample_id': dv_sample, 'runs': _dv_runs})] = {
                            'binding': _binding,
                            'options': {'sample_id': dv_sample, 'runs': _dv_runs},
                            'ok': True, 'sample_id': dv_sample,
                            'sw_cat': sw_cat, 'ai_cat': ai_cat, 'diff_cat': diff_cat,
                            'sw_ani': sw_ani, 'ai_ani': ai_ani, 'diff_ani': diff_ani,
                            'sw_cbe': sw_cbe, 'ai_cbe': ai_cbe, 'diff_cbe': diff_cbe,
                            'sw_type': target_p.get('water_type'),
                            'ai_type': '（双重验证只核算 CBE，不判型）',
                            'verdict': verdict, 'steps': ai_d.get('steps', ''),
                            'grade': grade, 'adopted': adopted, 'adopt_reason': adopt_reason,
                            'verification_status': dv_res.get('verification_status'),
                            'planned_runs': dv_res.get('planned_runs'),
                            'actual_requests': dv_res.get('actual_requests'),
                            'invalid_runs': dv_res.get('invalid_runs'),
                            'runs': dv_res.get('runs'), 'n_runs': dv_res.get('n_runs'),
                            'spread_cbe': dv_res.get('spread_cbe'),
                            'rel_spread_cation': dv_res.get('rel_spread_cation'),
                            'rel_spread_anion': dv_res.get('rel_spread_anion'),
                            'cbe_spread_gate': dv_res.get('cbe_spread_gate'),
                            'stability': dv_res.get('stability'),
                            'stability_triggers': dv_res.get('stability_triggers'),
                            'excluded_run': dv_res.get('excluded_run'),
                            'excluded_index': dv_res.get('excluded_index'),
                            'exclusion_attempted': dv_res.get('exclusion_attempted'),
                            'exclusion_note': dv_res.get('exclusion_note'),
                        }
                _n_sendable_ui = sum(1 for p in profiles if not ds.missing_unit_ions(p.get('raw_ions', [])))
                st.caption(f'本批共 {_n_sendable_ui} 个样品 × 每样品 {_dv_runs} 次 = 共 {_n_sendable_ui * _dv_runs} 次 API 调用'
                           + (f'（另有 {len(profiles) - _n_sendable_ui} 个样品因缺单位声明不发送）' if len(profiles) > _n_sendable_ui else '')
                           + '。以上仅为调用次数：各模型单价不同，且思考模型单次调用消耗的 token 更多，总费用请按所选模型另行预估。')
                _batch_previews = {
                    p['sample_id']: ds.dual_verify_preview(
                        p['sample_id'], p.get('raw_ions', []),
                        config=ai_cfg, runs=_dv_runs)
                    for p in profiles
                    if not ds.missing_unit_ions(p.get('raw_ions', []))
                    and not ds.missing_basis_ions(p.get('raw_ions', []))}
                _batch_preview = ds.build_send_preview(
                    'dual_verify_batch', config=ai_cfg,
                    messages=[msg for pv in _batch_previews.values()
                              for msg in pv['messages']],
                    fields=[{'sample_id': sid,
                             'ions': pv['fields'][0]['ions']}
                            for sid, pv in _batch_previews.items()],
                    runs=len(_batch_previews) * _dv_runs)
                _batch_preview['blocked'] = [
                    f"样品 {p['sample_id']} 缺单位/基准声明，未发送"
                    for p in profiles if p['sample_id'] not in _batch_previews]
                _batch_authorized = _render_send_preview(
                    _batch_preview, 'dv_batch_send_confirm')
                if st.button('⚡ 一键全部核算（批量双重验证）', key='run_dual_verify_all:' + dual_key,
                             disabled=bool(_dv_block) or not _batch_authorized):
                    rows_all = []
                    problems_all = []
                    _sendable = [p for p in profiles if not ds.missing_unit_ions(p.get('raw_ions', []))]
                    progress = st.progress(0.0, text=f'正在逐样品进行 AI 独立演算（每样品 {_dv_runs} 次取中位数，共 {len(_sendable) * _dv_runs} 次 API 调用，另有 {len(profiles) - len(_sendable)} 个样品因缺单位声明不发送）…')
                    for idx, p in enumerate(profiles):
                        row_all = {'样品编号': p['sample_id'], '软件 ΣC': p.get('sum_cation'), 'AI ΣC': None, 'ΔΣC': None,
                                   '软件 ΣA': p.get('sum_anion'), 'AI ΣA': None, 'ΔΣA': None,
                                   '软件 CBE%': p.get('cbe_pct'), 'AI CBE%': None, 'ΔCBE': None, '分级': '',
                                   'CBE极差': None, 'ΣC相对极差%': None, 'ΣA相对极差%': None,
                                   '一致率%': None, '复核状态': '', '计划/实际请求': '',
                                   '采用': '', '未采用原因': '', '异常值排除': '', '结论': ''}
                        _missing_batch = ds.missing_unit_ions(p.get('raw_ions', []))
                        if _missing_batch:
                            _reason = f"缺少单位声明（离子：{'、'.join(_missing_batch)}），未发送"
                            row_all.update({'分级': '未发送', '采用': '未发送（缺单位）', '未采用原因': _reason,
                                            '结论': '⛔ 未发送：请先回核对步骤补齐单位声明'})
                            problems_all.append({'样品编号': p['sample_id'], '5次CBE值': '—（未发送）', 'AI中位数CBE%': None,
                                                 '软件 CBE%': p.get('cbe_pct'), 'ΔCBE': None, 'CBE极差': None,
                                                 '未采用原因': _reason})
                            rows_all.append(row_all)
                            progress.progress((idx + 1) / len(profiles), text=f"已完成 {idx + 1}/{len(profiles)}：{p['sample_id']}（未发送）")
                            continue
                        _pv = _batch_previews.get(p['sample_id'])
                        res_all = ds.dual_verify_cbe_multi(p['sample_id'], p.get('raw_ions', []), config=ai_cfg,
                                                           runs=_dv_runs, software_cbe=p.get('cbe_pct'),
                                                           software_reference=_software_reference(p),
                                                           preview=_pv,
                                                           authorization=_pv['digest'] if _pv else None,
                                                           require_authorization=True)
                        if res_all.get('ok'):
                            ai_d = res_all['data']
                            try:
                                a_cat = float(ai_d.get('sum_cation_meq'))
                                a_ani = float(ai_d.get('sum_anion_meq'))
                                a_cbe = float(ai_d.get('cbe_pct'))
                            except (TypeError, ValueError):
                                a_cat = a_ani = a_cbe = None
                            _spread = res_all.get('spread_cbe')
                            _rel_c = res_all.get('rel_spread_cation')
                            _rel_a = res_all.get('rel_spread_anion')
                            row_all.update({'CBE极差': round(_spread, 3) if _spread is not None else None,
                                            'ΣC相对极差%': round(_rel_c * 100, 2) if _rel_c is not None else None,
                                            'ΣA相对极差%': round(_rel_a * 100, 2) if _rel_a is not None else None})
                            if a_cbe is not None and p.get('cbe_pct') is not None:
                                d_cbe = abs(p['cbe_pct'] - a_cbe)
                                _grade = ds.dual_grade(d_cbe)
                                _adopted = res_all.get('adopted', True)
                                _reason_code = res_all.get('adopt_reason', '')
                                row_all.update({'复核状态': {'reconciled': '已机械对账', 'incomplete': '未完成复核', 'mismatch': '对账不符'}.get(res_all.get('verification_status'), '未完成复核'),
                                                '计划/实际请求': f"{res_all.get('planned_runs')}/{res_all.get('actual_requests')}",
                                                'AI ΣC': a_cat, 'ΔΣC': abs(p['sum_cation'] - a_cat) if p.get('sum_cation') is not None else None,
                                                'AI ΣA': a_ani, 'ΔΣA': abs(p['sum_anion'] - a_ani) if p.get('sum_anion') is not None else None,
                                                'AI CBE%': a_cbe, 'ΔCBE': d_cbe, '分级': _grade,
                                                '一致率%': round(max(0.0, 100.0 - min(d_cbe, 5.0) / 5.0 * 100.0), 1)})
                                _runs_txt = '、'.join(f"{r.get('cbe_pct'):.2f}" for r in (res_all.get('runs') or []) if r.get('ok'))
                                _excl_note = ('；' + str(res_all.get('exclusion_note'))) if (res_all.get('exclusion_attempted') and res_all.get('exclusion_note')) else ''
                                if not _adopted and _reason_code == 'incomplete_reconciliation':
                                    _inc = '；'.join(res_all.get('incomplete_reasons') or ['缺逐离子清单'])
                                    row_all.update({'采用': '未采用（未完成复核）', '未采用原因': _inc,
                                                    '结论': '⚠️ 未完成复核，不算已核对（仅供查看）'})
                                    problems_all.append({'样品编号': p['sample_id'], '5次CBE值': _runs_txt, 'AI中位数CBE%': a_cbe,
                                                         '软件 CBE%': p.get('cbe_pct'), 'ΔCBE': d_cbe, 'CBE极差': _spread,
                                                         '未采用原因': '未完成复核：' + _inc})
                                elif not _adopted and _reason_code == 'spread_too_large':
                                    _trig = '；'.join(res_all.get('stability_triggers') or [])
                                    row_all.update({'采用': '未采用（AI 不稳定）', '未采用原因': f"稳定性闸触发：{_trig}{_excl_note}",
                                                    '结论': '🔴 AI 不稳定，中位数未采用'})
                                    problems_all.append({'样品编号': p['sample_id'], '5次CBE值': _runs_txt, 'AI中位数CBE%': a_cbe,
                                                         '软件 CBE%': p.get('cbe_pct'), 'ΔCBE': d_cbe, 'CBE极差': _spread,
                                                         '未采用原因': f"AI 不稳定（稳定性闸触发：{_trig}）{_excl_note}"})
                                elif not _adopted and _reason_code == 'delta_too_large':
                                    row_all.update({'采用': '未采用（差异·重点复核）', '未采用原因': '中位数与软件 |ΔCBE| > 1.0',
                                                    '结论': '⚠️ 差异·重点复核（中位数照常展示，不算通过）'})
                                    problems_all.append({'样品编号': p['sample_id'], '5次CBE值': _runs_txt, 'AI中位数CBE%': a_cbe,
                                                         '软件 CBE%': p.get('cbe_pct'), 'ΔCBE': d_cbe, 'CBE极差': _spread,
                                                         '未采用原因': '差异·重点复核：中位数与软件 |ΔCBE| > 1.0'})
                                else:
                                    _excl_txt = ''
                                    if _reason_code == 'outlier_excluded' and res_all.get('excluded_run'):
                                        _excl_txt = (f"第 {(res_all.get('excluded_index') or 0) + 1} 次："
                                                     f"CBE {res_all['excluded_run'].get('cbe_pct'):+.2f}%（原值）")
                                    row_all.update({'采用': '采用（已排除 1 次异常值）' if _reason_code == 'outlier_excluded' else (
                                                        '采用（单次运行，未做稳定性判定）' if _reason_code == 'single_run' else '采用'),
                                                    '异常值排除': _excl_txt,
                                                    '结论': '✅ 一致' if _grade == '一致' else ('🟡 近似一致' if _grade == '近似一致' else '⚠️ 有差异（以软件内核为准）')})
                                _inv = res_all.get('invalid_runs') or []
                                if _inv:
                                    _inv_txt = (f"{len(_inv)} 次对账/清单无效未计入（第 {'、'.join(str(x['run']) for x in _inv)} 次：{_inv[0]['reason']}）")
                                    row_all['异常值排除'] = ((row_all.get('异常值排除') + '；') if row_all.get('异常值排除') else '') + _inv_txt
                                    if not _adopted and problems_all:
                                        problems_all[-1]['未采用原因'] += f"；另有 {len(_inv)} 次演算因对账/清单问题判无效"
                            else:
                                row_all['结论'] = '⚠️ AI 返回数值不完整'
                        elif res_all.get('adopt_reason') == 'all_runs_invalid':
                            _fail_reason = '全部运行无效/失败：' + str(res_all.get('error', '演算失败'))
                            row_all.update({'采用': '未采用（全部运行无效/失败）', '未采用原因': _fail_reason,
                                            '结论': '🔴 全部运行无效/失败，中位数未采用'})
                            problems_all.append({'样品编号': p['sample_id'], '5次CBE值': '—（无有效运行）', 'AI中位数CBE%': None,
                                                 '软件 CBE%': p.get('cbe_pct'), 'ΔCBE': None, 'CBE极差': None,
                                                 '未采用原因': _fail_reason})
                        else:
                            row_all.update({'采用': '失败', '结论': '❌ ' + str(res_all.get('error', '演算失败'))[:60]})
                        rows_all.append(row_all)
                        progress.progress((idx + 1) / len(profiles), text=f"已完成 {idx + 1}/{len(profiles)}：{p['sample_id']}")
                    progress.empty()
                    _batch_key = derived_key(_binding, 'dual_verify',
                                             {'batch': True, 'runs': _dv_runs})
                    dual_store[_batch_key] = derived_wrap(
                        {'rows': rows_all, 'problems': problems_all}, _binding,
                        {'batch': True, 'runs': _dv_runs})
                _batch_rec = dual_store.get(derived_key(
                    _binding, 'dual_verify', {'batch': True, 'runs': _dv_runs}))
                batch_rows = _batch_rec.get('rows') if isinstance(_batch_rec, dict) else None
                if batch_rows:
                    st.write(f'**批量双重验证汇总**（每样品 AI 独立演算 {_dv_runs} 次取中位数；一致率% = 100 − min(|ΔCBE|, 5) / 5 × 100；分级：|ΔCBE| ≤ 0.2 一致、0.2–1.0 近似一致、> 1.0 差异；中位数须过稳定性闸与差异闸才采用）')
                    st.dataframe(batch_rows, hide_index=True, width='stretch')
                    _cnt = {g: sum(1 for r in batch_rows if r.get('分级') == g) for g in ('一致', '近似一致', '差异')}
                    _cnt_txt = f"分级统计：一致 {_cnt['一致']} · 近似一致 {_cnt['近似一致']} · 差异 {_cnt['差异']}"
                    _n_blocked = sum(1 for r in batch_rows if r.get('分级') == '未发送')
                    if _n_blocked:
                        _cnt_txt += f" · 未发送（缺单位） {_n_blocked}"
                    st.caption(_cnt_txt)
                    _problems = _batch_rec.get('problems') if isinstance(_batch_rec, dict) else None
                    if _problems:
                        st.error(f"**问题清单**：{len(_problems)} 个样品的中位数未被采用或需重点复核，逐项如下（完整清单随结果一并写入导出的 HTML 报告）：")
                        st.dataframe(_problems, hide_index=True, width='stretch')
            _dv_sample_cur = st.session_state.get('dv_sample:' + dual_key)
            _dv_runs_cur = ds.normalize_dual_verify_runs(ai_cfg.get('dual_verify_runs'))
            dv_cur = dual_store.get(derived_key(
                _binding, 'dual_verify',
                {'sample_id': _dv_sample_cur, 'runs': _dv_runs_cur})) \
                if _dv_sample_cur else None
            if dv_cur and not derived_classify(
                    dv_cur.get('binding'), _binding, 'dual_verify',
                    record_options=dv_cur.get('options'),
                    current_options={'sample_id': _dv_sample_cur,
                                     'runs': _dv_runs_cur})[0]:
                dv_cur = None
            if dv_cur and dv_cur.get('ok'):
                if dv_cur.get('adopted') is False and dv_cur.get('adopt_reason') == 'spread_too_large':
                    st.error(f"样品 **{dv_cur['sample_id']}** 双重验证结果：{dv_cur['verdict']}")
                elif dv_cur.get('adopted') is False:
                    st.warning(f"样品 **{dv_cur['sample_id']}** 双重验证结果：{dv_cur['verdict']}")
                else:
                    st.success(f"样品 **{dv_cur['sample_id']}** 双重验证结果：{dv_cur['verdict']}")
                st.dataframe([
                    {'指标': '阳离子总量 ΣC (meq/L)', '软件内核': round(dv_cur['sw_cat'], 3) if dv_cur['sw_cat'] is not None else None,
                     'AI 独立演算': round(dv_cur['ai_cat'], 3) if dv_cur['ai_cat'] is not None else None,
                     '绝对差值': round(dv_cur['diff_cat'], 4) if dv_cur['diff_cat'] is not None else None},
                    {'指标': '阴离子总量 ΣA (meq/L)', '软件内核': round(dv_cur['sw_ani'], 3) if dv_cur['sw_ani'] is not None else None,
                     'AI 独立演算': round(dv_cur['ai_ani'], 3) if dv_cur['ai_ani'] is not None else None,
                     '绝对差值': round(dv_cur['diff_ani'], 4) if dv_cur['diff_ani'] is not None else None},
                    {'指标': 'CBE (%)', '软件内核': round(dv_cur['sw_cbe'], 3) if dv_cur['sw_cbe'] is not None else None,
                     'AI 独立演算': round(dv_cur['ai_cbe'], 3) if dv_cur['ai_cbe'] is not None else None,
                     '绝对差值': round(dv_cur['diff_cbe'], 4) if dv_cur['diff_cbe'] is not None else None},
                    {'指标': '水化学类型', '软件内核': dv_cur['sw_type'], 'AI 独立演算': dv_cur['ai_type'], '绝对差值': dv_cur['verdict']},
                ], hide_index=True, width='stretch')
                if dv_cur.get('steps'):
                    st.caption('AI 演算步骤：' + str(dv_cur['steps']))
                _runs_ok = [r for r in (dv_cur.get('runs') or []) if r.get('ok')]
                if _runs_ok:
                    st.write(f'**AI {len(dv_cur.get("runs") or [])} 次独立演算明细**（下方比对与分级均以中位数为准）')
                    st.dataframe([{'次数': i + 1, 'AI ΣC (meq/L)': round(r['sum_cation_meq'], 4),
                                   'AI ΣA (meq/L)': round(r['sum_anion_meq'], 4),
                                   'AI CBE%': round(r['cbe_pct'], 3)} for i, r in enumerate(_runs_ok)],
                                 hide_index=True, width='stretch')
                if dv_cur.get('verification_status') != 'reconciled':
                    st.warning('复核状态：未完成复核（缺逐离子清单或旧格式记录），不算已核对；'
                               f"计划/实际请求 {dv_cur.get('planned_runs')}/{dv_cur.get('actual_requests')}。")
                _runs_invalid = [(i + 1, r) for i, r in enumerate(dv_cur.get('runs') or [])
                                 if not r.get('ok') and r.get('error_kind') in ('breakdown_invalid', 'arithmetic_invalid', 'reconciliation_invalid', 'bad_response')]
                if _runs_invalid:
                    st.warning('以下演算因对账/清单问题被判无效、未计入中位数与稳定性统计（失败轮次保留）：' +
                               '；'.join(f"第 {i} 次：{r.get('error', '')}" for i, r in _runs_invalid))
                    _stab_txt = (f"稳定性：CBE 极差 {dv_cur.get('spread_cbe'):.3f} 个百分点"
                                 f"（本样品阈值 {dv_cur.get('cbe_spread_gate')}）；"
                                 f"ΣC 相对极差 {(dv_cur.get('rel_spread_cation') or 0) * 100:.2f}%、"
                                 f"ΣA 相对极差 {(dv_cur.get('rel_spread_anion') or 0) * 100:.2f}%（阈值 3%）")
                    st.caption(_stab_txt)
                    if dv_cur.get('excluded_run'):
                        _ex = dv_cur['excluded_run']
                        st.info(f"ℹ️ **已排除 1 次异常值**：第 {(dv_cur.get('excluded_index') or 0) + 1} 次演算"
                                f"（ΣC {_ex.get('sum_cation_meq')}、ΣA {_ex.get('sum_anion_meq')}、"
                                f"CBE {_ex.get('cbe_pct'):+.2f}%），上方中位数与比对采用其余 {len(_runs_ok) - 1} 次的结果。")
                    if dv_cur.get('adopted') is False and dv_cur.get('adopt_reason') == 'spread_too_large':
                        _cbe_list = '、'.join(f"{r['cbe_pct']:.2f}" for r in _runs_ok)
                        _trig = '；'.join(dv_cur.get('stability_triggers') or [])
                        st.error(f"🔴 **AI 不稳定，本样品中位数不予采用。** 触发判据：{_trig}。"
                                 f"{len(_runs_ok)} 次 CBE 原值：{_cbe_list}；极差 {dv_cur.get('spread_cbe'):.3f} 个百分点。"
                                 "建议复核原始数据与单位声明后重新演算，或以软件内核结果为准。")
                        if dv_cur.get('exclusion_attempted'):
                            st.caption('注：' + str(dv_cur.get('exclusion_note') or ''))
                    elif dv_cur.get('adopted') is False and dv_cur.get('adopt_reason') == 'delta_too_large':
                        st.warning("⚠️ **差异·重点复核**：中位数稳定性合格，但与软件 |ΔCBE| > 1.0，中位数照常展示、不算通过。"
                                   "请按上方逐项差值与 AI 演算步骤定位差异来源。")

    # ---------- 导出前溯源自查（后置引导：只提示不阻断，标签照旧保留） ----------
    _prov_exp = provenance_for_batch(batch, view.project_id, ctx['batch_id'])
    if _prov_exp:
        with st.expander('🧾 导出前溯源自查（不补齐也能导出，报告保留未核实标签）'):
            if _prov_exp['items']:
                st.markdown('**待补齐 / 待核实项：**')
                for _item in _prov_exp['items']:
                    st.markdown('• ' + _item)
                if st.button('前往核对输入补齐', key='prov_export_goto_review'):
                    go(ctx, 1)
            else:
                st.success('本批全部输入列的指标、单位与来源均已确认，无待补齐项。')
            st.caption('本清单只汇总当前声明与核实状态，不改变任何判定：未补齐时报告与结果包仍按现有规则标注数据身份。')

    # ---------- 图文分析报告 ----------
    st.subheader('📄 生成图文分析报告（HTML / 可打印 PDF）')
    _exp_tiles = st.columns(3)
    _exp_tiles[0].markdown(_tile_html('📄 图文分析报告（HTML）', '',
        '汇总 KPI、数据质量评估、Piper/Gibbs/CBE 图、AI 解读与双重验证；浏览器打开即可打印或另存 PDF。'),
        unsafe_allow_html=True)
    _exp_tiles[1].markdown(_tile_html('🗂️ 审计结果包（ZIP）', '',
        '本批精确数值、来源追溯与状态说明；下方勾选确认后生成并登记。'),
        unsafe_allow_html=True)
    _exp_tiles[2].markdown(_tile_html('🧾 发布回执', '',
        '导出登记凭证，含结果包 SHA256 指纹，可核验文件完整性与版本。'),
        unsafe_allow_html=True)
    st.caption('自动汇总 KPI、数据可用性与准确性评估、Piper/Gibbs/CBE 图、AI 解读与双重验证结果；下载后用浏览器打开即可打印或另存为 PDF。')
    notice_lines = []
    if artifact.get('external_input_notice'):
        notice_lines.append(artifact['external_input_notice'])
    if any(isinstance(g, dict) and g.get('source_classification') in ('synthetic', 'simulated') for g in artifact.get('external_input_authorizations', [])):  # R11 结构化判定，备注不翻转
        notice_lines.append('本批包含模拟 / 测试数据，非实测科研结论。')
    # 批 08：报告只纳入绑定仍为当前的派生结果；历史 AI/SI/双验不混入。
    _diag_rec = diag_store.get(diag_key)
    _ai_text = _diag_rec.get('text', '') if isinstance(_diag_rec, dict) and derived_classify(
        _diag_rec.get('binding'), _binding_qc, 'ai_diagnosis',
        record_options=_diag_rec.get('options'),
        current_options={'model': ai_cfg.get('model')})[0] else ''
    _rep_runs = ds.normalize_dual_verify_runs(ai_cfg.get('dual_verify_runs'))
    _batch_rec = dual_store.get(derived_key(_binding, 'dual_verify',
                                            {'batch': True, 'runs': _rep_runs}))
    _batch_rows = _batch_rec.get('rows') if isinstance(_batch_rec, dict) and derived_classify(
        _batch_rec.get('binding'), _binding, 'dual_verify',
        record_options=_batch_rec.get('options'),
        current_options={'batch': True, 'runs': _rep_runs})[0] else None
    _si_rec = st.session_state.get('phreeqc_si_runs', {}).get(derived_input_key(_binding))
    if _si_rec and not derived_classify(
            _si_rec.get('binding'), _binding, 'si',
            record_options=_si_rec.get('options'),
            # R04：扩展身份变化使旧 SI 失效，不纳入报告。
            current_options=si_current_options(
                PROGRAM_HOME,
                (_si_rec.get('options') or {}).get('temperature_c', 25.0)))[0]:
        _si_rec = None
    anonymous_report = st.toggle(
        '匿名分享报告（整份报告样品编号改为样品1、样品2…）', value=False,
        key='anonymous_report:' + ctx['batch_id'],
        help='开启后报告正文、图件、QC、AI 解读、双重验证与 SI 表均不含'
             '原样品编号，项目/批次/操作者亦不进分享件；治理标签保留。'
             '下载前自动预检，命中残留即阻断下载。')
    report_html = build_html_report(
        project_name=ctx.get('workspace_title') or Path(ctx['project_path']).name,
        batch_name=batch['source']['filename'],
        actor=ctx.get('actor') or '未填写',
        profiles=profiles,
        region=new_region,
        water_body=new_wb,
        qc_findings=qc_findings,
        ai_diagnosis=_ai_text,
        dual_verify=dv_cur,
        dual_verify_batch=_batch_rows,
        dual_verify_batch_runs=_rep_runs if _batch_rows else None,
        phreeqc_si=_si_rec,
        object_id=selected['object_id'],
        revision_id=view.revision_id,
        notice_lines=notice_lines,
        show_piper_labels=show_piper_labels,
        anonymous_charts=anonymous_charts,
        anonymous_report=anonymous_report,
    )
    _leaks = anonymous_report_precheck(
        report_html, profiles,
        project_title=ctx.get('workspace_title') or '',
        # R10：回退项目目录名（无标题时报告项目名即目录名，有标题时
        # 目录名仍可能残留在 AI/QC 文本）与地区名一并进长标识名单。
        project_path=ctx.get('project_path') or '',
        region=[new_region or '', ctx.get('region') or ''],
        batch_filename=batch['source']['filename'],
        actor=ctx.get('actor') or '',
        object_id=selected['object_id'],
        revision_id=view.revision_id,
    ) if anonymous_report else []
    if _leaks:
        st.error('匿名报告预检未通过，已阻断下载：' + '；'.join(_leaks[:5]))
    else:
        st.download_button(
            '📥 下载图文分析报告 (.html)',
            data=report_html.encode('utf-8'),
            file_name=('HydroChem_Report_anonymous.html' if anonymous_report
                       else f"HydroChem_Report_{ctx['batch_id'][:8]}.html"),
            mime='text/html',
            type='primary',
            key='download_html_report:' + derived_key(
                {**_binding_qc, 'si_identity': derived_si_identity(_si_rec),
                 'anonymous_report': anonymous_report}, 'report'),
        )
    st.subheader('导出本批结果')
    st.caption('包含精确数值、来源追溯和状态说明。包中可能含样品编号与内部信息，请核对分享对象。')
    with st.form('export:' + ctx['batch_id'] + ':' + view.revision_id):
        ack = st.checkbox('我了解导出包含样品与追溯信息，并确认有权导出', key='export_ack:'+view.revision_id)
        submitted = st.form_submit_button('生成本批结果包', type='primary')
    if submitted:
        if not ack:
            st.warning('请先确认导出范围和分享权限。')
        else:
            action(ctx, '正在生成并登记导出包', lambda: ExportService(ctx['project_path'], actor=ctx['actor']).submit(
                {'mode': 'minimal_results', 'batch_id': ctx['batch_id']}, command_id=str(uuid4()), expected_revision=view.revision_id))
    exports = view.state.get('exports', {}).get('objects', {})
    matching = [r for r in exports.values() if r['request'].get('batch_id') == ctx['batch_id'] and r['request']['mode'] == 'minimal_results']
    if matching:
        latest = max(matching, key=lambda r: r['created_at'])
        status, reasons = content_status(latest, view.state, export_identity())
        if status != 'current':
            revoke_download_ready(st.session_state)
            st.warning('本批结果包暂不可作为当前结果下载。' + '；'.join(reasons))
            if status == 'unapproved_identity':
                st.caption('重复生成不能解决身份审批问题。需要查阅原包时，请在完整审计与导出页明确选择历史快照。')
            elif status == 'invalidated':
                st.caption('请核对变更后重新生成，原包按历史保留。')
            return
        st.success('结果包已生成，无需重复生成。')
        st.caption('可以直接保存到本机文件夹；也可以使用下方的浏览器下载。')
        if st.button('保存结果包到本机文件夹', key='save_export_local', type='primary'):
            try:
                with st.spinner('正在核验结果包、发布回执并保存到本机…'):
                    local = save_export_to_folder(ExportService(ctx['project_path'], actor=ctx['actor']),
                        latest['export_id'], expected_revision=view.revision_id, destination=EXPORTS)
                st.session_state['workspace_local_export'] = {
                    'project': view.project_id, 'batch': ctx['batch_id'], 'export_id': latest['export_id'], **local}
            except Exception as exc:
                # R08：本机保存失败撤销下载就绪，旧 ZIP/回执按钮不再显示；
                # 历史导出文件与本地保存记录保留，不在此删除。
                revoke_download_ready(st.session_state)
                st.error('本机保存未完成：' + str(exc))
        saved = st.session_state.get('workspace_local_export', {})
        if (saved.get('project'), saved.get('batch'), saved.get('export_id')) == (view.project_id, ctx['batch_id'], latest['export_id']):
            st.success('结果 ZIP 和发布回执已保存到本机。')
            st.code(saved['directory'], language=None)
            if st.button('打开结果所在文件夹', key='open_export_folder'):
                try:
                    os.startfile(saved['directory'])
                except OSError:
                    st.info('请复制上面的路径，在文件资源管理器中打开。')
        # Downloads go through the existing currentness and byte-hash checks.
        if st.button('核验并准备下载', key='prepare_download'):
            try:
                ex = ExportService(ctx['project_path'], actor=ctx['actor'])
                download = ex.read_download(latest['export_id'], expected_revision=view.revision_id)
                receipt = ex.get_publication_receipt(latest['export_id'], expected_revision=view.revision_id)
                st.session_state['workspace_download'] = {'project': view.project_id, 'batch': ctx['batch_id'],
                    'revision': view.revision_id, 'download': download, 'receipt': receipt}
            except Exception as exc:
                # R08：预检失败撤销就绪状态，旧下载按钮不得继续显示；
                # 历史导出文件保留在项目/本地目录，不在此删除。
                revoke_download_ready(st.session_state)
                st.error('下载预检未通过：' + str(exc))
        dl = st.session_state.get('workspace_download', {})
        if (dl.get('project'), dl.get('batch'), dl.get('revision')) == (view.project_id, ctx['batch_id'], view.revision_id):
            a, b = st.columns(2)
            a.download_button('下载结果 ZIP', dl['download']['data'], dl['download']['filename'], mime='application/zip', on_click='ignore', key='download_zip')
            b.download_button('下载发布回执', json.dumps(dl['receipt'], ensure_ascii=False, indent=2), 'publication_receipt.json', mime='application/json', on_click='ignore', key='download_receipt')
            st.caption('ZIP SHA256：' + dl['download']['sha256'])


def render_workspace():
    apply_data_root()
    cache = st.session_state.setdefault('workspace_cache', VerifiedViewCache())
    if 'hydro_guided_context' not in st.session_state:
        saved = read_local_preferences(PREFERENCES)
        token = st.query_params.get('workspace')
        prefs = saved.get('workspaces', {}).get(token, {}) if token else saved.get('last', saved)
        st.session_state['hydro_guided_context'] = {**prefs, 'drafts': {}, 'route': 'prepare', 'theme_mode': 'system',
            'last_read_revision': None, 'stale_notice': None}
    ctx = st.session_state['hydro_guided_context']
    ctx.setdefault('drafts', {})
    with st.sidebar:
        if LOGO_PATH.exists():
            _logo_col, _title_col = st.columns([1, 4], vertical_alignment='center')
            with _logo_col:
                st.image(str(LOGO_PATH), width=48)
            with _title_col:
                st.subheader('HydroChem')
        else:
            st.subheader('💧 HydroChem')
        st.caption('水样分析工作台 · 本地运行')
        if ctx.get('project_path'):
            st.write('**' + (ctx.get('workspace_title') or Path(ctx['project_path']).name) + '**')
            st.caption('操作者：' + str(ctx.get('actor') or '未填写'))
            if st.button('切换 / 新建项目', key='switch_workspace', width='stretch'):
                remember(ctx)
                ctx.clear()
                ctx.update(drafts={}, route='prepare', theme_mode='system')
                cache.clear()
                # 批 08：切项目清扩展快照，旧项目派生结果只留历史不冒用。
                st.session_state.pop('workspace_current_batch', None)
                st.session_state.pop('workspace_download', None)
                remember(ctx)
                st.rerun()
            st.caption('切换只返回项目列表，不会删除已保存的项目或结果。')
        st.caption('HydroChem 1.5.0 固定使用浅色主题，暂不支持切换深色或跟随系统。')
    if not ctx.get('project_path') or not ctx.get('actor'):
        render_home(ctx)
        return
    try:
        svc = QualityService(ctx['project_path'], actor=ctx['actor'])
        t = time.perf_counter()
        with st.spinner('正在核验项目…'):
            view, reused = cache.read(svc)
        elapsed = time.perf_counter() - t
    except Exception as exc:
        st.error('项目尚不能读取：' + str(exc))
        render_open(ctx)
        return
    if view.state is None or not view.writes_allowed:
        st.error('项目保护检查未通过：' + '；'.join(view.blockers))
        st.info('未自动迁移、修复或重算。请保留原件并使用对应版本复核。')
        render_open(ctx)
        return
    if ctx.get('project_id') and ctx['project_id'] != view.project_id:
        st.error('项目身份变化，请明确重新打开。')
        return
    if ctx.get('last_read_revision') not in (None, view.revision_id):
        ctx['drafts'].clear()
        st.warning('项目已被其他操作更新。已载入当前版本；请重新核对本次未提交的确认。')
    ctx['last_read_revision'] = view.revision_id
    batches = view.state['batches']
    if ctx.get('batch_id') not in batches:
        ctx['batch_id'] = next(iter(batches)) if len(batches) == 1 else None
    with st.sidebar:
        if batches:
            # One stable widget per project. A key containing the selected ID
            # can resurrect an older widget's empty selection on a later run.
            options = list(batches) if len(batches) == 1 else [None, *batches]
            batch_key = 'workspace_batch:' + view.project_id
            next_batch = st.session_state.pop('workspace_next_batch', None)
            if (batch_key not in st.session_state or st.session_state[batch_key] not in options
                    or next_batch and next_batch[0] == view.project_id):
                st.session_state[batch_key] = ctx.get('batch_id')
            selected = st.selectbox('当前数据批次', options, index=None,
                format_func=lambda bid: '请选择要处理的数据' if bid is None else batch_label(bid, batches[bid]),
                key=batch_key)
            if selected != ctx.get('batch_id'):
                ctx['batch_id'] = selected
                ctx['drafts'].clear()
                st.session_state.pop('workspace_download', None)
                st.session_state.pop('workspace_current_batch', None)
                remember(ctx)
                st.rerun()
        if st.button('重新完整核验', key='force_verify', width='stretch'):
            cache.clear()
            st.rerun()
        with st.expander('特殊问题 / 详细工具'):
            st.page_link('pages/4_分步输入准备.py', label='ND、检测限与重复问题')
            st.page_link('pages/6_R3_输入准备.py', label='详细输入准备')
            st.page_link('pages/5_配对与CBE_分步衔接.py', label='原始 / 修正表配对')
            st.page_link('pages/7_QC与诊断.py', label='详细质量检查')
            st.page_link('pages/8_审计与最小导出.py', label='完整审计与导出')
        st.caption(f"{'已核验文件未变化' if reused else '完整核验完成'} · {elapsed:.2f} 秒")
        with st.expander('保存位置与版本'):
            st.code(str(view.path), language=None)
            st.caption('实际生效目录：' + effective_dirs_label()
                       + '（可在首页「数据保存位置」更改）')
            st.caption('项目 ' + view.project_id + '\n\n版本 ' + view.revision_id)
    st.title('水样分析工作台')
    bid = ctx.get('batch_id')
    batch = batches.get(bid)
    if batch:
        st.caption('当前处理：' + batch_label(bid, batch))
    # ---------- 顶部内联统计行（项目 · 批次 · 地区与水体 · DeepSeek 状态） ----------
    try:
        _secrets_obj = st.secrets
    except Exception:
        _secrets_obj = None
    _ai_cfg_bar = ds.resolve_config(ds.effective_secrets(_secrets_obj),
                                    overrides=st.session_state.get('ds_overrides'))
    if not _ai_cfg_bar['configured']:
        _ds_badge = '⚪ DeepSeek 未配置'
    elif st.session_state.get('ds_verified_key') == _ai_cfg_bar['api_key'] and \
            st.session_state.get('ds_verified_endpoint') == _ai_cfg_bar['base_url']:
        _ds_badge = '✅ DeepSeek 已连通'
    else:
        _ds_badge = '⏳ DeepSeek 待验证'
    _rules_n = len(normalize_rules(ctx.get('water_body_rules'))) if ctx.get('water_body_rules') else 0
    _region_txt = (ctx.get('region') or '地区未填') + f" · 默认{ctx.get('water_body') or '地下水'}＋{_rules_n} 条水体规则"
    _proj_txt = ctx.get('workspace_title') or (Path(ctx['project_path']).name if ctx.get('project_path') else '未打开项目')
    _batch_txt = batch_label(bid, batch) if batch else '未选择批次'
    _status_line = ' · '.join([
        '项目 ' + str(_proj_txt),
        '批次 ' + str(_batch_txt),
        '地区与水体 ' + _region_txt,
        _ds_badge,
    ])
    st.markdown(f'<div class="hc-inlinestats hc-glassbar">{html.escape(_status_line)}</div>',
                unsafe_allow_html=True)
    # ---------- 溯源状态胶囊（静默常驻：只读展示，不弹窗、不阻断计算与出图） ----------
    _prov = provenance_for_batch(batch, view.project_id, bid) if batch else None
    if _prov:
        st.markdown(
            f'<div class="hc-provcapsule hc-prov-{_prov["level"]}">'
            f'<span class="hc-provdot"></span>数据溯源 · {html.escape(_prov["label"])}'
            f'<span class="hc-provcount">{_prov["total"]} 列输入</span></div>',
            unsafe_allow_html=True)
        if _prov['items']:
            with st.expander(f'溯源完整性清单 · 还差 {len(_prov["items"])} 项（点开补齐，不补也能继续）'):
                for _item in _prov['items']:
                    st.markdown('• ' + _item)
                st.caption('补齐入口在「2 核对输入」：逐列确认单位与来源；外部处理数据如需改标原始实测，须先在详细工具中登记证据并正式核实。未补齐不影响计算与导出，报告会继续保留现有的未核实状态标签。')
                if st.button('前往核对输入', key='prov_goto_review'):
                    go(ctx, 1)
    notice_slot = st.empty()
    notice = ctx.pop('workspace_notice', None)
    if notice:
        (notice_slot.warning if ctx.pop('workspace_notice_kind', 'success') == 'warning' else notice_slot.success)(notice)
    next_tab = st.session_state.pop('workspace_next_tab', None)
    if next_tab: st.session_state['workspace_tab'] = next_tab
    if 'workspace_tab' not in st.session_state:
        st.session_state['workspace_tab'] = ctx.get('workspace_tab') or TABS[0]
    tab = st.radio('工作步骤', TABS,
                   horizontal=True, key='workspace_tab', label_visibility='collapsed')
    if tab != ctx.get('workspace_tab'):
        ctx['workspace_tab'] = tab
        remember(ctx)
    st.markdown(_steps_html(TABS.index(tab) if tab in TABS else 0),
                unsafe_allow_html=True)
    st.divider()
    with st.empty().container():
        if tab == TABS[0]:
            render_import(ctx, svc, view, batch)
        elif batch is None:
            st.info('先导入文件，或在左侧选择一个数据批次。')
            if st.button('前往导入', type='primary'): go(ctx, 0)
        elif tab == TABS[1]: render_review(ctx, svc, view, batch)
        elif tab == TABS[2]: render_calculate(ctx, svc, view, batch)
        else: render_results(ctx, svc, view, batch)
