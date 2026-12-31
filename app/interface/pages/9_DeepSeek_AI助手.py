"""DeepSeek 辅助分析页面（可选组件）。

本页面只与 deepseek_service 交互；不调用计算核心、不写项目状态。
"""
from __future__ import annotations

import sys
from uuid import uuid4
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / 'hydrochem_datalab'))

import deepseek_service as ds  # noqa: E402

st.set_page_config(page_title='HydroChem · AI 辅助分析', page_icon='🤖', layout='wide')

try:
    from workspace_theme import CSS as _WORKSPACE_CSS
    st.markdown(_WORKSPACE_CSS, unsafe_allow_html=True)
except Exception:
    pass


def get_secrets():
    """配置来源视图：Streamlit secrets 打底，本机配置文件覆盖 DeepSeek 条目。

    本机配置自最终版起存放在数据主目录（deepseek_service.save_local_config），
    覆盖更新程序目录不会再冲掉它；旧位置（程序目录 .streamlit/secrets.toml）
    仍可读回退，用户已保存的 Key 升级后继续生效。
    """
    try:
        raw = st.secrets
    except Exception:
        raw = None
    return ds.effective_secrets(raw)


def save_local_secrets(api_key: str, base_url: str, model: str, runs=None) -> Path:
    """显式保存到本机配置文件（数据主目录，见 deepseek_service）。

    只有用户点击「保存到本机配置文件」才会走到这里——不点保存，
    界面填写仅在当前会话内有效（存不存由用户说了算）。
    """
    return ds.save_local_config(api_key, base_url, model, runs)


def delete_local_secrets() -> dict:
    """删除已保存的 DeepSeek 配置：新位置（数据主目录）与旧位置
    （程序目录 .streamlit/secrets.toml）一并清除 DeepSeek 条目，
    其他服务的密钥保留。返回逐位置真实状态（批 11），失败不假报。"""
    return ds.delete_local_config_detailed()


def extract_workspace_summary() -> tuple[bool, str, str | None]:
    # 批 08：摘要绑定项目/批次/CBE对象/QC/地区/分组；输入变化后旧
    # 摘要标历史，发送前复核，不把旧结论冒充当前数据发给 AI。
    ctx = st.session_state.get('hydro_guided_context') or {}
    project_path = ctx.get('project_path')
    actor = ctx.get('actor')
    batch_id = ctx.get('batch_id')
    if not project_path or not actor or not batch_id:
        return False, '请先在「水样分析工作台」打开项目并选择数据批次。', None

    try:
        from quality_codecs import load_quality
        from quality_dependencies import artifact_current as quality_current
        from quality_service import QualityService
        from workspace_runtime import batch_label, selected_cbe

        svc = QualityService(project_path, actor=actor)
        view = svc.get_project_view()
        if view.state is None or batch_id not in view.state.get('batches', {}):
            return False, '当前项目或批次不可读取，请先返回工作台核验。', None

        batch = view.state['batches'][batch_id]
        project_name = ctx.get('workspace_title') or Path(project_path).name
        batch_name = batch_label(batch_id, batch)

        cbe_rows = []
        sel = selected_cbe(view, batch_id)
        if sel is not None:
            frame = sel['result'].cbe
            for sid, row in frame.iterrows():
                cbe_rows.append({
                    'sample_id': sid,
                    'cbe_pct': row.get('cbe_pct'),
                    'sum_cation': row.get('sum_cation'),
                    'sum_anion': row.get('sum_anion'),
                    'status': row.get('status'),
                })

        qc_findings = []
        q = batch.get('quality', {})
        qid = q.get('current', {}).get('quality')
        qa = q.get('artifacts', {}).get(qid)
        if qa and quality_current(view.state, batch_id, qa):
            report = load_quality(qa['value'])
            qc_findings = [
                {'rule_id': f.rule_id, 'sample_id': f.sample_id, 'status': f.status, 'message': f.message}
                for f in report.findings
            ]

        if not cbe_rows and not qc_findings:
            return False, '当前批次尚未生成有效的 CBE 或 QC 结果，请先在工作台完成计算。', None

        region = ctx.get('region') or ''
        prefix_lines = []
        if region:
            prefix_lines.append(f'采样地区/流域：{region}')
        # 水体类型按样品区分：用工作台同一套规则解析（默认类型 + 批量规则 + 手动覆盖）
        if cbe_rows:
            try:
                from water_rules import (normalize_overrides, normalize_rules,
                                         resolve_water_bodies, summarize_water_bodies)
                _default_wb = ctx.get('water_body') or '地下水'
                _resolved = resolve_water_bodies(
                    [str(r['sample_id']) for r in cbe_rows],
                    normalize_rules(ctx.get('water_body_rules')),
                    normalize_overrides(ctx.get('water_body_overrides')),
                    default=_default_wb if _default_wb in ('地下水', '地表水', '饮用水') else '地下水',
                    batch_id=batch_id)
                for r in cbe_rows:
                    _wb = _resolved.get(str(r['sample_id']), {}).get('water_body')
                    if _wb:
                        r['status'] = f"{r.get('status')}（水体：{_wb}）"
                prefix_lines.append('水体类型构成（按样品）：' + summarize_water_bodies(_resolved))
            except Exception:
                if ctx.get('water_body'):
                    prefix_lines.append(f'水体类型：{ctx["water_body"]}')
        summary = ds.format_analysis_summary(project_name, batch_name, cbe_rows=cbe_rows, qc_findings=qc_findings)
        if prefix_lines:
            summary = '\n'.join(prefix_lines) + '\n' + summary
        from derived_binding import digest as _digest, qc_identity as _qc_id
        binding = _digest({'project_id': view.project_id, 'batch_id': batch_id,
                           'cbe_object_id': sel['object_id'] if sel else None,
                           'qc_identity': _qc_id(view.state, batch_id),
                           'region': region, 'summary': summary})
        return True, summary, binding
    except Exception as exc:
        return False, f'读取当前项目摘要失败：{exc}', None


