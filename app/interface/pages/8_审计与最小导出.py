"""Only service calls own export state, file construction and publication."""
import json
import sys as _sys
from pathlib import Path as _Path
from uuid import uuid4

_HERE = _Path(__file__).resolve().parent
for _p in (str(_HERE.parent), str(_HERE.parents[1] / 'hydrochem_datalab')):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

import streamlit as st
from batch5.export_service import ExportService
from batch5.audit_views import AuditQueryService
from batch5.export_models import replay_message,failure_details
from subpage_layout import page_banner, section_card, status_strip, subpage_css

subpage_css()

page_banner('水样分析工作台 · 详细工具 05', '全局审计与最小导出',
            '读取已保存结果，不补算、不自动确认。QC与诊断仅提供索引。')
ctx=st.session_state.get('hydro_guided_context',{})
if not ctx.get('project_path') or not ctx.get('actor'):
    st.info('先在侧栏打开项目。');st.stop()
service=ExportService(ctx['project_path'],actor=ctx['actor'])
view=service.get_project_view()
if view.state is None or view.project_id!=ctx.get('project_id') or not view.writes_allowed:
    st.error('项目身份或证据不可核验；'+'；'.join(view.blockers));st.stop()
revision=view.revision_id
prefix='b5:'+view.project_id+':'+ctx['actor']+':'+revision+':'
st.caption('当前项目版本：'+revision)
notice=ctx.pop('b5_notice',None)
if notice:st.success(notice)
status_strip([('项目',view.project_id),('操作者',ctx['actor']),('项目版本',revision[:8])])
with section_card('① 审计记录与来源','筛选只影响查看，不改变审计链本身。',key='b5-audit-card'):
    sample=st.text_input('按样品筛选（只影响查看）',key=prefix+'sample')
    status=st.selectbox('事件状态（只影响查看）',['全部','started','success','blocked','failed'],key=prefix+'status')
    query_batch=st.selectbox('查看批次（只影响查看）',['全部',*view.state['batches']],key=prefix+'query_batch')
    query_object=st.text_input('对象ID（可留空）',key=prefix+'query_object')
    query_actor=st.text_input('操作者（可留空）',key=prefix+'query_actor')
    query_start=st.text_input('起始时间（可留空，ISO 8601 UTC）',key=prefix+'query_start')
    query_end=st.text_input('结束时间（可留空，ISO 8601 UTC）',key=prefix+'query_end')
    filters={}
    if sample:filters['sample_id']=sample
    if status!='全部':filters['status']=status
    if query_batch!='全部':filters['batch_id']=query_batch
    for field,value in (('object_id',query_object),('actor',query_actor),('start_time',query_start),('end_time',query_end)):
        if value:filters[field]=value
    if st.button('查询审计',key=prefix+'query'):
        try:
            page=AuditQueryService(ctx['project_path'],actor=ctx['actor']).query(filters,expected_revision=revision)
            ctx['b5_audit_page']={'revision':revision,'actor':ctx['actor'],'project_id':view.project_id,'filters':filters,'page':page}
        except Exception as exc:st.error('查询失败：'+str(exc))
    audit_page=ctx.get('b5_audit_page')
    if audit_page and audit_page['revision']==revision and audit_page['actor']==ctx['actor'] and audit_page['project_id']==view.project_id and audit_page['filters']==filters:
        page=audit_page['page']
        st.caption('匹配事件 '+str(page['matched_total'])+'；本页'+str(len(page['events']))+'条。筛选视图不等于完整审计导出。')
        st.json(page)
        if page['next_cursor']and st.button('下一页审计',key=prefix+'next_audit'):
            try:
                audit_page['page']=AuditQueryService(ctx['project_path'],actor=ctx['actor']).query(filters,expected_revision=revision,cursor=page['next_cursor'])
                st.rerun()
            except Exception as exc:st.error('分页截面已变化或读取失败：'+str(exc))
    checkpoint_path=st.text_input('已有 checkpoint 文件（可留空，不会创建或更新）',key=prefix+'checkpoint')
    if st.button('核对审计链与 checkpoint',key=prefix+'check_audit'):
        try:st.json(AuditQueryService(ctx['project_path'],actor=ctx['actor']).get_status(checkpoint_path=checkpoint_path or None))
        except Exception as exc:st.error('审计核对失败：'+str(exc))

