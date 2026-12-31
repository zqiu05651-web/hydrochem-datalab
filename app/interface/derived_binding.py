"""派生结果绑定与失效判定（修复批 08 / 任务 08）。

图件、SI、论文初稿、AI 解读、双重验证与图文报告都是派生输出：它们
只能在真实输入摘要与对象 ID 都与当前一致时作为当前结果展示/下载/
纳入报告。判定依据（按派生种类取相关字段）：

- 项目 / 批次 / CBE 结果对象 ID：一切派生结果；
- 输入摘要 profiles_digest（样品实际数值、分组、水体类型等剖面全量）；
- 地区 region、分组 grouping_digest：初稿 / AI 解读（图件与 SI 的
  数值不依赖地区，分组已含在剖面水体类型中）；
- QC 身份（当前 QC 对象 / 配置 / 分支）：初稿 / AI 解读；
- SI 身份（SI 结果摘要）：纳入 SI 的初稿；
- 选项 options（SI 温度、图种选择、初稿是否纳入 SI 与模型等）。

失效的派生结果标为历史：保留原件与生成信息供查，但停止展示为当前
结论、停止下载与纳入报告，须按当前输入重新生成。无绑定字段的历史
会话记录（批 08 前生成）一律按未绑定历史处理，不冒用为当前。
"""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4

FIELD_LABELS = {
    'project_id': '项目', 'batch_id': '批次', 'cbe_object_id': 'CBE结果对象',
    'profiles_digest': '输入数值摘要', 'region': '采样地区',
    'grouping_digest': '水体分组', 'qc_identity': 'QC结果/配置',
    'si_identity': 'SI结果', 'options': '生成选项',
}

# 每种派生结果的相关绑定字段（其余字段变化不使该结果失效）。
RELEVANT_FIELDS = {
    'charts': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest'),
    'si': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest'),
    'draft': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest',
              'region', 'grouping_digest', 'qc_identity', 'si_identity'),
    'ai_diagnosis': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest',
                     'region', 'grouping_digest', 'qc_identity'),
    'dual_verify': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest'),
    'report': ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest',
               'region', 'grouping_digest', 'qc_identity', 'si_identity'),
}

KIND_LABELS = {
    'charts': '学术图件', 'si': '饱和指数SI', 'draft': '论文初稿',
    'ai_diagnosis': 'AI解读', 'dual_verify': 'AI双重验证', 'report': '图文报告',
    'cbe': 'CBE计算结果', 'qc': 'QC检查结果', 'diagnostics': 'QC诊断',
    'export': '已发布结果包', 'cleaning': '清洗结果', 'snapshot': '扩展页输入快照',
}


def digest(value) -> str:
    """规范 JSON 摘要；非 JSON 值以 repr 兜底，NaN 显式标记不静默相等。"""
    def default(obj):
        if isinstance(obj, float) and obj != obj:
            return '__nan__'
        return repr(obj)
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':'), default=default)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def profiles_digest(profiles) -> str:
    return digest(list(profiles or []))


def grouping_digest(resolved_map) -> str:
    return digest({str(k): (v or {}).get('water_body')
                   for k, v in sorted((resolved_map or {}).items())})


def qc_identity(state, batch_id):
    """当前 QC 身份：仅当当前指针对象确实为当前结果时才有身份。"""
    batch = (state or {}).get('batches', {}).get(batch_id) or {}
    quality = batch.get('quality', {}) or {}
    qid = (quality.get('current') or {}).get('quality')
    artifact = (quality.get('artifacts') or {}).get(qid)
    if not artifact:
        return None
    try:
        from quality_dependencies import artifact_current as quality_current
        if not quality_current(state, batch_id, artifact):
            return None
    except Exception:
        return None
    binding = artifact.get('binding') or {}
    return {'object_id': qid,
            'profile_id': binding.get('profile_id') or quality.get('profile_id'),
            'branch': binding.get('branch')
            or (artifact.get('request') or {}).get('branch'),
            'dependencies': artifact.get('dependencies')}