st.title('🤖 DeepSeek 辅助分析')
st.caption('可选组件。回答属于辅助意见，**不是**正式计算结果，不能替代 CBE / QC / 诊断 / 审计结论。')

with st.expander('⚠️ 使用边界（请先读）', expanded=False):
    st.markdown("""
- AI 回答**不构成**计算结果、验证证据或验收结论。
- AI **不会**修改数值、单位、确认状态或审计记录；所有修改必须在软件内由你操作并留痕。
- 只有你主动点击「导入当前项目摘要」或手动粘贴并发送的内容才会被发送。系统**不会**自动上传原始 Excel 或项目数据库。
- 发送前请自行确认摘要不含敏感信息；系统不做自动脱敏。
- 涉及标准限值或达标判定时，AI 可能出错，请以正式标准文本为准。
""")

# ---------- 配置 ----------
st.session_state.setdefault('ds_overrides', {})
cfg = ds.resolve_config(get_secrets(), overrides=st.session_state.get('ds_overrides'))

with st.sidebar:
    st.subheader('DeepSeek 配置')
    _ds_notice = st.session_state.pop('ds_notice', None)
    if _ds_notice:
        if '未完全删除' in _ds_notice or '失败' in _ds_notice:
            st.error(_ds_notice)
        else:
            st.success(_ds_notice)
    verified_ok = cfg['configured'] and st.session_state.get('ds_verified_key') == cfg['api_key'] \
        and st.session_state.get('ds_verified_endpoint') == cfg['base_url']
    if cfg.get('config_error'):
        st.error('本机 DeepSeek 配置文件已损坏，未静默回退旧配置：' + cfg['config_error']
                 + '。修复或删除坏文件后重新配置；环境变量/会话内填写不受影响。')
    if cfg.get('endpoint_confirmation_required'):
        st.warning(f"接口地址 {cfg['base_url']} 尚未与当前 API Key 同批确认，"
                   '发送已被阻止。请在下方核对该地址并勾选确认后应用/保存。')
    if verified_ok:
        st.success('✅ 已连通（来源：%s，Key：%s）' % (cfg['key_source'], cfg['key_hint']))
    elif cfg['configured']:
        st.warning('⏳ 待验证（来源：%s，Key：%s）— 请点击下方连接测试' % (cfg['key_source'], cfg['key_hint']))
    else:
        st.info('未配置 API Key')
    st.caption('模型：' + cfg['model'])
    st.caption('接口：' + cfg['base_url'])

    st.caption(f"连接测试将向 {cfg['base_url']} 发送固定文本「请只回复两个字：正常」，"
               '不发送任何项目数据。')
    if st.button('🔌 连接测试', width='stretch',
                 disabled=not cfg['configured'] or cfg.get('endpoint_confirmation_required'),
                 help='用极短请求验证 Key 与网络是否可用'):
        with st.spinner('正在测试…'):
            r = ds.test_connection(config=cfg)
        if r.ok:
            st.session_state['ds_verified_key'] = cfg['api_key']
            st.session_state['ds_verified_endpoint'] = cfg['base_url']
            st.success('连接正常（%d ms）· 模型 %s' % (r.elapsed_ms, r.model))
        else:
            st.session_state.pop('ds_verified_key', None)
            st.session_state.pop('ds_verified_endpoint', None)
            st.error(r.error)
            st.caption('若提示超时/连接失败，请检查本机网络或代理；若提示 401/403，请核对 Key 是否正确或账户余额。')

    with st.expander('🔑 在界面配置 API Key', expanded=not cfg['configured']):
        ov = st.session_state.get('ds_overrides') or {}
        input_key = st.text_input(
            'DeepSeek API Key',
            value=ov.get('api_key', ''),
            type='password',
            placeholder='sk-...',
            help='仅保存在当前会话中；如需长期记住可点击下方保存按钮。',
        )
        model_options = ['deepseek-chat', 'deepseek-reasoner', 'deepseek-flash', 'deepseek-v4-pro']
        cur_model = ov.get('model') or cfg['model']
        if cur_model not in model_options:
            model_options.append(cur_model)
        input_model = st.selectbox('模型', model_options, index=model_options.index(cur_model))
        input_base = st.text_input('接口地址 (Base URL)', value=ov.get('base_url') or cfg['base_url'])
        runs_options = list(ds.DUAL_VERIFY_RUNS_OPTIONS)
        cur_runs = ds.normalize_dual_verify_runs(ov.get('dual_verify_runs', cfg.get('dual_verify_runs')))
        input_runs = st.selectbox('双重验证每样品次数', runs_options,
                                  index=runs_options.index(cur_runs),
                                  help='双重验证时每个样品由 AI 独立演算的次数，只提供 1/2/3 三档（默认 3），成本上限 = 样品数 × 次数。思考模型单次 token 消耗更大，可按预算调低。')

        _input_base = input_base.strip() or ds.DEFAULT_BASE
        def _draft():
            return ds.resolve_config(get_secrets(), overrides={
                'api_key': input_key.strip(), 'base_url': _input_base})

        def _binding(config):
            return (config['base_url'], config['key_source'], config['credential_version'])

        _target = _draft()
        _bound = _binding(_target)
        if st.session_state.get('ds_confirmation_target') != _bound:
            st.session_state['ds_confirmation_target'] = _bound
            # Never put the key or its fingerprint into a widget name.
            st.session_state['ds_confirmation_widget'] = uuid4().hex
        _endpoint_already_confirmed = (
            _input_base == ds.DEFAULT_BASE or
            (cfg.get('endpoint_confirmed') and _binding(cfg) == _bound))
        _endpoint_confirmed_now = _endpoint_already_confirmed
        if not _endpoint_already_confirmed:
            _endpoint_confirmed_now = st.checkbox(
                f'我确认将 API Key 发送到接口地址 {_input_base}（端点变更须重新确认）',
                key='ds_endpoint_confirm:' + st.session_state['ds_confirmation_widget'])
            st.caption('未勾选确认时可以应用配置，但所有发送都会被阻止，请求数为零。')
        c1, c2 = st.columns(2)
        if c1.button('应用配置', width='stretch', type='primary'):
            _current = _draft()
            _apply_key, _apply_source = _current['api_key'], _current['key_source']
            _endpoint_confirmed_now = bool(_endpoint_confirmed_now and _bound == _binding(_current)
                                           and _apply_key)
            st.session_state['ds_overrides'] = {
                'api_key': input_key.strip(),
                'model': input_model.strip(),
                'base_url': _input_base,
                'dual_verify_runs': input_runs,
                'endpoint_confirmation_id': uuid4().hex if _endpoint_confirmed_now else '',
                'endpoint_confirmed_for': _input_base if _endpoint_confirmed_now else '',
                'endpoint_confirmed_source': _apply_source if _endpoint_confirmed_now else '',
                'endpoint_confirmed_version': (
                    ds.credential_version(_apply_key, _apply_source)
                    if _endpoint_confirmed_now and _apply_key else ''),
            }
            st.session_state.pop('ds_verified_key', None)
            st.session_state.pop('ds_verified_endpoint', None)
            st.rerun()
        if c2.button('清除覆盖', width='stretch'):
            st.session_state['ds_overrides'] = {}
            st.rerun()

        if st.button('💾 保存到本机配置文件', width='stretch',
                     disabled=not _target['api_key'] or not _endpoint_confirmed_now):
            _current = _draft()
            if not _endpoint_confirmed_now or _binding(_current) != _bound or not _current['api_key']:
                st.error('配置已改变，请重新确认后保存。')
                st.stop()
            key_to_save = _current['api_key']
            try:
                saved_path = save_local_secrets(key_to_save, _input_base, input_model.strip(), input_runs)
                st.session_state['ds_overrides'] = {
                    'api_key': key_to_save,
                    'model': input_model.strip(),
                    'base_url': _input_base,
                    'dual_verify_runs': input_runs,
                    'endpoint_confirmation_id': uuid4().hex,
                    'endpoint_confirmed_for': _input_base,
                    'endpoint_confirmed_source': 'session',
                    'endpoint_confirmed_version': ds.credential_version(key_to_save, 'session'),
                }
                st.success('已保存到：' + str(saved_path)
                           + '（端点与密钥已同批绑定；文件中其他服务的配置保留）')
            except Exception as exc:
                st.error('保存失败（原文件未改动）：' + str(exc))

        st.divider()
        if st.button('🗑️ 删除已保存的 API Key', width='stretch',
                     help='清除本机配置文件（数据主目录，以及旧位置程序目录 .streamlit/secrets.toml）中的 DeepSeek 条目、本会话覆盖与已验证状态；文件中其他服务的密钥会保留。'):
            st.session_state['ds_overrides'] = {}
            st.session_state.pop('ds_verified_key', None)
            st.session_state.pop('ds_verified_endpoint', None)
            _delete_result = delete_local_secrets()
            if _delete_result['ok']:
                st.session_state['ds_notice'] = (
                    '已删除已保存的 DeepSeek API Key，会话覆盖与连通验证状态已重置。'
                    + _delete_result['message'])
            else:
                st.session_state['ds_notice'] = (
                    '会话覆盖已清除，但本机密钥未完全删除（不假报成功）：'
                    + _delete_result['message'])
            st.rerun()

