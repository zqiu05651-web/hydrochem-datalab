"""扩展功能 ③ 论文初稿（写作扩展）。

按地下水化学写作规矩（writing_rules 提示包，蒸馏自配套写作技能），
让 DeepSeek 思考模型基于当前批次**已核验**结果起草论文「方法 /
结果」初稿；同时由程序从同一批结果直接算出一份数字清单（每项带
来源），供逐项对账——清单不从模型文本里摘。

边界（与 AI 助手页一致）：初稿是辅助文稿，不是计算结果或验收结论；
主张—证据对照与逐句数字溯源的深度审计仍在软件外完成。未配置
API Key 时生成按钮禁用（与 AI 页无 Key 时的禁用口径一致）；尚无
已核验批次结果时只给指引，不给假按钮。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / 'hydrochem_datalab'))

import deepseek_service as ds  # noqa: E402
import writing_rules as wr  # noqa: E402
from derived_binding import (classify as derived_classify, derived_key,
                             si_identity, verify_snapshot, wrap_record)  # noqa: E402
from phreeqc_si_ext import si_current_options  # noqa: E402

#: 程序根目录（src/）：扩展身份现算须相对程序根定位扩展包。
PROGRAM_HOME = Path(__file__).resolve().parents[3]

st.set_page_config(page_title='HydroChem · 论文初稿（扩展）', page_icon='📝', layout='wide')

try:
    from workspace_theme import CSS as _WORKSPACE_CSS
    st.markdown(_WORKSPACE_CSS, unsafe_allow_html=True)
except Exception:
    pass


def get_secrets():
    try:
        raw = st.secrets
    except Exception:
        raw = None
    return ds.effective_secrets(raw)


st.title('📝 论文初稿')
st.caption('扩展功能 · 按地下水化学写作规矩（只用给定数字、先 QA/QC 后解读、图件不单独作证据），'
           '由 DeepSeek 起草方法 / 结果初稿；数字清单由程序从已核验结果算出，供逐项对账。')

batch = st.session_state.get('workspace_current_batch') or {}
profiles = batch.get('profiles') or []
# 批 08：初稿绑定地区/分组/QC/SI/选项；快照先按当前项目真实状态核验，
# 更正/撤销/切批/改地区分组后旧快照与旧初稿标历史，停止输出。
_status, _reasons, _binding = verify_snapshot(
    batch, st.session_state.get('hydro_guided_context') or {})
if profiles and _status != 'current':
    st.warning('当前输入快照已成为历史：' + '；'.join(_reasons)
               + '。旧初稿原件保留，但不再作为当前文稿展示/下载；'
               '请回工作台完成重新计算并进入「4 结果与导出」后再来。')
    st.stop()
if not profiles:
    st.info('尚未有已核验的批次结果。请先在「水样分析工作台」打开项目、完成 CBE 计算并进入'
            '「4 结果与导出」，再回到本页生成论文初稿——没有已核验数据时不生成文稿。')
    st.stop()

state_key = batch.get('state_key', '')
st.caption(f"当前批次：{batch.get('project_name', '')} · {batch.get('batch_name', '')}"
           f"（{len(profiles)} 个样品，已核验结果）")

cfg = ds.resolve_config(get_secrets(), overrides=st.session_state.get('ds_overrides'))
if cfg['model'] in wr.THINKING_MODELS:
    st.caption(f"当前模型：{cfg['model']}（思考模式，适合写作初稿）。")
else:
    st.caption(f"当前模型：{cfg['model']}。💡 建议改用思考模式模型（deepseek-reasoner 或 "
               "deepseek-flash）在左侧「AI 辅助分析（可选）」页切换——写作初稿需要多步推理，"
               "非思考模式容易在数字引用与结构上出错。")

# ---------- SI 纳入选项 ----------
si_result = (st.session_state.get('phreeqc_si_runs', {}) or {}).get(state_key)
if si_result and not derived_classify(
        si_result.get('binding'), _binding, 'si',
        record_options=si_result.get('options'),
        # R04：当前选项现算扩展身份（桥接/引擎/数据库哈希），不得拿
        # 记录自身 options 自比——扩展变化后旧 SI 须标历史、不纳入。
        # 温度取记录所用温度（本页无温度选择，温度本身不构成变化）。
        current_options=si_current_options(
            PROGRAM_HOME,
            (si_result.get('options') or {}).get('temperature_c', 25.0)))[0]:
    st.warning('已有 SI 结果已成为历史（输入或 SI 扩展已变化），不纳入初稿；请重新计算 SI。')
    si_result = None
include_si = False
if si_result and si_result.get('rows'):
    include_si = st.checkbox(
        f"纳入本批饱和指数 SI 结果（已在「饱和指数 SI」页算出 {len(si_result['rows'])} 个样品）",
        value=True)
else:
    st.caption('本批尚无 SI 结果；如需在初稿中引用饱和指数，先到左侧「扩展功能 → 饱和指数 SI」页计算。')

# ---------- 数字清单（程序生成，先行展示） ----------
inventory = wr.build_number_inventory(profiles, si_result if include_si else None)
st.subheader('数字清单（程序生成）')
st.caption('以下数字全部由程序从已核验结果直接算出并标注来源，将原样附在发送给模型的提示中；'
           '初稿生成后请逐项对账——模型只能引用这些数字。')
st.dataframe(inventory, hide_index=True, width='stretch')

# ---------- 生成 ----------
if not cfg['configured']:
    st.info('**当前未配置 DeepSeek API Key**，无法生成初稿。请先到左侧「AI 辅助分析（可选）」页'
            '配置密钥（存不存到本机由你决定）。软件其余功能不受影响。')
    if cfg.get('config_error'):
        st.error('本机 DeepSeek 配置文件已损坏，未静默回退旧配置：' + cfg['config_error'])
if cfg.get('endpoint_confirmation_required'):
    st.warning(f"接口地址 {cfg['base_url']} 尚未与当前 API Key 同批确认，"
               '发送已被阻止。请在左侧「AI 辅助分析（可选）」页核对并勾选确认该地址。')
# 批 11 外发预览：实际提示（含摘要与数字清单）先展示并确认才发送。
cbe_rows = [{
    'sample_id': p.get('sample_id'),
    'cbe_pct': p.get('cbe_pct'),
    'sum_cation': p.get('sum_cation'),
    'sum_anion': p.get('sum_anion'),
    'status': p.get('status'),
} for p in profiles]
summary_txt = ds.format_analysis_summary(
    batch.get('project_name', ''), batch.get('batch_name', ''), cbe_rows=cbe_rows)
if batch.get('region'):
    summary_txt = f"采样地区/流域：{batch['region']}\n" + summary_txt
prompt = wr.build_writing_prompt(summary_txt, inventory)
_draft_preview = ds.chat_preview(
    'paper_draft', prompt, config=cfg,
    fields=[{'project': batch.get('project_name', ''),
             'batch': batch.get('batch_name', ''),
             'region': batch.get('region') or '',
             'sample_ids': [p.get('sample_id') for p in profiles],
             'include_si': include_si,
             'inventory_rows': len(inventory)}])
with st.expander('📤 外发预览（实际发送字段）', expanded=False):
    st.caption(f"将发送到 {cfg['base_url']} · 模型 {cfg['model']} · 调用 1 次。"
               '以下字段与完整提示即实际发送内容。')
    st.json(_draft_preview['fields'], expanded=False)
    for _msg in _draft_preview['messages']:
        st.caption('角色：' + str(_msg.get('role')))
        st.code(str(_msg.get('content', '')), language=None)
_draft_authorized = st.checkbox(
    '我已核对以上实际发送字段，确认发送到该接口地址',
    key='draft_send_confirm:' + _draft_preview['digest'][:16])
generate = st.button('✍️ 生成论文初稿（方法 / 结果）', type='primary',
                     disabled=not cfg['configured'] or not _draft_authorized
                     or bool(cfg.get('endpoint_confirmation_required')))
draft_store = st.session_state.setdefault('writing_drafts', {})
_draft_binding = {**_binding,
                  'si_identity': si_identity(si_result) if include_si else None}
_draft_options = {'include_si': include_si, 'model': cfg['model']}
_draft_key = derived_key(_draft_binding, 'draft', _draft_options)
if generate:
    with st.spinner('DeepSeek 正在按写作规矩起草（思考模型可能需要数十秒）…'):
        res = ds.chat(prompt, config=cfg, preview=_draft_preview,
                      authorization=_draft_preview['digest'],
                      require_authorization=True)
    if res.ok:
        draft_store[_draft_key] = wrap_record({
            'text': res.text,
            'inventory': inventory,
            'model': res.model,
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'include_si': include_si,
        }, _draft_binding, _draft_options)
    else:
        st.error(res.error)

draft = draft_store.get(_draft_key)
if draft and not derived_classify(
        draft.get('binding'), _draft_binding, 'draft',
        record_options=draft.get('options'),
        current_options=_draft_options)[0]:
    draft = None
if not draft and any(
        isinstance(d, dict) and (d.get('binding') or {}).get('batch_id') == _binding['batch_id']
        and (d.get('binding') or {}).get('project_id') == _binding['project_id']
        for d in draft_store.values()):
    st.info('已有初稿已因地区/分组/QC/SI/选项变化成为历史（原件保留），'
            '不再作为当前文稿展示或下载；请按当前设置重新生成。')
if draft:
    st.subheader('初稿（AI 生成，辅助文稿）')
    st.caption(f"模型 {draft.get('model', '')} · 生成于 {draft.get('generated_at', '')} · "
               "引用数字请逐项对照上方数字清单；深度审计（主张—证据对照）请在软件外完成。")
    st.markdown(draft['text'])
    combined = (
        draft['text']
        + '\n\n---\n\n## 数字清单（程序生成，非模型文本）\n\n'
        + wr.inventory_to_markdown(draft['inventory'])
        + '\n')
    st.download_button(
        '⬇️ 下载初稿 + 数字清单 (.md)',
        data=combined.encode('utf-8'),
        file_name='论文初稿_方法与结果.md',
        mime='text/markdown',
    )