def si_identity(si_record):
    if not si_record or not si_record.get('rows'):
        return None
    return digest({'rows': si_record.get('rows'),
                   'options': si_record.get('options'),
                   'binding': si_record.get('binding')})


def make_binding(*, project_id, batch_id, cbe_object_id, profiles,
                 region='', grouping=None, qc=None, si=None):
    return {
        'project_id': project_id, 'batch_id': batch_id,
        'cbe_object_id': cbe_object_id,
        'profiles_digest': profiles_digest(profiles),
        'region': (region or '').strip(),
        'grouping_digest': grouping_digest(grouping) if grouping is not None else None,
        'qc_identity': qc, 'si_identity': si,
    }


def input_key(binding) -> str:
    """会话键：真实输入摘要 + 对象 ID（不含地区/QC/SI 的图件与 SI 共用）。"""
    return digest({k: binding.get(k) for k in
                   ('project_id', 'batch_id', 'cbe_object_id', 'profiles_digest')})


def derived_key(binding, kind, options=None) -> str:
    fields = RELEVANT_FIELDS[kind]
    return digest({'kind': kind,
                   'binding': {k: binding.get(k) for k in fields},
                   'options': options or {}})


def classify(record_binding, current_binding, kind, *,
             record_options=None, current_options=None):
    """返回 (is_current, changed_labels)。无绑定记录永远不是当前。"""
    if not isinstance(record_binding, dict) or not record_binding:
        return False, ['未绑定（批08前生成，无法核验输入）']
    if not isinstance(current_binding, dict):
        return False, ['当前输入不可核验']
    changed = [FIELD_LABELS[k] for k in RELEVANT_FIELDS[kind]
               if record_binding.get(k) != current_binding.get(k)]
    if (record_options or {}) != (current_options or {}):
        changed.append(FIELD_LABELS['options'])
    return not changed, changed


def wrap_record(payload, binding, options=None):
    record = dict(payload) if isinstance(payload, dict) else {'text': payload}
    record['binding'] = binding
    record['options'] = options or {}
    return record


def record_binding(record):
    return record.get('binding') if isinstance(record, dict) else None


def record_options(record):
    return record.get('options') if isinstance(record, dict) else None


# ------------------------------------------------------------ 会话派生清单
_SESSION_STORES = (
    ('academic_charts_runs', 'charts'),
    ('phreeqc_si_runs', 'si'),
    ('writing_drafts', 'draft'),
    ('workspace_ai_diagnosis', 'ai_diagnosis'),
    ('workspace_dual_verify', 'dual_verify'),
)


def collect_session_derived(session) -> list[dict]:
    """枚举会话中的派生结果（含无绑定的历史记录），供预览与标历史。"""
    records = []
    for store_name, kind in _SESSION_STORES:
        store = (session or {}).get(store_name) or {}
        if not isinstance(store, dict):
            continue
        for key, record in store.items():
            if record in (None, '', {}, []):
                continue
            records.append({'kind': kind, 'store': store_name, 'key': key,
                            'label': KIND_LABELS[kind],
                            'binding': record_binding(record),
                            'options': record_options(record)})
    snapshot = (session or {}).get('workspace_current_batch') or {}
    if snapshot.get('profiles'):
        records.append({'kind': 'snapshot', 'store': 'workspace_current_batch',
                        'key': snapshot.get('state_key', ''),
                        'label': KIND_LABELS['snapshot'],
                        'binding': snapshot.get('binding'), 'options': {}})
    return records


def historical_session_records(session, current_binding, *, project_id, batch_id):
    """同项目同批、但与当前输入不一致的派生记录（标历史提示用）。"""
    out = []
    for record in collect_session_derived(session):
        binding = record['binding']
        if not isinstance(binding, dict):
            continue
        if binding.get('project_id') != project_id or binding.get('batch_id') != batch_id:
            continue
        kind = record['kind'] if record['kind'] in RELEVANT_FIELDS else 'si'
        is_current, changed = classify(binding, current_binding, kind,
                                       record_options=record['options'],
                                       current_options=record['options'])
        if not is_current:
            out.append({**record, 'changed': changed})
    return out


