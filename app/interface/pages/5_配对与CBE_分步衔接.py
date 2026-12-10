"""Dedicated calculation handoff; preparation writes are absent on this page."""
from uuid import uuid4

import streamlit as st

from quality_service import QualityService as ReferenceCalculationService
from application.errors import StaleRevisionError

import sys as _sys
from pathlib import Path as _Path

_HERE = _Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parents[1] / 'hydrochem_datalab')):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from subpage_layout import page_banner, section_card, status_strip, subpage_css

subpage_css()


def command():
    return str(uuid4())


def clear_issue_confirmation():
    st.session_state[prefix + 'explicit'] = False


def perform(call):
    try:
        if service.get_project_view().revision_id != view.revision_id:
            raise StaleRevisionError('此页面版本已过期，拒绝覆盖新版本；请重新读取后核对。')
        result = call()
        ctx['last_read_revision'] = result.revision_id
        ctx['drafts'].clear()
        ctx['notice'] = ('warning', '计算已阻断，未生成成功结果；请查看原因。') if result.outcome == 'blocked' else (
            'success', '已复用已保存结果，审计未重复。' if result.reused else '当前操作已保存；其他步骤仍按各自门禁核对。')
        st.rerun()
    except Exception as exc:
        st.error(f'操作未完成：{type(exc).__name__}：{exc}；未显示为保存成功。')


page_banner('水样分析工作台 · 详细工具 02', '配对与CBE',
            '读取已保存输入，完成配对与精确问题确认后执行正式 CBE 并查看样品解释；准备操作请返回输入准备页。')
ctx = st.session_state.get('hydro_guided_context', {})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在左侧新建或打开本版本项目。')
    st.stop()
service = ReferenceCalculationService.open_project(ctx['project_path'], actor=ctx['actor'])
view = service.get_project_view()
if view.state is None or view.project_id != ctx.get('project_id'):
    st.error('项目身份或证据不可核验，不能继续计算。')
    st.stop()
if ctx.get('_page') != 'calculate':
    for draft in ctx.get('drafts', {}).values():
        draft['checks'] = {}
        draft['ack_epoch'] = draft.get('ack_epoch', 0) + 1
    ctx['_page'] = 'calculate'
if ctx.get('notice'):
    level, notice = ctx.pop('notice')
    if level == 'warning':
        st.warning(notice)
    else:
        st.success(notice)
if not view.writes_allowed:
    st.error('项目锁写：' + '；'.join(view.blockers))
bid = ctx.get('batch_id')
if bid not in view.state['batches']:
    st.info('请先在左侧明确选择并采用工作批次。')
    st.stop()
prefix = 'gc:' + view.project_id + ':' + bid + ':' + view.revision_id + ':'
prep_view = service.get_preparation_view(bid)
analysis_view = service.get_analysis_view(bid)
if {prep_view['revision_id'], analysis_view['revision_id']} != {view.revision_id}:
    st.error('读取期间版本变化；请重新读取。')
    st.stop()
prep = prep_view['preparation']
analysis = analysis_view['analysis']
with section_card('本页任务与已保存状态', key='p5-status-card'):
    st.info('当前任务：读取已保存输入 → 配对/精确问题确认（如需） → 正式CBE → 解释。准备操作请返回输入准备页。')
    st.write('当前已保存准备状态', prep['steps'])
    st.caption('完成条件：正式输入预检可用，且正式执行完成。临时草稿和独立测试项目不能授权用户项目计算。QC与诊断已在独立页面接入；绘图尚未接入。')
    st.page_link('pages/6_R3_输入准备.py', label='返回输入准备：修改字段、单位、来源或清洗策略')
status_strip([('项目', view.project_id), ('批次', bid), ('项目版本', view.revision_id[:8])])
if any(a['status'] == 'invalidated' for a in analysis['artifacts'].values()):
    st.warning('上游输入或确认已变化，本批相关结果已失效；请明确重新执行，不沿用旧结果。')