with section_card('② 已保存结果的状态与来源',key='b5-results-card'):
    try:
        indexed=service.list_results(expected_revision=revision,include_history=True)
        if indexed:
            choices={row['object_id']:row for row in indexed}
            selected_object=st.selectbox('查看结果对象（含历史）',list(choices),key=prefix+'result_object')
            row=choices[selected_object]
            st.json({k:v for k,v in row.items()if k!='ref'})
            if st.button('查看生产版本、来源坐标与关联审计',key=prefix+'result_details'):
                st.json({'来源':row['ref'],'审计':AuditQueryService(ctx['project_path'],actor=ctx['actor']).get_object_audit(row['ref'],expected_revision=revision)})
        else:st.info('尚无 CBE、QC 或诊断结果；可继续查看与导出审计。')
    except Exception as exc:st.error('结果来源读取失败：'+str(exc))

with section_card('③ 导出范围、预检与登记','先预检范围与状态，核对分享提示后再生成并登记导出包。',key='b5-export-card'):
    labels={'当前CBE最小结果':'minimal_results','完整审计（整个项目）':'audit_full','审计摘录（非完整链）':'audit_excerpt'}
    label=st.selectbox('导出内容',list(labels),key=prefix+'mode');mode=labels[label]
    batch_only=st.checkbox('仅当前工作批次',disabled=mode=='audit_full',key=prefix+'batch')
    if batch_only and mode!='audit_full' and ctx.get('batch_id') not in view.state['batches']:
        st.info('先在侧栏采用一个批次。');st.stop()
    allow_partial=st.checkbox('只纳入可用结果，并保留未完成批次清单',disabled=mode!='minimal_results',key=prefix+'partial')
    object_ids=[]
    if mode=='minimal_results':
        try:
            available=service.list_results({'batch_id':ctx.get('batch_id')if batch_only else None},expected_revision=revision)
            object_ids=st.multiselect('选择当前 CBE 对象（留空表示范围内全部）',[r['object_id']for r in available if r['kind']=='cbe'],key=prefix+'object_ids')
        except Exception as exc:st.error('当前结果列表不可核验：'+str(exc))
    filters={}
    if mode=='audit_excerpt':
        event_type=st.text_input('摘录事件类型（留空不限制）',key=prefix+'event_type')
        excerpt_sample=st.text_input('摘录样品ID（留空不限制）',key=prefix+'excerpt_sample')
        if event_type:filters['event_type']=event_type
        if excerpt_sample:filters['sample_id']=excerpt_sample
    request={'mode':mode,'batch_id':ctx.get('batch_id')if batch_only and mode!='audit_full' else None,
             'object_ids':object_ids,'allow_partial':allow_partial if mode=='minimal_results' else False,'filters':filters}
    st.info('导出前请检查原表。若排除行含未授权内容，请保留原件，另建移除未授权行的净表，作为新批次导入并重新核实、计算后再导出。仅在界面排除行不能授权披露。')
    if st.button('预检范围与状态',key=prefix+'preflight'):
        try:
            plan=service.preflight(request,expected_revision=revision)
            ctx['b5_plan']={'project_id':view.project_id,'actor':ctx['actor'],'revision':revision,'request':request,
                            'command_id':str(uuid4()),'plan':plan}
        except Exception as exc:st.error('预检未通过：'+str(exc))
    draft=ctx.get('b5_plan')
    valid=draft and draft['project_id']==view.project_id and draft['actor']==ctx['actor'] and draft['revision']==revision and draft['request']==request
    if valid:
        disclosure=draft['plan'].get('disclosure',{})
        st.json({'范围':draft['plan']['scope'],'CBE对象数':draft['plan']['cbe_count'],'读取版本':revision,
                 '身份验收':draft['plan'].get('identity_acceptance'),
                 '披露范围':{k:disclosure.get(k)for k in ('necessary_batch_ids','disclosed_batch_ids',
                     'authorized_batch_ids','dependencies','authorization_required','blocked')}})
        _acc=(draft['plan'].get('identity_acceptance') or {}).get('status')
        if _acc!='accepted':
            st.warning('当前运行身份组合未核准（'+str(_acc)+'）：生成包不得标已验收/当前，'
                       '代码变更须按范围重新验收并保留旧登记。哈希一致不等于科学正确。')
        st.warning(draft['plan']['share_notice'])
        submit_request=request;authorized=True
        if disclosure.get('blocked'):
            st.error('本包真正依赖范围外批次证据，未逐批授权不得生成外发包。依赖理由见上方披露范围。')
            auth_reason=st.text_input('跨批披露授权理由（至少5字，将写入披露清单）',key=prefix+'auth_reason')
            auth_ack=st.checkbox('我明确授权披露上述依赖批次的必要证据，并知悉其样品与原表快照将随包外发。',key=prefix+'auth_ack')
            authorized=bool(auth_ack and len(auth_reason.strip())>=5)
            submit_request={**request,'disclosure_authorizations':[
                {'batch_id':b,'reason':auth_reason.strip(),'acknowledged':True}
                for b in disclosure.get('authorization_required',[])]}
        acknowledged=st.checkbox('我已核对导出范围，并知悉原样审计未脱敏，分享前需检查敏感信息。',key=prefix+'ack')
        if st.button('生成并登记导出包',disabled=not(acknowledged and authorized),key=prefix+'submit'):
            try:
                result=service.submit(submit_request,command_id=draft['command_id'],expected_revision=revision)
                # A replay result's revision is historical. Current must be read independently.
                current=service.get_project_view()
                ctx['last_read_revision']=current.revision_id
                ctx['b5_notice']=replay_message(result)+' 当前项目版本：'+current.revision_id+'。'
                ctx['b5_last_export']=result.object_id
                st.rerun()
            except Exception as exc:
                st.error('导出未完成：'+str(exc)+'；请保留项目证据，不自动修复。')
                st.json(failure_details(exc))

