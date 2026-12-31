"""人工修正与撤销（Batch6 / N06 已实现）。

本页提供三项真实功能，全部走后端审计命令、以新版本落盘：
- 人工数值更正（PreparationService.correct_value）：更正记录保留原值，
  原始导入与历史版本不改写；更正后清洗失效，须按更正值重新清洗，
  下游计算对象随依赖指纹一并失效，不会静默沿用旧结果。
- 撤销确认（revoke_confirmation）：撤销当前生效的结构确认、逐列
  指标/单位/来源性质确认与标记解释；确认记录保留在历史中，只移除其效力。
- 撤销重复来源确认（revoke_duplicate_resolution）：撤销后重复组恢复
  未确认阻断，直到重新确认。

如实声明：历史项目只读兼容的代码已完成，但真实项目验收未执行
（NOT RUN）。本页不宣称历史项目兼容已验收；
旧软件身份的项目在本版按既有保护机制只读打开，新功能适用于本版
新建项目。
"""
import streamlit as st

import sys as _sys
from pathlib import Path as _Path

_HERE = _Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parents[1] / 'hydrochem_datalab')):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from subpage_layout import page_banner, section_card, status_strip, subpage_css

subpage_css()

st.set_page_config(page_title='HydroChem · 人工修正与撤销', page_icon='✏️', layout='wide')

page_banner('水样分析工作台 · 详细工具 06', '人工修正与撤销',
            '对已追溯的单元格做有据更正，或撤销发错的确认；每一步都以新版本落盘并写入审计，原始记录不改写。')

ctx = st.session_state.get('hydro_guided_context', {})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在左侧新建或打开本版本项目。')
    st.stop()

from quality_service import QualityService as ReferenceCalculationService
from derived_binding import (clear_pending_command, digest as _digest,
                             impact_preview, pending_command)

service = ReferenceCalculationService.open_project(ctx['project_path'], actor=ctx['actor'])
view = service.get_project_view()
if view.state is None or view.project_id != ctx.get('project_id'):
    st.error('项目身份或证据不可核验；不能继续。')
    st.stop()
bid = ctx.get('batch_id')
if bid not in view.state['batches']:
    st.info('下一步：在左侧选择并采用工作批次。不会自动选用第一批数据。')
    st.stop()

status_strip([('项目', view.project_id[:8] + '…'), ('批次', bid[:8] + '…'),
              ('操作者', ctx['actor'])])
if not view.writes_allowed:
    st.error('项目当前只读，修正与撤销不可用：' + '；'.join(view.blockers))

data = service.get_preparation_view(bid)
prep = data['preparation']
writable = bool(view.writes_allowed)


def _impact():
    # 批 08：更正/撤销前预览影响——按真实依赖列出将失效并标历史的
    # CBE/QC/诊断/已发布包/图件/SI/初稿/AI 解读（原件与回执保留）。
    items = impact_preview(view.state, project_id=view.project_id,
                           batch_id=bid, session=st.session_state)
    if items:
        st.warning('提交后以下当前结果将失效并标为历史（原件、历史结果与'
                   '发布回执保留，须按新输入重新生成）：'
                   + '；'.join(f"{i['label']}"
                               + (f" {i['object_id'][:8]}" if i['object_id'] else '')
                               for i in items))
    else:
        st.caption('影响预览：当前没有依赖本批输入的有效派生结果会被失效。')
    return items


def _run(slot, payload, action, success_text):
    # 批 08 幂等：失败重试复用原 command_id 按原命令核对，不重复提交；
    # 载荷变化才生成新命令。成功后清除待提交记录。
    command_id = pending_command(st.session_state, slot, _digest(payload))
    try:
        result = action(command_id)
        clear_pending_command(st.session_state, slot)
        st.success(success_text + ('（原命令回执，未重复提交）'
                                   if getattr(result, 'reused', False) else ''))
        ctx['last_read_revision'] = result.revision_id
        # 扩展快照随更正/撤销失效：清除当前快照，派生原件保留标历史。
        st.session_state.pop('workspace_current_batch', None)
        st.rerun()
    except Exception as exc:
        st.error(f'未完成（重试将按原命令核对，不会重复提交）：{exc}')


