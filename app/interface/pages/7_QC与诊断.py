"""Read-only scientific checks, through the registered Batch4 service only."""
import copy
from uuid import uuid4
import streamlit as st
from quality_service import QualityService
from quality_dependencies import artifact_current, acceptance_status, semantic_identity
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
from workspace_runtime import qc_review_status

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
# 分支选择键不含 revision：切换分支即按所选分支重新预检（批 07，
# 预检/运行/报告同分支，不以 raw 预检冒充 corrected 就绪）。
branch_key = 'q4:' + view.project_id + ':' + bid + ':branch'


def perform(call, label):
    try:
        result = call()
        ctx['last_read_revision'] = result.revision_id
        # 成功提示绑定项目/批次/对象，未完成或他批操作不显示保存成功。
        ctx['notice'] = {'project_id': view.project_id, 'batch_id': bid,
                         'object_id': result.object_id,
                         'text': (label + '：已复用当前结果（对象 ' + result.object_id[:8] + '），未新建。'
                                  if result.reused else
                                  label + '：本次操作已保存（对象 ' + result.object_id[:8]
                                  + '）；不表示科学检查全部通过。')}
        st.rerun()
    except Exception as exc:
        st.error('操作未完成，未保存：' + str(exc))


notice = ctx.pop('notice', None)
if isinstance(notice, dict) and notice.get('project_id') == view.project_id \
        and notice.get('batch_id') == bid:
    st.success(notice['text'])
branch = st.selectbox('检查分支（预检、运行与报告采用同一分支）',
                      ['raw', 'corrected'], key=branch_key,
                      format_func=lambda b: 'raw（原始分支）' if b == 'raw' else 'corrected（修正分支）')
preflight = service.get_quality_preflight(bid, expected_revision=view.revision_id, branch=branch)
if not preflight['input_ready']:
    st.warning(f"分支 {branch} 预检未就绪：" + '；'.join(preflight['reasons']))
    st.page_link('pages/6_R3_输入准备.py', label='返回输入准备')
    st.stop()
context = preflight['context']
status_strip([('项目', view.project_id), ('批次', bid), ('分支', branch),
               ('样品数', len(context['sample_ids'])), ('物理样品行', context['sample_row_count']),
               ('项目版本', view.revision_id[:8])])
st.caption(context['scope_notice'])
if context.get('profile_id'):
    st.caption('当前 QC 配置编号：' + context['profile_id'][:8])
if context['external_input_notice']:
    st.info(context['external_input_notice'])
st.caption(context['measurement_notice'])
if context['cbe_notice']:
    st.info(context['cbe_notice'])
if context['mad_notice']:
    st.info(MAD_NOTICE)
with section_card('① 生成质量检查', f'按所选分支 {branch} 生成；报告在下方卡片中查看。', key='q4-run-card'):
    if st.button(f'生成质量检查（{branch} 分支）', type='primary', key=prefix+'qc'):
        perform(lambda: service.run_quality_checks(bid, {'branch': branch}, command_id=str(uuid4()), expected_revision=view.revision_id),
                f'质量检查（{branch} 分支）')
quality_view = service.get_quality_view(bid, expected_revision=view.revision_id)
quality = quality_view['quality']
for issue in quality_view.get('reference_binding_issues', []):
    st.error('当前配置参考格绑定错配（运行 QC 将被拒绝）：' + issue['message'])