with section_card('非离子参考指标（原值与单位/来源，只读）', key='p5-references-card'):
    references = service.get_non_ion_reference_view(bid, expected_revision=view.revision_id)
    st.caption(references['notice'])
    st.caption('TDS/pH/EC/TEMP不进入离子当量或CBE。TEMP确认仅用于来源/单位登记，不代表温度合理性检查。修改请返回准备页。')
    records = sorted(references['records'], key=lambda r: (r['sample_id'] or '', r['metric'], r['excel_row']))
    if records:
        st.dataframe([{k: r[k] for k in ('reference_id', 'sample_id', 'metric', 'cell', 'raw_text',
            'unit_selection', 'effective_unit', 'metric_review_state', 'unit_review_state', 'source_nature_review_state', 'row_included')}
                      for r in records], hide_index=True)
        by_id = {r['reference_id']: r for r in records}
        rid = st.selectbox('非离子原格详情（排序后仍按物理标识定位）', list(by_id), index=None,
            format_func=lambda r: by_id[r]['cell'] + ' · ' + by_id[r]['metric'] + ' · ' + (by_id[r]['sample_id'] or '无样品编号'), key=prefix + 'reference')
        if rid:
            st.json(service.get_non_ion_reference_details(bid, rid, expected_revision=view.revision_id))
    else:
        st.info('尚无已映射非离子记录；未映射指标请先返回准备页指定，不自动赋予单位。')

task = st.radio('本页任务', ['计算与解释', '公式与配对'], horizontal=True, key='guided_calculation_task')
if task == '公式与配对':
    peers = st.multiselect('同一原件的其他工作表批次', [b for b in view.state['batches'] if b != bid], key=prefix + 'peers')
    tolerance = st.number_input('配对比例容差', min_value=0.0, value=.01, key=prefix + 'tolerance')
    if st.button('执行配对兼容核对', type='primary', key=prefix + 'pair', disabled=not view.writes_allowed):
        perform(lambda: service.run_pairing(bid, {'peer_batch_ids': peers, 'tolerance': tolerance}, command_id=command(), expected_revision=view.revision_id))
    st.caption('配对问题与来源汇总分别确认；单个配对确认不会解除整列来源问题。原始分支不强制配对。')
    pair_id = analysis['current'].get('pairing')
    targets = []
    if pair_id:
        pair = analysis['artifacts'][pair_id]
        st.write('配对状态：' + pair['status'])
        if pair['status'] != 'invalidated':
            resolved = {c['issue_id'] for c in pair['value']['payload'].get('confirmations', [])}
            for link in pair['links']:
                if link['issue_id'] not in resolved:
                    targets.append(('pair', link['event_id'], link['issue_id']))
        st.json(pair['links'])
    else:
        st.info('尚无配对对象；原始分支不需要伪造配对成功。')
    for issue in analysis_view['source_issues']:
        if not issue['resolved']:
            st.warning(issue['error_type'] + '：' + issue['message'])
            if issue['error_type'] in ('FORMULA_SOURCE_PENDING', 'FORMULA_DERIVED'):
                targets.append(('source', issue['event_id'], issue['message']))
    if targets:
        target = st.selectbox('只确认一个具体问题', targets, index=None, format_func=lambda x: x[2], key=prefix + 'issue', on_change=clear_issue_confirmation)
        proof_target = ({'kind':'pairing','generation_id':pair['link_context']['generation_id'],'event_id':target[1]} if target and target[0]=='pair' else {'kind':'formula','event_id':target[1]} if target else None)
        projection = service.get_evidence_reference_view(bid,purpose='correction_proof',target=proof_target,expected_revision=view.revision_id) if proof_target else {'eligible_refs':[],'pending_candidates':[],'excluded_records':[]}
        ordinary = projection['pending_candidates'] + projection['eligible_refs']
        st.write([{k:r[k] for k in ('owner_batch_id','evidence_id','label','reason')} for r in ordinary + projection['excluded_records']])
        choices = st.multiselect('实际核对过的普通依据（跨表分别选择）',ordinary,format_func=lambda r:r['owner_batch_id'][:8]+' · '+r['evidence_id'],key=prefix+'verify_choices')
        verification_reason=st.text_input('原件及修正关系核实内容（至少5字）',key=prefix+'verify_reason')
        verification_ack=st.checkbox('明确记录本目标正式核实，非仅采用依据',key=prefix+'verify_ack')
        if st.button('保存本目标依据核实',key=prefix+'verify_evidence',disabled=not(choices and verification_ack and len(verification_reason.strip())>=5)):
            request={'purpose':'correction_proof','target':proof_target,'evidence_refs':[{'owner_batch_id':r['owner_batch_id'],'evidence_id':r['evidence_id']} for r in choices],
                'verification_decision':'verified_for_target','review':{'review_state':'user_confirmed','basis_type':'user_formal_review','reason':verification_reason},'acknowledged':True}
            perform(lambda:service.verify_evidence_for_target(bid,request,command_id=command(),expected_revision=view.revision_id))
        selected_refs = st.multiselect('选择针对本目标已正式核实的依据（跨表须覆盖双方）', [r['canonical_ref'] for r in projection['eligible_refs']], format_func=lambda e: e['evidence_id'], key=prefix + 'refs', on_change=clear_issue_confirmation)
        confirm_reason = st.text_input('该问题的确认原因（至少5字）', key=prefix + 'confirm_reason', on_change=clear_issue_confirmation)
        explicit = st.checkbox('已核对所选问题全部来源，本次为正式确认', key=prefix + 'explicit')
        if st.button('提交此项确认', key=prefix + 'confirm_issue', disabled=not view.writes_allowed or target is None or not selected_refs or len(confirm_reason.strip()) < 5 or not explicit):
            rr = {'review_state': 'user_confirmed', 'basis_type': 'user_formal_review', 'reason': confirm_reason, 'evidence_refs': selected_refs}
            if target[0] == 'pair':
                perform(lambda: service.confirm_pairing_issue(bid, {'generation_id': pair['link_context']['generation_id'], 'event_id': target[1]}, rr, command_id=command(), expected_revision=view.revision_id))
            else:
                perform(lambda: service.confirm_analysis_issue(bid, target[1], rr, command_id=command(), expected_revision=view.revision_id))