# ---------- 会话状态 ----------
st.session_state.setdefault('ds_messages', [])
st.session_state.setdefault('ds_summary', '')
# 批 11 项目隔离：对话历史与导入摘要绑定打开时的项目/批次；切换
# 项目（或关闭项目）后旧上下文一律清空，不串入新项目发送。
_ctx_now = st.session_state.get('hydro_guided_context') or {}
_ctx_key_now = ((_ctx_now.get('project_path'), _ctx_now.get('batch_id'))
                if _ctx_now.get('project_path') and _ctx_now.get('batch_id') else None)
_ctx_key_stored = st.session_state.get('ds_context_key')
if _ctx_key_stored is not None and _ctx_key_stored != _ctx_key_now:
    st.session_state['ds_messages'] = []
    st.session_state['ds_summary'] = ''
    st.session_state['ds_summary_binding'] = None
    st.session_state['ds_summary_imported_text'] = ''
    st.info('已切换项目/批次：上一项目的对话历史与导入摘要已清空，不会串入当前项目发送。')
st.session_state['ds_context_key'] = _ctx_key_now

col1, col2 = st.columns([3, 1])
with col2:
    if st.button('🗑 清空对话', width='stretch'):
        st.session_state['ds_messages'] = []
        st.rerun()

if not cfg['configured']:
    st.info('**当前未配置 API Key，请在左侧「🔑 在界面配置 API Key」输入你的密钥并点击「应用配置」。** 软件其余功能不受影响，可正常使用。')

