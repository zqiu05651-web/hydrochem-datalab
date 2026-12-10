"""All persistence and scientific operations go through the application service."""
import copy
import json
from uuid import uuid4
import pandas as pd
import streamlit as st
from application.preparation_service import PreparationService
from application.errors import ApplicationError

BASIS_LABELS={'original_detection_record':'原始检测记录','laboratory_statement':'实验室说明',
    'user_formal_review':'用户正式核对','temporary_inference':'临时推断'}
SOURCE_LABELS={'unverified':'来源未核实','measured':'原始实测','formula_derived':'公式或其他派生'}

def mapping_body(prep):
    return {k:copy.deepcopy(prep['mapping'][k]) for k in ('settings','column_fields','conflict_selections',
        'extra_excluded_rows','exclusions_acknowledged')}

def refs_for(prep,ids):
    return [{'evidence_id':e['evidence_id'],'source_sha256':e['source_sha256'],'source_locator':e['source_locator']}
            for e in prep['evidence_records'] if e['evidence_id'] in ids]

def command():
    return str(uuid4())

def perform(call):
    try:
        result=call()
        st.session_state['last_message']='已复用当前结果，审计未重复。' if result and result.reused else '当前版本已发布；不表示正式计算已就绪。'
        st.rerun()
    except ApplicationError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(f'操作未完成：{type(exc).__name__}：{exc}；请核查，未显示为普通成功。')

st.info('本批只准备输入；配对、CBE、质量与诊断尚未接入。旧项目请保留，用本入口新建项目重导入。')
with st.sidebar:
    actor=st.text_input('实际操作者',key='b2_actor')
    project_path=st.text_input('本机项目目录（源码目录之外）',key='b2_project')
    left,right=st.columns(2)
    if left.button('新建项目',key='b2_create',disabled=not(actor.strip() and project_path.strip())):
        try:
            PreparationService.create_project(project_path,actor=actor,command_id=command())
            st.session_state['b2_active']=project_path
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
    if right.button('打开项目',key='b2_open',disabled=not(actor.strip() and project_path.strip())):
        st.session_state['b2_active']=project_path
        st.rerun()
if 'b2_active' not in st.session_state or not actor.strip():
    st.info('先新建或打开项目，填写实际操作者；不会因页面刷新自动创建项目或写审计。')
    st.stop()
service=PreparationService.open_project(st.session_state['b2_active'],actor=actor)
view=service.get_project_view()
st.caption('当前版本：'+str(view.revision_id))
if not view.writes_allowed:
    st.error('项目已锁写：'+'；'.join(view.blockers))
if view.state is None:
    st.stop()
if 'last_message' in st.session_state:
    st.success(st.session_state.pop('last_message'))
with st.expander('导入新的原始Excel（保留只读副本）',expanded=not view.state['batches']):
    source=st.text_input('Excel完整路径',key='b2_source')
    if st.button('登记原件副本',key='b2_register',disabled=not view.writes_allowed or not source):
        perform(lambda:service.register_source(source,command_id=command(),expected_revision=view.revision_id))
if not view.state['batches']:
    st.info('请先登记原始Excel；空项目不表示没有问题。')
    st.stop()
