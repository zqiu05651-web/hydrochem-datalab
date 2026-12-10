"""Thin batch3 UI. UI submits choices; service owns all scientific authority."""
from uuid import uuid4
import json
import pandas as pd
import streamlit as st
from application.calculation_service import CalculationService


def command():
    return str(uuid4())


def perform(call):
    try:
        result = call()
        st.session_state['b3_notice'] = ('warning', '计算已阻断，未生成成功结果；请查看原因。') if result.outcome == 'blocked' else (
            'success', '已复用已保存结果，审计未重复。' if result.reused else '当前操作已保存；其他步骤仍按各自门禁核对。')
        st.rerun()
    except Exception as exc:
        st.error(f'操作未完成：{exc}')


st.info('请在本版本新建项目重导入。独立测试项目的确认不代表用户正式确认；QC、诊断及绘图尚未接入。')
with st.sidebar:
    actor = st.text_input('实际操作者', key='b3_actor')
    path = st.text_input('本机项目目录（源码之外）', key='b3_path')
    a, b = st.columns(2)
    if a.button('新建项目', key='b3_create', disabled=not(actor.strip() and path.strip())):
        try:
            CalculationService.create_project(path, actor=actor, command_id=command())
            st.session_state['b3_active'] = path
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
    if b.button('打开项目', key='b3_open', disabled=not(actor.strip() and path.strip())):
        st.session_state['b3_active'] = path
        st.rerun()
if 'b3_active' not in st.session_state or not actor.strip():
    st.info('先新建或打开本版本项目；页面刷新不创建项目或自动确认。')
    st.stop()
service = CalculationService.open_project(st.session_state['b3_active'], actor=actor)
view = service.get_project_view()
if not view.writes_allowed:
    st.error('项目已锁写：'+'；'.join(view.blockers))
if view.state is None:
    st.stop()
if 'b3_notice' in st.session_state:
    level, notice = st.session_state.pop('b3_notice')
    if level == 'warning':
        st.warning(notice)
    else:
        st.success(notice)
with st.expander('导入与人工映射', expanded=not view.state['batches']):
    source = st.text_input('原始Excel完整路径', key='b3_source')
    if st.button('登记原件副本', disabled=not view.writes_allowed or not source):
        perform(lambda: service.register_source(source, command_id=command(), expected_revision=view.revision_id))
if not view.state['batches']:
    st.info('请先导入Excel；原始文件不会被覆盖。')
    st.stop()
bid = st.selectbox('当前批次', list(view.state['batches']), key='b3_batch')
batch = view.state['batches'][bid]
prefix = 'b3:'+bid+':'+view.revision_id+':'
prep = batch.get('preparation', {})
steps = prep.get('steps', {})
analysis_view = service.get_analysis_view(bid)
analysis = analysis_view['analysis']
st.caption('版本：'+str(view.revision_id))
st.write('导入 → 结构与声明 → 追溯 '+steps.get('traces', '未开始')+' → 清洗 '+steps.get('cleaning', '未开始')+' → 配对/正式CBE')
if any(a['status'] == 'invalidated' for a in analysis['artifacts'].values()):
    st.warning('上游输入或确认已变化，本批相关结果已失效；请明确重新执行，不沿用旧结果。')