# ---------------------------------------------------------------- 数值更正
with section_card('人工数值更正', '更正对象是已建立追溯的单元格；原值永久保留在更正记录与审计中。'):
    traces_ready = (prep.get('artifacts', {}).get('traces', {}).get('status') == 'completed')
    if not traces_ready:
        st.caption('当前批次尚未建立有效追溯，请先在「详细输入准备」完成结构确认并建立追溯，再回来更正。')
    else:
        records = data['trace_records']
        if not records:
            st.caption('追溯状态为已完成，但暂无可更正的单元格记录。')
        else:
            labels = {t['trace_id']: (f"{t['sample_id']} · {t['ion']} · {t['cell_address']}"
                                      f" · 原文 {t['raw_text']!r}") for t in records}
            trace_id = st.selectbox('目标单元格', [t['trace_id'] for t in records],
                                    format_func=lambda tid: labels[tid], key='b6_correct_trace')
            trace = next(t for t in records if t['trace_id'] == trace_id)
            st.write(f"原始文本：{trace['raw_text']!r}；原始解析值：{trace['parsed_value']}"
                     f"；单位以该列已确认单位为准。")
            new_value = st.number_input('更正后的数值（有限非负数）', min_value=0.0,
                                        value=float(trace['parsed_value'])
                                        if trace['parsed_value'] is not None else 0.0,
                                        format='%.6g', key='b6_correct_value')
            reason = st.text_input('更正理由（必填，至少 5 字）', key='b6_correct_reason',
                                   placeholder='例如：实验室复测报告第 2 页更正此值')
            _impact()
            ack = st.checkbox('我确认新数值与理由无误；提交后清洗结果将失效，须重新清洗',
                              key='b6_correct_ack')
            if st.button('提交数值更正', key='b6_correct_submit',
                         disabled=not writable or not ack):
                _payload = {'trace_id': trace_id, 'new_value': float(new_value),
                            'reason': reason}
                _run('correct:' + bid, _payload,
                     lambda cid: service.correct_value(
                         bid, _payload, command_id=cid,
                         expected_revision=view.revision_id),
                     '数值更正已保存为新版本；清洗结果已失效，请重新清洗。')
    corrections = prep.get('corrections', [])
    if corrections:
        st.markdown('**更正记录**')
        st.dataframe([{'样品': c['sample_id'], '指标': c['ion'], '单元格': c['cell_address'],
                       '原值': c['original_raw_text'], '更正值': c['corrected_value'],
                       '理由': c['reason'], '操作者': c['actor'],
                       '状态': '生效' if c.get('active') else '已被后续更正取代'}
                      for c in corrections], hide_index=True)

