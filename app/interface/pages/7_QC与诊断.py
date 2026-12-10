"""Read-only scientific checks, through the registered Batch4 service only."""
import copy
from uuid import uuid4
import streamlit as st
from quality_service import QualityService
from quality_codecs import load_quality, load_diagnostics
from application.preparation_codecs import unpack
from quality_models import MAD_NOTICE, DIAGNOSTIC_NOTICE

import sys as _sys
from pathlib import Path as _Path

_HERE = _Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parents[1] / 'hydrochem_datalab')):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
from subpage_layout import page_banner, section_card, status_strip, subpage_css

subpage_css()

page_banner('水样分析工作台 · 详细工具 04', 'QC与诊断',
            '只读检查，不修改检测值、不补算CBE、不自动解除计算门禁。')
ctx = st.session_state.get('hydro_guided_context', {})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在侧栏打开项目并选择工作批次。')
    st.stop()
service = QualityService.open_project(ctx['project_path'], actor=ctx['actor'])
view = service.get_project_view()
if view.state is None or view.project_id != ctx.get('project_id'):
    st.error('项目身份或证据不可核验。')
    st.stop()
bid = ctx.get('batch_id')
if bid not in view.state['batches']:
    st.info('请先在侧栏明确选择工作批次。')
    st.stop()
if not view.writes_allowed:
    st.error('；'.join(view.blockers))
    st.stop()
prefix = 'q4:' + view.project_id + ':' + bid + ':' + view.revision_id + ':'


def perform(call):
    try:
        result = call()
        ctx['last_read_revision'] = result.revision_id
        ctx['notice'] = ('success', '已复用当前结果。' if result.reused else '本次操作已保存；不表示科学检查全部通过。')
        st.rerun()
    except Exception as exc:
        st.error('操作未完成：' + str(exc))


if ctx.get('notice'):
    _, notice = ctx.pop('notice')
    st.success(notice)
preflight = service.get_quality_preflight(bid, expected_revision=view.revision_id)
if not preflight['input_ready']:
    st.warning('；'.join(preflight['reasons']))
    st.page_link('pages/6_R3_输入准备.py', label='返回输入准备')
    st.stop()
context = preflight['context']
status_strip([('项目', view.project_id), ('批次', bid),
               ('样品数', len(context['sample_ids'])), ('物理样品行', context['sample_row_count']),
               ('项目版本', view.revision_id[:8])])
st.caption(context['scope_notice'])
if context['external_input_notice']:
    st.info(context['external_input_notice'])
st.caption(context['measurement_notice'])
if context['cbe_notice']:
    st.info(context['cbe_notice'])
if context['mad_notice']:
    st.info(MAD_NOTICE)
with section_card('① 生成质量检查', '选择检查分支后生成；报告在下方卡片中查看。', key='q4-run-card'):
    branch = st.selectbox('检查分支', ['raw', 'corrected'], key=prefix+'branch')
    if st.button('生成质量检查', type='primary', key=prefix+'qc'):
        perform(lambda: service.run_quality_checks(bid, {'branch': branch}, command_id=str(uuid4()), expected_revision=view.revision_id))
quality = service.get_quality_view(bid, expected_revision=view.revision_id)['quality']