with section_card('④ 已登记的导出包',key='b5-downloads-card'):
    try:
        exports=service.list_exports(expected_revision=revision)
        if not exports:st.info('尚无已发布导出。')
        else:
            options={r['record']['export_id']:r for r in exports}
            selected=st.selectbox('选择导出记录',list(options),key=prefix+'saved')
            row=options[selected]
            st.json({'发布':row['publication_status'],'内容':row['content_status'],'审计截面':row['audit_freshness'],
                     '运行身份核准状态':row['runtime_acceptance']['status'],
                     '结果生产版本':row['producer_revision_id'],'当前项目版本':row['current_revision_id'],'原因':row['reasons']})
            history=st.checkbox('明确下载历史快照（保留原时间、ID与内容）',
                                key=prefix+'history:'+selected)
            if row['content_status']!='current':
                st.warning('；'.join(row['reasons']))
            if row['content_status']=='current' or history:
                download=service.read_download(selected,expected_revision=revision,history=history)
                st.download_button('下载已登记ZIP',download['data'],download['filename'],'application/zip',key=prefix+'download')
                receipt=service.get_publication_receipt(selected,expected_revision=revision)
                st.download_button('下载独立发布回执',json.dumps(receipt,ensure_ascii=False,indent=2).encode('utf-8'),
                                   selected+'_receipt.json','application/json',key=prefix+'receipt')
                st.caption('下载已有字节不重算、不重新记账；浏览器是否成功保存留最终验收。')
    except Exception as exc:st.error('导出记录读取失败：'+str(exc))