tabs = st.tabs(['输入准备', '公式与配对', '计算与解释'])
with tabs[0]:
    sheets = service.list_source_sheets(bid)
    sheet = st.selectbox('工作表', sheets, key=prefix+'sheet')
    if st.button('解析工作表', disabled=not view.writes_allowed):
        perform(lambda: service.parse_source(bid, sheet, command_id=command(), expected_revision=view.revision_id))
    if 'import_parse' in batch:
        snap = batch['import_parse']['snapshot']
        saved = prep.get('mapping') or {}
        settings = saved.get('settings', {})
        st.caption('纵向等版面请先手动指定表头、数据范围和样品列；仍无法解释时请在新副本整理为每行一个样品，保留原件。')
        c1,c2,c3,c4 = st.columns(4)
        header = c1.number_input('表头行',1,snap['max_row'],settings.get('header_row',1),key=prefix+'header')
        start = c2.number_input('数据起始行',1,snap['max_row'],settings.get('data_start_row',min(2,snap['max_row'])),key=prefix+'start')
        end = c3.number_input('数据结束行',1,snap['max_row'],settings.get('data_end_row',snap['max_row']),key=prefix+'end')
        sample = c4.selectbox('样品列',range(1,snap['max_column']+1),index=(settings['sample_column']-1) if settings.get('sample_column') else None,key=prefix+'sample')
        cols = st.columns(2)
        unit_row = cols[0].selectbox('单位行（无则留空）',range(1,snap['max_row']+1),index=None if not settings.get('unit_row') else settings['unit_row']-1,key=prefix+'unitrow')
        acknowledge = cols[1].checkbox('已核对并保留所有排除行记录',key=prefix+'exclude')
        if sample:
            settings = {'header_row':header,'data_start_row':start,'data_end_row':end,'sample_column':sample,'unit_row':unit_row}
            try:
                proposal = service.preview_mapping(bid,settings)
            except Exception as exc:
                st.error(f'映射范围尚不可用，请核对表头、起止行和样品列：{exc}')
                st.stop()
            fields, declarations = {str(sample): None}, {}
            existing = {d['column_index']:d for d in prep.get('input_declarations',[])}
            options = list(service.get_preparation_options()['fields'])
            st.caption('原始文本只读保留；参考列不参与计算。指标、单位、来源必须分别明确；公式缓存不能标为实测。')
            for column in range(1,snap['max_column']+1):
                if column == sample:
                    continue
                old = existing.get(column,{})
                with st.expander(f"第{column}列 · {snap['cells'][header-1][column-1]['raw_text']}"):
                    suggested = old.get('metric_selection',proposal['column_fields'].get(str(column)))
                    fields[str(column)] = st.selectbox('指标（留空作参考）',options,index=options.index(suggested) if suggested in options else None,key=prefix+f'metric{column}')
                    units = ['mg/L','mmol/L','meq/L']
                    unit = st.selectbox('原单位（未知可暂留空）',units,index=units.index(old['unit_selection']) if old.get('unit_selection') in units else None,key=prefix+f'unit{column}')
                    natures = ['unverified','measured','formula_derived']
                    nature = st.selectbox('来源性质',natures,index=natures.index(old.get('source_nature_selection','unverified')),key=prefix+f'nature{column}')
                    if fields[str(column)]:
                        declarations[str(column)] = {'unit_selection':unit,'source_nature_selection':nature}
            conflict_selections = {}
            for group in proposal['conflicts']:
                choice = st.selectbox('冲突 '+group['field']+'：逐组选择输入列（0=全部参考）',[0,*group['columns']],index=None,key=prefix+'conflict'+group['field'])
                if choice is not None:
                    conflict_selections[group['field']] = choice
            extra_excluded = st.multiselect('额外排除的样品候选行（保留原文）',proposal['included_rows'],default=saved.get('extra_excluded_rows',[]),key=prefix+'extra_excluded')
            reason = st.text_input('核对原因（至少5字）',key=prefix+'reason')
            basis = st.selectbox('依据类型',list(service.get_preparation_options()['basis_types']),index=None,key=prefix+'basis')
            formal = st.checkbox('逐项核对无误，作为本项目正式确认',key=prefix+'formal')
            if st.button('保存输入声明',disabled=not view.writes_allowed or len(reason.strip())<5 or basis is None):
                rr = {'review_state':'user_confirmed' if formal else 'provisional','basis_type':basis,'reason':reason,'evidence_refs':[]}
                reviews = [{'target':{'axis':'structure'},**rr}]
                for c,d in declarations.items():
                    for axis in ('metric','unit','source_nature'):
                        reviews.append({'target':{'axis':axis,'column':int(c)},**rr})
                body = {'settings':settings,'column_fields':fields,'conflict_selections':conflict_selections,'extra_excluded_rows':extra_excluded,
                    'exclusions_acknowledged':acknowledge,'declarations':declarations,'reviews':reviews}
                perform(lambda:service.save_mapping_review(bid,body,command_id=command(),expected_revision=view.revision_id))
        if st.button('建立当前追溯',disabled=not view.writes_allowed):
            perform(lambda:service.build_trace_artifact(bid,command_id=command(),expected_revision=view.revision_id))
        method = st.selectbox('BDL方法（含ND时禁止0；未知文字界限保持空值）',[0,1,2],index=None,key=prefix+'bdl')
        if st.button('按已确认声明清洗',disabled=not view.writes_allowed or method is None):
            perform(lambda:service.run_cleaning(bid,{'method':method},command_id=command(),expected_revision=view.revision_id))
        if prep.get('mapping',{}).get('excluded_rows'):
            st.write('排除行（原文保留）：')
            st.json(prep['mapping']['excluded_rows'])
        if prep.get('artifacts',{}).get('traces',{}).get('status') == 'completed':
            prepared = service.get_preparation_view(bid)
            left,right = st.columns([3,2])
            with left:
                st.caption('图例：白色=原始值；浅蓝=公式派生；浅橙=BDL替代。原文与分析值分列保留，单位独立。')
                rows = [r for r in prepared['records'] if r['is_current']]
                if prepared['records'] and not rows:
                    st.warning('清洗输入已失效，当前不显示旧分析数值；请按当前声明重新清洗。')
                if rows:
                    frame = pd.DataFrame([{k:r[k] for k in ('sample_id','ion','raw_text','analysis_value','effective_unit','value_type','trace_id')} for r in rows])
                    def colors(row):
                        color = '#FFF4DF' if row['value_type']=='BDL_replacement' else '#EAF2FC' if row['value_type']=='formula_derived' else '#FFFFFF'
                        return ['background-color:'+color]*len(row)
                    st.dataframe(frame.style.apply(colors,axis=1),hide_index=True)
            with right:
                traces = prepared['trace_records']
                if traces:
                    tid = st.selectbox('追溯：选择原单元格', [t['trace_id'] for t in traces],key=prefix+'trace')
                    st.json(service.get_preparation_cell_details(bid,tid,revision_id=view.revision_id))
        elif prep.get('artifacts',{}).get('traces'):
            st.warning('追溯与清洗输入已失效，请重新建立追溯并清洗；旧对象保留在历史版本中。')