# ------------------------------------------------------------ 影响预览
def impact_preview(state, *, project_id, batch_id, session=None) -> list[dict]:
    """更正/撤销提交前预览：列出当前有效、提交后将失效的对象。

    判定口径与真实依赖一致：清洗/CBE 按本批（及依赖本批的配对对象）；
    QC 依赖摘要含全部批次上游、导出内容依赖含全部批次，故任一批
    更正都会使全项目当前 QC/诊断/已发布包失效——预览如实全列，
    不只列本批。已是历史的对象不重复列（保留原件与回执不变）。
    """
    items = []

    def add(kind, object_id, owner_batch, reason):
        items.append({'kind': kind, 'label': KIND_LABELS.get(kind, kind),
                      'object_id': object_id, 'batch_id': owner_batch,
                      'effect': '将失效并标历史（原件保留）', 'reason': reason})

    batches = (state or {}).get('batches', {})
    batch = batches.get(batch_id) or {}
    cleaning = ((batch.get('preparation') or {}).get('artifacts') or {}).get('cleaning') or {}
    if cleaning.get('status') == 'completed':
        add('cleaning', None, batch_id, '更正/撤销后须按新输入重新清洗')
    try:
        from application.calculation_workflow import artifact_current as cbe_current
    except Exception:
        cbe_current = lambda s, a: a.get('status') == 'completed'  # noqa: E731
    for owner, owner_batch in batches.items():
        for oid, artifact in ((owner_batch.get('analysis') or {}).get('artifacts') or {}).items():
            if artifact.get('status') != 'completed':
                continue
            deps = artifact.get('dependencies') or {}
            if batch_id not in deps:
                continue
            if cbe_current(state, artifact):
                add('cbe', oid, owner, '依赖的准备输入将变化，须重新计算')
    for owner, owner_batch in batches.items():
        quality = owner_batch.get('quality') or {}
        current = quality.get('current') or {}
        for pointer, kind in (('quality', 'qc'), ('diagnostics', 'diagnostics')):
            oid = current.get(pointer)
            artifact = (quality.get('artifacts') or {}).get(oid)
            if not artifact or artifact.get('status') != 'completed':
                continue
            try:
                from quality_dependencies import artifact_current as quality_current
                if not quality_current(state, owner, artifact):
                    continue
            except Exception:
                continue
            add(kind, oid, owner, 'QC依赖含全部批次上游输入，须重新运行')
    exports = ((state or {}).get('exports') or {}).get('objects') or {}
    if exports:
        from batch5.export_dependencies import content_status, semantic_identity
        identity = semantic_identity()
    for eid, record in exports.items():
        # Use the download gate's full decision, including production-time approval.
        status, _ = content_status(record, state, identity)
        if status != 'current':
            continue
        add('export', eid, record.get('batch_id'),
            '发布包内容依赖将变化，原包与回执按历史保留')
    for record in collect_session_derived(session or {}):
        binding = record['binding']
        if not isinstance(binding, dict) or binding.get('project_id') != project_id:
            continue
        same_batch = binding.get('batch_id') == batch_id
        # 他批图件/SI 数值不依赖本批；他批初稿/AI 绑定全项目 QC 依赖。
        if not same_batch and record['kind'] not in ('draft', 'ai_diagnosis'):
            continue
        add(record['kind'], None, binding.get('batch_id'),
            '依赖的输入摘要/对象将变化，停止作为当前输出')
    return items