with section_card('② 水体分组与参考指标适用性（可跳过）', key='q4-profile-card'):
    st.caption('缺分组仅使MAD不可评估。参考值排除不改原值；恢复后重新检查依赖并重新生成报告。TEMP仅作参考。')
    existing = quality['profiles'].get(quality['profile_id'], {}).get('value', {})
    water = st.selectbox('本批水体类型（明确知道时再选择）', ['', '地下水', '地表水'], index=None, key=prefix+'water')
    refs = copy.deepcopy(existing.get('references', {}))
    records = {r['reference_id']: r for r in context['references'] if r['metric'] != 'TEMP'}
    st.dataframe(context['references'], hide_index=True)
    rid = st.selectbox('调整一个参考格（排序后仍按原格ID定位）', list(records), index=None,
        format_func=lambda r: records[r]['sample_id']+' · '+records[r]['metric']+' · '+records[r]['cell'], key=prefix+'reference')
    if rid:
        record = records[rid]
        key = record['sample_id']+'|'+record['metric']
        setting = refs.get(key, {})
        role = st.selectbox('用户确认的测量角色', ['unknown','independent_measurement','nonindependent_derived'],
            index=['unknown','independent_measurement','nonindependent_derived'].index(setting.get('role','unknown')),
            format_func=lambda x: {'unknown':'测定独立性未知，仅数值筛查','independent_measurement':'独立实测（本次QC角色）','nonindependent_derived':'非独立派生，不作独立比较'}[x], key=prefix+'role')
        participates = st.checkbox('参与本次QC（恢复也需重新执行QC）',value=setting.get('participates',True),key=prefix+'participates')
        reason = st.text_input('本参考格选源/排除/恢复依据与原因（至少5字）',value=setting.get('reason',''),key=prefix+'reference_reason')
        if len(reason.strip()) >= 5:
            refs[key] = {'reference_id':rid,'role':role,'participates':participates,'reason':reason,'evidence_refs':setting.get('evidence_refs',[])}
    why = st.text_input('本次配置确认原因（至少5字）',key=prefix+'profile_reason')
    ack = st.checkbox('明确确认本次分组和参考适用范围；不更改原始数据或来源声明',key=prefix+'profile_ack')
    if st.button('保存配置版本',key=prefix+'save_profile',disabled=not(ack and len(why.strip())>=5)):
        water_types = {s:water for s in context['sample_ids']} if water else copy.deepcopy(existing.get('water_types',{}))
        profile={'water_types':water_types,'references':refs,'review_state':'user_confirmed','reason':why}
        perform(lambda:service.save_quality_profile(bid,profile,command_id=str(uuid4()),expected_revision=view.revision_id))

oid = quality['current'].get('quality')
if oid:
    artifact = quality['artifacts'][oid]
    st.subheader('质量报告')
    st.write('状态：'+artifact['status'])
    if artifact['status'] == 'invalidated':
        st.warning('历史报告已失效，请明确重新生成；不作为当前结果。')
    report = load_quality(artifact['value'])
    report_context = unpack(artifact['context'], 'qc_input_context')
    if report_context['external_input_notice']:
        st.info(report_context['external_input_notice'])
    if report_context['mad_notice']:
        st.info(MAD_NOTICE)
    severity = st.multiselect('筛选状态/严重度', ['error','warning','info','not_assessable'],default=['error','warning','info','not_assessable'],key=prefix+'severity')
    rows=[f.to_dict() for f in report.findings if f.severity in severity]
    st.caption('无finding不自动表示规则通过；不可评估单独列示。')
    st.dataframe([{k:r[k] for k in ('finding_id','sample_id','rule_id','severity','status','field','message')} for r in rows],hide_index=True)
    selected=st.selectbox('查看QC具体依据和原格', [r['finding_id'] for r in rows],index=None,key=prefix+'finding')
    if selected:
        st.json(service.get_quality_finding_details(bid,oid,selected,expected_revision=view.revision_id))
    with section_card('算法原始限制说明'):
        st.write(report.known_limitations)
        st.caption('以上是冻结算法保留的历史说明；当前应用已接入只读诊断，未改写原文。')
    if st.button('生成诊断线索',key=prefix+'diagnostics',disabled=artifact['status']!='completed'):
        perform(lambda:service.run_diagnostics(bid,oid,command_id=str(uuid4()),expected_revision=view.revision_id))
did = quality['current'].get('diagnostics')
if did:
    a=quality['artifacts'][did]
    st.subheader('诊断线索 · '+a['status'])
    st.info(DIAGNOSTIC_NOTICE)
    dr=load_diagnostics(a['value'])
    st.dataframe([{'diagnostic_id':f.diagnostic_id,'sample_id':f.sample_id,'field':f.field,'conclusion':f.conclusion,'confidence':f.confidence} for f in dr.findings],hide_index=True)
    selected=st.selectbox('查看诊断来源与限制',[f.diagnostic_id for f in dr.findings],index=None,key=prefix+'diagnostic')
    if selected:
        st.json(service.get_diagnostic_details(bid,did,selected,expected_revision=view.revision_id))