# ---------- 摘要 ----------
with st.expander('📋 可选：粘贴或导入你要 AI 分析的数据摘要', expanded=True):
    s_col1, s_col2 = st.columns([2, 1])
    s_col1.caption('例如 CBE 结果行、离子浓度摘要、QC 结论。只发送下方文本框中的内容。')
    if s_col2.button('📥 从当前项目导入 CBE / QC 摘要', width='stretch'):
        ok, payload, _binding = extract_workspace_summary()
        if ok:
            st.session_state['ds_summary'] = payload
            st.session_state['ds_summary_binding'] = _binding
            st.session_state['ds_summary_imported_text'] = payload
            _ctx_imp = st.session_state.get('hydro_guided_context') or {}
            st.session_state['ds_context_key'] = (
                (_ctx_imp.get('project_path'), _ctx_imp.get('batch_id'))
                if _ctx_imp.get('project_path') and _ctx_imp.get('batch_id') else None)
            st.success('已导入当前批次的 CBE / QC 摘要，可在下方查看或编辑后提问。')
        else:
            st.info(payload)

    if st.session_state.get('ds_summary_binding') and \
            st.session_state.get('ds_summary') != st.session_state.get('ds_summary_imported_text'):
        # 用户已手动改动导入摘要：按自备文本处理，解除项目绑定。
        st.session_state['ds_summary_binding'] = None
    st.session_state['ds_summary'] = st.text_area(
        '摘要（留空表示不发送任何数据）', value=st.session_state['ds_summary'], height=160,
        placeholder='样品 D1: CBE=-1.42%, 阳离子 21.60 meq/L, 阴离子 22.23 meq/L, 判定 合格\nQC: 79 项 finding，其中 warning 3 项…')

