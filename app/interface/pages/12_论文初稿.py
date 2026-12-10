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
generate = st.button('✍️ 生成论文初稿（方法 / 结果）', type='primary',
                     disabled=not cfg['configured'])
draft_store = st.session_state.setdefault('writing_drafts', {})
if generate:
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
    with st.spinner('DeepSeek 正在按写作规矩起草（思考模型可能需要数十秒）…'):
        res = ds.chat(prompt, config=cfg)
    if res.ok:
        draft_store[state_key] = {
            'text': res.text,
            'inventory': inventory,
            'model': res.model,
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'include_si': include_si,
        }
    else:
        st.error(res.error)

draft = draft_store.get(state_key)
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