batch_id=st.selectbox('当前批次',list(view.state['batches']),key='b2_batch')
batch=view.state['batches'][batch_id]
prefix='b2:'+batch_id+':'+view.revision_id+':'
tabs=st.tabs(['输入与声明','追溯与清洗','依据与人工确认'])
with tabs[0]:
    sheets=service.list_source_sheets(batch_id)
    saved_sheet=batch.get('import_parse',{}).get('snapshot',{}).get('sheet')
    sheet=st.selectbox('明确选择工作表',sheets,index=list(sheets).index(saved_sheet) if saved_sheet in sheets else 0,key=prefix+'sheet')
    if st.button('解析工作表',key=prefix+'parse',disabled=not view.writes_allowed):
        perform(lambda:service.parse_source(batch_id,sheet,command_id=command(),expected_revision=view.revision_id))
    if 'import_parse' in batch:
        data=service.get_import_view(batch_id)
        snapshot=data['snapshot']
        prep=service.get_preparation_view(batch_id)['preparation']
        saved=prep.get('mapping') or {}
        settings=saved.get('settings',{})
        st.caption(f"原表{snapshot['max_row']}×{snapshot['max_column']}；单位可先留空保存，以后补充。原值不换算。")
        st.warning('纵向或多行表头无法自动解释时，请指定表头行、数据范围和样品列；仍不适配请另建副本整理为每行一个样品，不改原件。')
        c1,c2,c3,c4,c5=st.columns(5)
        header=c1.number_input('表头行',1,snapshot['max_row'],settings.get('header_row',1),key=prefix+'header')
        start=c2.number_input('数据起始行',1,snapshot['max_row'],settings.get('data_start_row',min(2,snapshot['max_row'])),key=prefix+'start')
        end=c3.number_input('数据结束行',1,snapshot['max_row'],settings.get('data_end_row',snapshot['max_row']),key=prefix+'end')
        sample=c4.selectbox('样品编号列',list(range(1,snapshot['max_column']+1)),index=(settings['sample_column']-1) if settings.get('sample_column') else None,key=prefix+'sample')
        unit_options=[None,*range(1,snapshot['max_row']+1)]
        unit_row=c5.selectbox('单位行（无则留空）',unit_options,index=unit_options.index(settings.get('unit_row')),key=prefix+'unit_row')
        marks=st.checkbox('我看到有含义的格式标记（软件不读取颜色）',value=settings.get('format_marks_reported',False),key=prefix+'marks')
        body={'settings':{'header_row':header,'data_start_row':start,'data_end_row':end,
            'sample_column':sample,'unit_row':unit_row,'format_marks_reported':marks},
            'conflict_selections':{},'extra_excluded_rows':[], 'exclusions_acknowledged':False}
        if sample:
            try:
                proposal=service.preview_mapping(batch_id,body['settings'])
                fields={}
                options=[None,*service.get_preparation_options()['fields']]
                with st.expander('逐列指定指标；未识别列可保留参考',expanded=False):
                    for col in proposal['columns']:
                        old=saved.get('column_fields',{}).get(str(col['column']),col['field'])
                        fields[str(col['column'])]=st.selectbox(f"{col['letter']} · {col['header']}",options,
                            index=options.index(old),key=prefix+'field'+str(col['column']))
                body['column_fields']=fields
                proposal=service.preview_mapping(batch_id,body['settings'],column_fields=fields)
                for group in proposal['conflicts']:
                    choices=[0,*group['columns']]
                    prior=saved.get('conflict_selections',{}).get(group['field'])
                    chosen=st.selectbox('冲突 '+group['field']+'：选输入列，0表示全部参考',choices,
                        index=choices.index(prior) if prior in choices else None,key=prefix+'conflict'+group['field'])
                    if group['suggestions']:
                        st.caption('数值比值仅提示可能的换算关系，不证明单位或来源；无默认选择。')
                    if chosen is not None:
                        body['conflict_selections'][group['field']]=chosen
                for text in proposal['warnings']:
                    st.warning(text)
                st.caption(proposal['format_notice'])
                # Convert only the view column. Persisted proposal values stay typed
                # and untouched; Arrow cannot infer mixed nested numbers/space strings.
                excluded_rows_display=[
                    {'row':item['row'],'reason':item['reason'],
                     '原始单元格内容':json.dumps(item.get('values',[]),ensure_ascii=False,default=str)}
                    for item in proposal['excluded_rows']]
                st.dataframe(excluded_rows_display,hide_index=True)
                st.caption('表尾无编号数字行保留为疑似非样品行；没有静默删除。')
                body['extra_excluded_rows']=st.multiselect('额外排除候选样品行',proposal['included_rows'],
                    default=[r for r in saved.get('extra_excluded_rows',[]) if r in proposal['included_rows']],key=prefix+'exclude')
                body['exclusions_acknowledged']=st.checkbox('已核对选列、样品范围及全部排除行',value=False,key=prefix+'structure_ack')
                preview=service.preview_preparation(batch_id,body)
                existing={d['column_index']:d for d in prep['input_declarations']}
                body['declarations']={}
                input_declarations=[d for d in preview['declarations'] if d['column_role']=='input']
                ion_columns=[d['column_index'] for d in input_declarations if d['metric_selection'] not in ('TDS','pH','EC','TEMP')]
                bulk_targets=st.multiselect('批量单位仅作用于明确选中的离子列（不含TDS/参考列）',ion_columns,key=prefix+'bulk_targets')
                bulk=st.selectbox('批量单位候选',service.get_preparation_options()['units'],index=None,key=prefix+'bulk')
                if st.button('将候选单位填入选中列（尚未保存/确认）',disabled=not bulk or not bulk_targets,key=prefix+'bulk_apply'):
                    for col in bulk_targets:
                        st.session_state[prefix+'unit'+str(col)]=bulk
                    st.rerun()
                for d in input_declarations:
                    old=existing.get(d['column_index'],d)
                    unit_options=[None,*(('mg/L',) if d['metric_selection']=='TDS' else ('µS/cm','mS/cm') if d['metric_selection']=='EC' else ('°C',) if d['metric_selection']=='TEMP' else ('无量纲',) if d['metric_selection']=='pH' else ('mg/L','mmol/L','meq/L'))]
                    c1,c2=st.columns(2)
                    u=c1.selectbox(f"{d['column_letter']} {d['metric_selection']} 单位（待确认可保存）",unit_options,
                        index=unit_options.index(old['unit_selection']) if old['unit_selection'] in unit_options else 0,key=prefix+'unit'+str(d['column_index']))
                    sources=['unverified','measured','formula_derived']
                    nature=c2.selectbox(f"{d['column_letter']} 来源性质",sources,index=sources.index(old['source_nature_selection']),format_func=lambda v:SOURCE_LABELS[v],key=prefix+'nature'+str(d['column_index']))
                    body['declarations'][str(d['column_index'])]={'unit_selection':u,'source_nature_selection':nature}
                if not snapshot['formulas_available']:
                    st.warning('.xls读取器不可判定公式；不能把缓存数值视作已核实实测。可保留待确认候选。')
                else:
                    st.caption('.xlsx/.xlsm可读公式文本与已有缓存，不执行或重算公式。')
                st.caption('计算TDS/阳离子/阴离子/误差仅参考；误差为小数形式，原值不覆盖。')
                mode=st.radio('提交模式',['provisional','user_confirmed'],format_func=lambda v:'临时草稿（待确认）' if v=='provisional' else '本次正式确认',key=prefix+'mode')
                basis=st.selectbox('依据类型',service.get_preparation_options()['basis_types'],index=None,format_func=lambda v:BASIS_LABELS[v],key=prefix+'basis')
                reason=st.text_input('原因（至少5字）',key=prefix+'reason')
                evidence_ids=st.multiselect('本次核对引用的已有依据', [e['evidence_id'] for e in prep['evidence_records']],key=prefix+'evidence_refs')
                targets=['结构与排除行',*[f"{d['column_index']}:{axis}" for d in input_declarations for axis in ('metric','unit','source_nature')]]
                chosen_targets=st.multiselect('本次实际核对的目标（逐轴独立）',targets,key=prefix+'targets')
                st.warning('发布单位/指标/来源变化将使本批相关结果整体失效；仅预览或取消不会改变当前版本，也不会自动重算。')
                if st.button('保存草稿' if mode=='provisional' else '提交本次真实确认',key=prefix+'save',
                    disabled=not view.writes_allowed or not chosen_targets or not basis or len(reason.strip())<5):
                    body['reviews']=[]
                    for target in chosen_targets:
                        ref={'axis':'structure'} if target=='结构与排除行' else {'column':int(target.split(':')[0]),'axis':target.split(':')[1]}
                        body['reviews'].append({'target':ref,'review_state':mode,'basis_type':basis,'reason':reason,'evidence_refs':refs_for(prep,evidence_ids)})
                    perform(lambda:service.save_mapping_review(batch_id,body,command_id=command(),expected_revision=view.revision_id))
            except ApplicationError as exc:
                st.warning(str(exc))
        else:
            st.warning('请手动指定样品列，不能凭数值密度猜样品行。')