# ---------- 历史 ----------
for msg in st.session_state['ds_messages']:
    with st.chat_message(msg['role']):
        st.markdown(msg['content'])

# ---------- 外发预览与授权（批 11） ----------
_history_now = st.session_state.get('ds_messages', [])
_summary_now = ds.redact_summary(st.session_state.get('ds_summary', ''))
_chat_preview = ds.context_preview(
    'assistant_chat', config=cfg, history=_history_now, summary=_summary_now,
    fields=[{'history_turns': len(_history_now),
             'summary_chars': len(_summary_now),
             'summary_included': bool(_summary_now),
             'question': '你在下方输入框填写的原文'}])
with st.expander('📤 外发预览（实际发送字段）', expanded=False):
    st.caption(f"将发送到 {cfg['base_url']} · 模型 {cfg['model']}。"
               '系统提示、对话历史与摘要如下；你的问题为输入框原文。'
               '勾选确认后才能发送，内容变化须重新确认。')
    st.json(_chat_preview['fields'], expanded=False)
    for _msg in _chat_preview['context_messages']:
        st.caption('角色：' + str(_msg.get('role')))
        st.code(str(_msg.get('content', '')), language=None)
_chat_authorized = st.checkbox(
    '我已核对以上实际发送字段，确认发送到该接口地址',
    key='ds_chat_send_confirm:' + _chat_preview['digest'][:16])

# ---------- 输入 ----------
prompt = st.chat_input(
    '输入你的水化学问题…',
    disabled=not cfg['configured'] or not _chat_authorized
    or bool(cfg.get('endpoint_confirmation_required')))
if prompt and st.session_state.get('ds_summary_binding'):
    _ok, _payload, _current_binding = extract_workspace_summary()
    if not _ok or _current_binding != st.session_state['ds_summary_binding']:
        st.warning('导入的项目摘要已成为历史（项目/批次/CBE/QC/地区/分组已变化），'
                   '已阻止按旧摘要发送；请重新导入当前摘要后再提问。')
        prompt = None
if prompt:
    st.session_state['ds_messages'].append({'role': 'user', 'content': prompt})
    with st.chat_message('user'):
        st.markdown(prompt)
    history = st.session_state['ds_messages'][:-1]
    summary = ds.redact_summary(st.session_state.get('ds_summary', ''))
    with st.chat_message('assistant'):
        with st.spinner('DeepSeek 正在思考…'):
            result = ds.chat(prompt, config=cfg, history=history, summary=summary,
                             preview=_chat_preview,
                             authorization=_chat_preview['digest'],
                             require_authorization=True)
        if result.ok:
            st.markdown(result.text)
            st.caption('模型 %s · %d ms · 辅助意见，非正式结论' % (result.model, result.elapsed_ms))
            st.session_state['ds_messages'].append({'role': 'assistant', 'content': result.text})
        else:
            st.error(result.error)
            st.caption('错误类型：%s。软件其余功能不受影响。' % (result.error_kind or 'unknown'))

st.divider()
st.caption('本页面不读取项目文件、不写入项目状态、不参与正式计算。')