with section_card('② 水体分组与参考指标适用性（可跳过）', key='q4-profile-card'):
    st.caption('缺分组仅使MAD不可评估。参考值排除不改原值；恢复后重新检查依赖并重新生成报告。TEMP仅作参考。'
               '未改动的既有设置将作为显式继承记录来源配置编号，可查不串批。')
    existing = quality['profiles'].get(quality['profile_id'], {}).get('value', {})
    water = st.selectbox('本批水体类型（明确知道时再选择）', ['', '地下水', '地表水'], index=None, key=prefix+'water')
    refs = copy.deepcopy(existing.get('references', {}))
    records = {r['reference_id']: r for r in context['references'] if r['metric'] != 'TEMP'}
    st.dataframe(context['references'], hide_index=True)
    rid = st.selectbox('调整一个参考格（排序后仍按原格ID定位）', list(records), index=None,
        format_func=lambda r: records[r]['sample_id']+' · '+records[r]['metric']+' · '+records[r]['cell'], key=prefix+'reference')
    pending_edit = False
    edited_key = None
    if rid:
        record = records[rid]
        edited_key = record['sample_id']+'|'+record['metric']
        setting = refs.get(edited_key, {})
        role = st.selectbox('用户确认的测量角色', ['unknown','independent_measurement','nonindependent_derived'],
            index=['unknown','independent_measurement','nonindependent_derived'].index(setting.get('role','unknown')),
            format_func=lambda x: {'unknown':'测定独立性未知，仅数值筛查','independent_measurement':'独立实测（本次QC角色）','nonindependent_derived':'非独立派生，不作独立比较'}[x], key=prefix+'role')
        participates = st.checkbox('参与本次QC（恢复也需重新执行QC）',value=setting.get('participates',True),key=prefix+'participates')
        reason = st.text_input('本参考格选源/排除/恢复依据与原因（至少5字）',value=setting.get('reason',''),key=prefix+'reference_reason')
        candidate = {'reference_id': rid, 'role': role, 'participates': participates,
                     'reason': reason, 'evidence_refs': setting.get('evidence_refs', []),
                     'binding': record.get('binding')}
        unchanged = all(setting.get(k) == candidate[k]
                        for k in ('reference_id', 'role', 'participates', 'reason'))
        if len(reason.strip()) >= 5:
            refs[edited_key] = candidate
        elif not unchanged:
            # 未完成的本次编辑：禁止保存，绝不显示保存成功（批 07）。
            pending_edit = True
            st.warning(f"{record['sample_id']}·{record['metric']}·{record['cell']} 的编辑未完成："
                       '依据与原因至少5字。补齐前不能保存配置，本次编辑尚未保存。')
    why = st.text_input('本次配置确认原因（至少5字）',key=prefix+'profile_reason')
    ack = st.checkbox('明确确认本次分组和参考适用范围；不更改原始数据或来源声明',key=prefix+'profile_ack')
    if st.button('保存配置版本',key=prefix+'save_profile',
                 disabled=pending_edit or not(ack and len(why.strip())>=5)):
        water_types = {s:water for s in context['sample_ids']} if water else copy.deepcopy(existing.get('water_types',{}))
        inherited = None
        if quality['profile_id']:
            inherited_refs = [k for k, v in refs.items()
                              if k != edited_key and k in existing.get('references', {})
                              and all(v.get(f) == existing['references'][k].get(f)
                                      for f in ('reference_id', 'role', 'participates'))]
            inherited_water = [] if water else sorted(existing.get('water_types', {}))
            if inherited_refs or inherited_water:
                inherited = {'profile_id': quality['profile_id'], 'batch_id': bid,
                             'reference_keys': sorted(inherited_refs),
                             'water_type_samples': inherited_water}
        profile = {'water_types': water_types, 'references': refs,
                   'review_state': 'user_confirmed', 'reason': why,
                   'inherited_from': inherited}
        perform(lambda: service.save_quality_profile(bid, profile, command_id=str(uuid4()), expected_revision=view.revision_id),
                'QC配置')

identity = semantic_identity()
oid = quality['current'].get('quality')
if oid:
    artifact = quality['artifacts'][oid]
    report_branch = artifact['request'].get('branch')
    review = qc_review_status(view.state, bid, oid, branch=branch)
    is_current = review['usable'] and artifact_current(view.state, bid, artifact, identity)
    if is_current:
        label = f'（{report_branch} 分支）'
    elif not review['branch_matches']:
        label = f'（{report_branch} 分支，与预检分支不符）'
    elif review['inputs_match'] and not review['approved']:
        label = '（已执行，身份未核准）'
    else:
        label = '（历史，已失效或绑定不符）'
    st.subheader('质量报告' + label)
    st.write('状态：' + artifact['status'] + ' · 分支：' + str(report_branch)
             + ' · 对象：' + oid[:8]
             + (' · 配置：' + str((artifact.get('binding') or {}).get('profile_id'))[:8]
                if (artifact.get('binding') or {}).get('profile_id') else ''))
    if not is_current:
        st.warning('本报告仅供复核，不能作为当前结果或生成正式诊断。' + review['notice'])
        if not review['approved']:
            st.caption(acceptance_status(identity)['reason'])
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
    if st.button('生成诊断线索',key=prefix+'diagnostics',disabled=not is_current):
        perform(lambda:service.run_diagnostics(bid,oid,command_id=str(uuid4()),expected_revision=view.revision_id),
                '诊断线索')
did = quality['current'].get('diagnostics')
if did:
    a = quality['artifacts'][did]
    paired = (oid and is_current and quality_view.get('current_pair_matches')
              and artifact_current(view.state, bid, a, identity))
    st.subheader('诊断线索' + (f"（源于当前QC {oid[:8]}）" if paired else '（历史，与当前QC不成对）'))
    if not paired:
        st.warning('该诊断源于旧QC或已失效，不作为当前诊断；请对当前QC重新生成诊断。')
    st.info(DIAGNOSTIC_NOTICE)
    dr=load_diagnostics(a['value'])
    st.dataframe([{'diagnostic_id':f.diagnostic_id,'sample_id':f.sample_id,'field':f.field,'conclusion':f.conclusion,'confidence':f.confidence} for f in dr.findings],hide_index=True)
    selected=st.selectbox('查看诊断来源与限制',[f.diagnostic_id for f in dr.findings],index=None,key=prefix+'diagnostic')
    if selected:
        st.json(service.get_diagnostic_details(bid,did,selected,expected_revision=view.revision_id))