with tabs[1]:
    data=service.get_preparation_view(batch_id)
    prep=data['preparation']
    st.write('步骤状态',prep['steps'])
    if st.button('建立当前版本追溯',key=prefix+'traces',disabled=not view.writes_allowed):
        perform(lambda:service.build_trace_artifact(batch_id,command_id=command(),expected_revision=view.revision_id))
    method=st.selectbox('本批BDL方法：0 / DL的一半 / DL', [0,1,2],index=None,key=prefix+'method')
    st.caption('空白永不填数；未定义破折号显示“请核实原表注”；含ND时禁止方法0，方法1/2缺有效限值仍为空。')
    if st.button('执行清洗并保留问题',key=prefix+'clean',disabled=not view.writes_allowed or method is None):
        perform(lambda:service.run_cleaning(batch_id,{'method':method},command_id=command(),expected_revision=view.revision_id))
    if data['records']:
        st.caption('图例：白=原始；浅蓝=公式/BDL派生；浅米色及文字=人工确认。数值来源与确认状态分别标注。')
        # Streamlit selection is positional in the displayed dataframe, not the source sheet.
        rows=data['records']
        table=[{k:r[k] for k in ('sample_id','ion','cell_address','raw_text','analysis_value','effective_unit','value_type','source_nature','unit_status','participates_in_analysis','is_current')} for r in rows]
        frame=pd.DataFrame(table)
        def row_style(row):
            color='#E8F0FA' if row['value_type'] in ('BDL_replacement','formula_derived') or row['source_nature']=='formula_derived' else '#FFFFFF'
            return ['background-color:'+('#FFF4DE' if k=='unit_status' and row['unit_status']=='confirmed' else color) for k in row.index]
        styled=frame.style.apply(row_style,axis=1).set_properties(subset=['analysis_value'],**{'text-align':'right','font-family':'monospace'})
        selection=st.dataframe(styled,hide_index=True,on_select='rerun',selection_mode=['single-cell','single-row'],key=prefix+'results')
        options=list(range(len(rows)))
        row=st.selectbox('追溯退路：选择记录行',options,format_func=lambda i:rows[i]['cell_address']+' '+rows[i]['sample_id'],key=prefix+'detailrow')
        st.selectbox('追溯退路：选择数值列',['raw_text','analysis_value'],key=prefix+'detailcol')
        if selection.selection.rows:
            row=selection.selection.rows[0]
        if selection.selection.cells:
            row=int(selection.selection.cells[0][0])
        _,right=st.columns([2,1])
        with right:
            st.json(service.get_preparation_cell_details(batch_id,rows[row]['trace_id'],revision_id=view.revision_id))
        artifact=prep['artifacts'].get('cleaning')
        if artifact:
            st.write('检测状态（与替代值分开）',artifact['detection_states'])
            st.write('问题报告',artifact['report']['payload'])
    else:
        st.info('尚无清洗输出；请先完成结构及指标核对、建立追溯。单位可保留待确认，输出会明确列出阻断。')