else:
    branch = st.selectbox('计算分支', ['raw', 'corrected'], key=prefix + 'branch')
    preview = service.preview_calculation_inputs(bid, branch, expected_revision=view.revision_id)
    if not preview['ready']:
        st.warning('未完成原因/阻断：' + '；'.join(preview['reasons']))
        st.info('下一步：返回准备页处理单位、来源、重复或ND问题；公式/配对问题在本页逐项确认。')
    else:
        st.info('输入预检可用；正式执行仍通过完整门禁。下一步：执行正式CBE，再查看样品解释。')
    c1, c2 = st.columns(2)
    passed = c1.number_input('合格上限（%）', min_value=0.0, value=5.0, key=prefix + 'pass')
    warned = c2.number_input('警告上限（%）', min_value=0.0, value=10.0, key=prefix + 'warn')
    if st.button('执行正式CBE', type='primary', key=prefix + 'compute', disabled=not view.writes_allowed or not preview['ready'] or warned < passed):
        perform(lambda: service.run_cbe_verified(bid, {'branch': branch, 'thresholds': {'pass_limit_pct': passed, 'warn_limit_pct': warned}}, command_id=command(), expected_revision=view.revision_id))
    cid = analysis.get('current', {}).get('cbe')
    if cid:
        result = analysis['artifacts'][cid]
        if result.get('external_input_notice'):
            st.info(result['external_input_notice'])
        st.write('当前结果状态：' + result['status'])
        if result['status'] == 'invalidated':
            st.warning('旧结果已失效，不能显示为当前成功结果。')
        elif result['outcome'] == 'blocked':
            st.error('；'.join(result['reasons']))
        elif result['status'] == 'completed':
            st.dataframe(analysis_view['result_rows'], hide_index=True)
            samples = sorted({p['sample_id'] for p in result['provenance']})
            sample_id = st.selectbox('查看样品解释', samples, key=prefix + 'explain')
            st.json(service.get_cbe_explanation(bid, cid, sample_id, revision_id=view.revision_id))
    st.caption('原始记录、公式派生、BDL替代各保留来源标签；本版没有人工数值覆盖、QC、诊断或绘图。')