with tabs[1]:
    if prep.get('mapping'):
        with st.expander('登记来源依据并确认一个来源列'):
            st.caption('选择实际文件及覆盖范围。依据不足时保留待确认；登记依据后需重新建立追溯/清洗。')
            input_columns = [d['column_index'] for d in prep['input_declarations'] if d['column_role']=='input']
            ev_col = st.selectbox('依据对应来源列',input_columns,index=None,key=prefix+'ev_col')
            ev_file = st.text_input('依据文件完整路径（原Excel可填 batch_source）',key=prefix+'ev_file')
            excerpt = st.text_area('原文片段及来源链说明',key=prefix+'ev_excerpt')
            ev_reason = st.text_input('来源核对原因（至少5字）',key=prefix+'ev_reason')
            ev_nature = st.selectbox('该列实际来源',['measured','formula_derived'],index=None,key=prefix+'ev_nature')
            if st.button('保存该列依据与正式来源确认',disabled=not view.writes_allowed or ev_col is None or not ev_file or not excerpt.strip() or len(ev_reason.strip())<5 or ev_nature is None):
                try:
                    info = service.get_evidence_source_info(bid,ev_file)
                    e = {'evidence_id':command(),'evidence_kind':'laboratory_statement',**info,
                        'applies_to':{'source_sha256':batch['source']['sha256'],'sheet':batch['import_parse']['snapshot']['sheet'],
                                      'columns':[ev_col],'rows':prep['mapping']['included_rows']},
                        'original_excerpt':excerpt,'source_locator':{'description':excerpt}}
                    ref = {k:e[k] for k in ('evidence_id','source_sha256','source_locator')}
                    body = {k:prep['mapping'][k] for k in ('settings','column_fields','conflict_selections','extra_excluded_rows','exclusions_acknowledged')}
                    body.update(declarations={str(ev_col):{'source_nature_selection':ev_nature}},evidence_records=[e],
                        reviews=[{'target':{'axis':'source_nature','column':ev_col},'review_state':'user_confirmed',
                                  'basis_type':'laboratory_statement','reason':ev_reason,'evidence_refs':[ref]}])
                    perform(lambda:service.save_mapping_review(bid,body,command_id=command(),expected_revision=view.revision_id))
                except Exception as exc:
                    st.error(str(exc))
    peers = st.multiselect('同一原件的其他工作表批次',[b for b in view.state['batches'] if b!=bid],key=prefix+'peers')
    tolerance = st.number_input('配对比例容差',min_value=0.0,value=.01,key=prefix+'tolerance')
    if st.button('执行配对兼容核对',disabled=not view.writes_allowed):
        perform(lambda:service.run_pairing(bid,{'peer_batch_ids':peers,'tolerance':tolerance},command_id=command(),expected_revision=view.revision_id))
    st.caption('配对问题与来源汇总分别确认；单个配对确认不会解除整列来源问题。')
    pair_id = analysis['current'].get('pairing')
    targets = []
    if pair_id:
        pair = analysis['artifacts'][pair_id]
        st.write('配对状态：'+pair['status'])
        for link in pair['links']:
            targets.append(('pair',link['event_id'],link['issue_id']))
        st.json(pair['links'])
    else:
        st.info('尚无配对对象；原始分支不需要伪造配对成功。')
    for issue in analysis_view['source_issues']:
        if not issue['resolved']:
            st.warning(issue['error_type']+'：'+issue['message'])
            if issue['error_type'] in ('FORMULA_SOURCE_PENDING','FORMULA_DERIVED'):
                targets.append(('source',issue['event_id'],issue['message']))
    if targets:
        target = st.selectbox('只确认一个具体问题',targets,index=None,format_func=lambda x:x[2],key=prefix+'issue')
        selected_refs = st.multiselect('选择已登记的实际依据（跨表须覆盖双方）',analysis_view['evidence_options'],format_func=lambda e:e['evidence_id'],key=prefix+'refs')
        confirm_reason = st.text_input('该问题的确认原因（至少5字）',key=prefix+'confirm_reason')
        explicit = st.checkbox('已核对所选问题全部来源，本次为正式确认',key=prefix+'explicit')
        if st.button('提交此项确认',disabled=not view.writes_allowed or target is None or not selected_refs or len(confirm_reason.strip())<5 or not explicit):
            rr = {'review_state':'user_confirmed','basis_type':'user_formal_review','reason':confirm_reason,'evidence_refs':selected_refs}
            if target[0]=='pair':
                perform(lambda:service.confirm_pairing_issue(bid,{'generation_id':pair['link_context']['generation_id'],'event_id':target[1]},rr,command_id=command(),expected_revision=view.revision_id))
            else:
                perform(lambda:service.confirm_analysis_issue(bid,target[1],rr,command_id=command(),expected_revision=view.revision_id))