with tabs[2]:
    st.caption('依据登记与正式解释同一候选发布；不会自动读取表注或把临时解释当正式确认。')
    st.json(prep.get('review_records',[]))
    st.json(prep.get('evidence_records',[]))
    if prep.get('mapping'):
        with st.expander('录入真实表注/实验室说明，并核对其适用目标'):
            st.caption('手工录入原文片段；软件核对文件实际SHA，不能证明片段录入或科学解释本身正确。')
            evidence_kind=st.selectbox('说明类型',['report_note','laboratory_statement','data_dictionary'],
                format_func=lambda v:{'report_note':'原表注','laboratory_statement':'实验室说明','data_dictionary':'数据字典'}[v],key=prefix+'note_kind')
            same_file=st.checkbox('说明来自当前导入的原始Excel',value=False,key=prefix+'note_same')
            note_path='batch_source' if same_file else st.text_input('说明原件的完整文件路径',key=prefix+'note_path')
            excerpt=st.text_area('原文片段（按原样录入）',key=prefix+'note_excerpt')
            locator=st.text_input('原文位置（如Sheet1!A36或文档页码/条目）',key=prefix+'note_locator')
            columns=st.multiselect('这段说明实际适用的Excel列',list(range(1,snapshot['max_column']+1)),key=prefix+'note_columns')
            note_rows=st.multiselect('实际适用的样品行（需明确选择）',prep['mapping']['included_rows'],key=prefix+'note_rows')
            target_kind=st.selectbox('本次核对目标',['列来源性质','原始标记含义'],key=prefix+'note_target_kind')
            target_column=st.selectbox('核对输入列',[d['column_index'] for d in prep['input_declarations'] if d['column_role']=='input'],index=None,key=prefix+'note_target_column')
            nature=st.selectbox('核对后的来源性质',['unverified','measured','formula_derived'],format_func=lambda v:SOURCE_LABELS[v],key=prefix+'note_nature')
            trace_options={t['trace_id']:t for t in data['trace_records']}
            tid=st.selectbox('需要解释的原始格',list(trace_options),index=None,format_func=lambda v:trace_options[v]['cell_address']+' '+trace_options[v]['raw_text'],key=prefix+'note_trace')
            meanings={'missing':'未测/缺失','nd':'未检出','not_applicable':'不适用','invalid_result':'结果无效','detected_below_quantification':'检出但定量不足'}
            meaning=st.selectbox('原文支持的检测含义',list(meanings),index=None,format_func=lambda v:meanings[v],key=prefix+'note_meaning')
            note_mode=st.radio('此次解释状态',['provisional','user_confirmed'],format_func=lambda v:'临时推断，仍待核实' if v=='provisional' else '用户本次正式核对',key=prefix+'note_mode')
            note_basis=st.selectbox('此次解释依据',list(BASIS_LABELS),index=None,format_func=lambda v:BASIS_LABELS[v],key=prefix+'note_basis')
            note_reason=st.text_input('解释原因（至少5字）',key=prefix+'note_reason')
            target_ready=(target_column is not None) if target_kind=='列来源性质' else (tid is not None and meaning is not None)
            if st.button('保存本次依据和核对',key=prefix+'note_save',disabled=not(view.writes_allowed and note_path and excerpt.strip() and locator.strip() and columns and note_rows and target_ready and note_basis and len(note_reason.strip())>=5)):
                try:
                    info=service.get_evidence_source_info(batch_id,note_path)
                    evidence={'evidence_id':command(),'evidence_kind':evidence_kind,**info,
                        'applies_to':{'source_sha256':batch['source']['sha256'],'sheet':snapshot['sheet'],'columns':columns,'rows':note_rows},
                        'original_excerpt':excerpt,'source_locator':{'description':locator}}
                    payload=mapping_body(prep)
                    payload['evidence_records']=[evidence]
                    rr={'review_state':note_mode,'basis_type':note_basis,'reason':note_reason,
                        'evidence_refs':[{'evidence_id':evidence['evidence_id'],'source_sha256':info['source_sha256'],'source_locator':evidence['source_locator']}]}
                    if target_kind=='列来源性质':
                        payload['declarations']={str(target_column):{'source_nature_selection':nature}}
                        rr['target']={'axis':'source_nature','column':target_column}
                    else:
                        rr['target']={'axis':'marker','trace_id':tid}
                        rr['decision']=meaning
                    payload['reviews']=[rr]
                    perform(lambda:service.save_mapping_review(batch_id,payload,command_id=command(),expected_revision=view.revision_id))
                except ApplicationError as exc:
                    st.error(str(exc))
        with st.expander('逐个确认重复样品来源（不删除原格）'):
            duplicates={d['event_id']:d for d in data['duplicate_events']}
            event_id=st.selectbox('重复事件',list(duplicates),index=None,
                format_func=lambda v:duplicates[v]['sample_id']+' '+duplicates[v]['ion']+' '+','.join(duplicates[v]['cells']),key=prefix+'dup_event')
            choices=['不参与计算',*(duplicates[event_id]['trace_ids'] if event_id else [])]
            choice=st.selectbox('明确选择来源，或明确不参与',choices,index=None,key=prefix+'dup_choice')
            basis=st.selectbox('重复核对依据',list(BASIS_LABELS),index=None,format_func=lambda v:BASIS_LABELS[v],key=prefix+'dup_basis')
            reason=st.text_input('重复核对原因（至少5字）',key=prefix+'dup_reason')
            if st.button('提交此重复事件的真实确认',key=prefix+'dup_save',disabled=not(view.writes_allowed and event_id and choice and basis and len(reason.strip())>=5)):
                payload=[{'event_id':event_id,'selected_trace_id':None if choice=='不参与计算' else choice,
                    'review':{'review_state':'user_confirmed','basis_type':basis,'reason':reason,'evidence_refs':[]}}]
                perform(lambda:service.confirm_duplicates(batch_id,payload,command_id=command(),expected_revision=view.revision_id))
        with st.expander('已取得真实检出限时，逐个ND记录填写界限依据'):
            candidates={t['trace_id']:t for t in data['trace_records'] if t['marker_type'] in ('nd_en','nd_zh') or
                prep.get('interpretations',{}).get(t['trace_id'],{}).get('meaning')=='nd'}
            limit_tid=st.selectbox('ND原始格',list(candidates),index=None,format_func=lambda v:candidates[v]['cell_address']+' '+candidates[v]['sample_id'],key=prefix+'limit_trace')
            limit=st.number_input('实际报告界限（有限正数，不能推测）',min_value=0.0,value=0.0,key=prefix+'limit_value')
            limit_unit=st.selectbox('该界限的实际单位',service.get_preparation_options()['units'],index=None,key=prefix+'limit_unit')
            limit_type=st.selectbox('报告界限类型',['MDL','LOD','LOQ','MQL','RL','unknown'],index=None,key=prefix+'limit_type')
            refs=st.multiselect('适用依据（先在上方录入真实原文）',[e['evidence_id'] for e in prep['evidence_records']],key=prefix+'limit_refs')
            basis=st.selectbox('界限核对依据',list(BASIS_LABELS),index=None,format_func=lambda v:BASIS_LABELS[v],key=prefix+'limit_basis')
            reason=st.text_input('界限核对原因（至少5字）',key=prefix+'limit_reason')
            limit_method=st.selectbox('本批明确采用的BDL方法',[1,2],index=None,key=prefix+'limit_method')
            if st.button('正式核对该界限并执行清洗',key=prefix+'limit_save',disabled=not(view.writes_allowed and limit_tid and limit>0 and limit_unit and limit_type and refs and basis and len(reason.strip())>=5 and limit_method is not None)):
                payload={'method':limit_method,'limits':{limit_tid:{'value':limit,'unit':limit_unit,'limit_type':limit_type,
                    'review_state':'user_confirmed','basis_type':basis,'reason':reason,'evidence_refs':refs_for(prep,refs)}}}
                perform(lambda:service.run_cleaning(batch_id,payload,command_id=command(),expected_revision=view.revision_id))