# ------------------------------------------------------------ 快照核验
def verify_snapshot(session_batch, ctx, service_factory=None):
    """扩展页入口核验：会话快照必须与当前打开项目/批次的真实状态一致。

    返回 (status, reasons, current_binding)：status 为 'current' 时
    current_binding 为按当前真实状态重算的绑定；否则为历史/不可用，
    reasons 说明哪一项不一致。切项目/切批/更正/撤销/重算后旧快照
    在此被拦下，不冒用旧结论。
    """
    snapshot = session_batch or {}
    profiles = snapshot.get('profiles') or []
    if not profiles:
        return 'empty', ['尚无已核验批次结果'], None
    binding = snapshot.get('binding')
    if not isinstance(binding, dict) or not binding:
        return 'historical', ['快照未绑定输入摘要（批08前生成），请回工作台重新进入结果页'], None
    ctx = ctx or {}
    if not ctx.get('project_path') or not ctx.get('actor') or not ctx.get('batch_id'):
        return 'historical', ['当前未打开项目/批次，快照不能作为当前结果'], None
    if binding.get('batch_id') != ctx.get('batch_id'):
        return 'historical', ['快照属于其他批次（切批后不冒用）'], None
    try:
        if service_factory is None:
            from quality_service import QualityService
            service_factory = lambda path, actor: QualityService.open_project(path, actor=actor)  # noqa: E731
        svc = service_factory(ctx['project_path'], ctx['actor'])
        view = svc.get_project_view()
    except Exception as exc:
        return 'historical', [f'当前项目不可核验：{exc}'], None
    if view.state is None or view.project_id != binding.get('project_id'):
        return 'historical', ['快照属于其他项目（切项目后不冒用）'], None
    if ctx.get('project_id') and ctx['project_id'] != view.project_id:
        return 'historical', ['项目身份变化，请明确重新打开'], None
    from workspace_runtime import selected_cbe
    selected = selected_cbe(view, ctx['batch_id'])
    if selected is None:
        return 'historical', ['当前批次无有效CBE结果（输入已更正/撤销或尚未重算）'], None
    if selected['object_id'] != binding.get('cbe_object_id'):
        return 'historical', ['CBE结果对象已变化（已重新计算）'], None
    if profiles_digest(profiles) != binding.get('profiles_digest'):
        return 'historical', ['快照数值摘要与绑定不一致'], None
    region = (ctx.get('region') or '').strip()
    if region != (binding.get('region') or ''):
        return 'historical', ['采样地区已修改'], None
    # 分组按当前规则/覆盖重算，与快照绑定比对。
    try:
        from water_rules import (WATER_BODY_TYPES, normalize_rules,
                                 resolve_water_bodies)
        sample_ids = [str(p.get('sample_id')) for p in profiles]
        default_wb = ctx.get('water_body') if ctx.get('water_body') in WATER_BODY_TYPES else '地下水'
        resolved = resolve_water_bodies(
            sample_ids, normalize_rules(ctx.get('water_body_rules')),
            ctx.get('water_body_overrides'), default=default_wb,
            batch_id=ctx['batch_id'])
        if binding.get('grouping_digest') is not None \
                and grouping_digest(resolved) != binding['grouping_digest']:
            return 'historical', ['水体分组已修改'], None
    except Exception:
        pass
    current = dict(binding)
    current['qc_identity'] = qc_identity(view.state, ctx['batch_id'])
    return 'current', [], current


# ------------------------------------------------------------ 幂等命令
def pending_command(session, slot, payload_digest):
    """同一待提交动作在失败重试时复用原 command_id；载荷变化才换新。

    返回 command_id；提交成功后调用 clear_pending_command 清除，
    下一次同载荷提交是新命令（后端按载荷指纹复用判定仍兜底）。
    """
    store = session.setdefault('pending_commands', {})
    entry = store.get(slot)
    if entry and entry.get('payload_digest') == payload_digest:
        return entry['command_id']
    command_id = str(uuid4())
    store[slot] = {'command_id': command_id, 'payload_digest': payload_digest}
    return command_id


def clear_pending_command(session, slot):
    (session.get('pending_commands') or {}).pop(slot, None)