with tabs[2]:
    branch = st.selectbox('计算分支',['raw','corrected'],key=prefix+'branch')
    preview = service.preview_calculation_inputs(bid,branch,expected_revision=view.revision_id)
    if not preview['ready']:
        st.warning('待确认/阻断：'+'；'.join(preview['reasons']))
    else:
        st.info('输入预检可用；正式执行仍通过完整门禁。')
    c1,c2 = st.columns(2)
    passed = c1.number_input('合格上限（%）',min_value=0.0,value=5.0,key=prefix+'pass')
    warned = c2.number_input('警告上限（%）',min_value=0.0,value=10.0,key=prefix+'warn')
    if st.button('执行正式CBE',key='b3_compute',disabled=not view.writes_allowed or not preview['ready']):
        perform(lambda:service.run_cbe_verified(bid,{'branch':branch,'thresholds':{'pass_limit_pct':passed,'warn_limit_pct':warned}},command_id=command(),expected_revision=view.revision_id))
    cid = analysis.get('current',{}).get('cbe')
    if cid:
        result = analysis['artifacts'][cid]
        st.write('当前结果状态：'+result['status'])
        if result['outcome']=='blocked':
            st.error('；'.join(result['reasons']))
        elif result['status']=='completed':
            st.dataframe(analysis_view['result_rows'],hide_index=True)
            samples = sorted({p['sample_id'] for p in result['provenance']})
            sample_id = st.selectbox('查看样品解释',samples,key=prefix+'explain')
            st.json(service.get_cbe_explanation(bid,cid,sample_id,revision_id=view.revision_id))
    st.caption('图例：原始记录、公式派生、BDL替代各保留来源标签；本批没有人工数值覆盖。QC/诊断/绘图未接入。')