# ---------------------------------------------------------------- 撤销确认
_AXIS_LABEL = {'metric': '指标确认', 'unit': '单位确认', 'source_nature': '来源性质确认'}
with section_card('撤销确认', '只列出当前生效的正式确认；撤销后该确认的效力移除，记录本身保留在历史与审计中。'):
    reviews = {r['review_id']: r for r in prep.get('review_records', [])}
    revocable = []
    if prep.get('structure_review_id') in reviews:
        revocable.append(('结构确认（含冲突列选择与排除行）', prep['structure_review_id']))
    for declaration in prep.get('input_declarations', []):
        for axis, review_id in declaration.get('axis_reviews', {}).items():
            record = reviews.get(review_id)
            if record is not None:
                revocable.append((f"{_AXIS_LABEL.get(axis, axis)} · {declaration['column_letter']} 列"
                                  f"（{declaration['metric_selection']}）→ {record['decision']}",
                                  review_id))
    for trace_id, interpretation in prep.get('interpretations', {}).items():
        # review 记录缺失时不可撤销（下方 reviews[review_id] 会 KeyError），跳过（修复批 A）
        if interpretation.get('review_id') in reviews:
            revocable.append((f"标记解释 · {trace_id} → {interpretation['meaning']}",
                              interpretation['review_id']))
    if not revocable:
        st.caption('当前没有可撤销的生效确认。')
    for label, review_id in revocable:
        with st.expander(label):
            record = reviews[review_id]
            st.caption(f"确认人：{record['actor']}；时间：{record['recorded_at']}"
                       f"；当时理由：{record['reason']}")
            reason = st.text_input('撤销理由（必填，至少 5 字）',
                                   key=f'b6_revoke_reason_{review_id}')
            _impact()
            ack = st.checkbox('我确认撤销这条确认；依赖它的清洗/追溯结果将失效',
                              key=f'b6_revoke_ack_{review_id}')
            if st.button('撤销这条确认', key=f'b6_revoke_submit_{review_id}',
                         disabled=not writable or not ack):
                _payload = {'review_id': review_id, 'reason': reason}
                _run('revoke:' + bid, _payload,
                     lambda cid, pl=_payload: service.revoke_confirmation(
                         bid, pl, command_id=cid,
                         expected_revision=view.revision_id),
                     '确认已撤销；依赖结果已失效。')

# ---------------------------------------------------------- 撤销重复来源确认
with section_card('撤销重复来源确认', '撤销后该重复组恢复未确认阻断，须重新确认才能继续清洗/计算。'):
    decisions = prep.get('duplicate_decisions', [])
    if not decisions:
        st.caption('当前没有已确认的重复来源选择。')
    for decision in decisions:
        label = (f"{decision['sample_id']} · {decision['ion']} · 已选 "
                 f"{decision['selected_trace_id'] or '不采用任何来源'}")
        with st.expander(label):
            st.caption(f"确认人：{decision['confirmed_by']}；当时说明：{decision['note']}")
            reason = st.text_input('撤销理由（必填，至少 5 字）',
                                   key=f"b6_duprevoke_reason_{decision['event_id']}")
            _impact()
            ack = st.checkbox('我确认撤销这条重复来源选择',
                              key=f"b6_duprevoke_ack_{decision['event_id']}")
            if st.button('撤销这条重复确认', key=f"b6_duprevoke_submit_{decision['event_id']}",
                         disabled=not writable or not ack):
                _payload = {'event_id': decision['event_id'], 'reason': reason}
                _run('duprevoke:' + bid, _payload,
                     lambda cid, pl=_payload: service.revoke_duplicate_resolution(
                         bid, pl, command_id=cid,
                         expected_revision=view.revision_id),
                     '重复来源确认已撤销；该重复组恢复未确认阻断。')

# ---------------------------------------------------------------- 状态说明
with section_card('状态与说明'):
    st.markdown("""
- **人工数值更正、撤销确认、撤销重复来源确认均已实现**（Batch6 / N06），
  每次操作都生成新版本并写入审计；原始导入、历史版本与既有确认记录不被改写。
- 更正或撤销后，受影响的清洗结果立即失效；已生成的计算（CBE）对象随依赖
  指纹变化不再被视为当前结果，须重新清洗/计算，不会静默沿用旧结果。
- **历史项目只读兼容：代码已完成，真实项目验收未执行（NOT RUN）。**
  本版不宣称历史项目兼容已验收。旧软件身份的
  项目在本版按既有保护机制只读打开，本页功能适用于本版新建项目。
- 清洗政策内的 ND 限值确认、配对与来源确认（计算层）不在本页撤销范围内；
  前者随清洗命令整体重跑处理，后者仍在其各自页面处理。
""")
    revocations = prep.get('revocations', [])
    if revocations:
        st.markdown('**撤销记录**')
        st.dataframe([{'类型': r['kind'], '目标': str(r.get('target') or
                       {'sample_id': r.get('sample_id'), 'ion': r.get('ion')}),
                       '理由': r['reason'], '操作者': r['actor'], '时间': r['recorded_at']}
                      for r in revocations], hide_index=True)
