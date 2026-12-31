"""Explicit batch 2 commands. UI never supplies authoritative reports or gates."""
import copy
import math
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4
from core.constants import IONS
from core.reporting_basis import (REPORTING_BASES, allowed_bases,
                                  basis_options_text, resolve_declaration_basis)
from core.duplicate_utils import DuplicateEventResolution, duplicate_event_id, resolve_duplicate_events
from detection_report import DetectionReport, ConfirmationItem
from io_excel import read_workbook
from trace import build_traces
from core.cleaning import detect_bdl
from . import storage, preparation_workflow as workflow
from .service import ProjectService
from .repository import software_identity
from .repository_batch2 import Batch2Repository
from .models import CommandResult, SCHEMA_VERSION, PENDING_STEPS
from .errors import ValidationError, StaleRevisionError
from .preparation_models import VERSION, SCHEMA, AXES, BASES, POLICY, now
from .confirmation_policy import fingerprint, validate_review, check_evidence, formal
from .preparation_codecs import pack_traces, load_traces, pack_cleaning, load_cleaning, pack_report, load_report
from .cleaning_policy import apply_cleaning_policy, validate_cleaning_policy

def _corrected_table(table,corrections):
    """Transient cleaning input with active Batch6 corrections applied.

    The stored trace artifact is never rewritten: it stays the source-fidelity
    record. Only the in-memory copy handed to the cleaning policy carries the
    corrected cell (numeric text/value, formula dropped), so every downstream
    record is derived from the corrected value while the original cell remains
    provable from the artifact, prep['corrections'] and the audit trail.
    """
    if not corrections:
        return table
    records=[]
    for trace in table.records:
        correction=corrections.get(trace.trace_id)
        if correction is None:
            records.append(trace)
            continue
        value=correction['corrected_value']
        records.append(replace(trace,raw_text=repr(float(value)),parsed_value=float(value),
            parse_status='ok',formula=None,cached_value=None))
    return replace(table,records=tuple(records))

class PreparationService(ProjectService):
    def __init__(self,path,*,actor):
        self.repository=Batch2Repository(path,actor)

    @classmethod
    def create_project(cls,path,*,actor,command_id):
        storage.uuid_text(command_id)
        service=cls(path,actor=actor)
        root=service.repository.root
        if root.exists() and any(root.iterdir()):
            raise ValidationError('新项目目录必须为空；旧0.2.1项目请保留并重新导入新项目')
        root.mkdir(parents=True,exist_ok=True)
        with service.repository.lock():
            if any(p.name!='.write.lock' for p in root.iterdir()):
                raise ValidationError('目录已被另一个创建操作使用')
            for name in ('intents','revisions','audit'):
                (root/name).mkdir()
            project=dict(schema_version=SCHEMA_VERSION,project_id=str(uuid4()),audit_run_id=str(uuid4()),
                software_version=VERSION,software_identity=software_identity(),created_by=actor.strip())
            try:
                storage.write_new_json(root/'project.json',project)
            except Exception as exc:
                raise service.repository._block('project_metadata',exc) from exc
            service.repository.publish(project=project,command_id=command_id,
                fingerprint=fingerprint({'operation':'create_batch2_project'}),batch_id=None,
                object_id=project['project_id'],started_type='run_started',terminal_type='project_created',
                initial=True,expected_revision=None,build_state=lambda state,directory,batch:{
                    'batches':{},'steps':{s:'not_implemented' for s in PENDING_STEPS}})
        return service

    @staticmethod
    def get_preparation_options():
        return {'basis_types':BASES,'units':('mg/L','mmol/L','meq/L'),
                'source_natures':('measured','formula_derived','unverified'),
                # B2: reporting_bases 是报告基准（以离子/元素N/CaCO3/滴定碱度计），
                # 与 basis_types（核实依据类型）是两回事，不得混用。
                'reporting_bases':REPORTING_BASES,
                'fields':tuple(IONS)+('TDS','pH','EC','TEMP'),'version':VERSION}

    def preview_preparation(self,batch_id,body):
        _,batch=self._batch(batch_id)
        if 'import_parse' not in batch:
            raise ValidationError('请先解析工作表')
        snapshot=batch['import_parse']['snapshot']
        mapping=workflow.mapping_candidate(snapshot,body)
        declarations=workflow.declaration_defaults(snapshot,mapping,batch['import_parse']['fingerprint'],
                                                 batch.get('preparation',{}))
        return {'mapping':mapping,'declarations':declarations}

    def _evidence(self,batch,prep,submitted):
        records=copy.deepcopy(prep['evidence_records'])
        if not isinstance(submitted,list):
            raise ValidationError('表注证据必须为列表')
        allowed={'evidence_id','evidence_kind','source_file','source_sha256','applies_to','original_excerpt','source_locator'}
        for data in submitted:
            if not isinstance(data,dict) or set(data)!=allowed:
                raise ValidationError('表注证据缺少字段或含未知字段')
            if any(e['evidence_id']==data['evidence_id'] for e in records):
                if any(all(e.get(k)==data[k] for k in data) for e in records):
                    continue
                raise ValidationError('不得覆盖既有证据；请建立新证据ID')
            storage.uuid_text(data['evidence_id'])
            if data['evidence_kind'] not in ('report_note','laboratory_statement','data_dictionary'):
                raise ValidationError('未知依据类型')
            if not isinstance(data['original_excerpt'],str) or not data['original_excerpt'].strip() or not data['source_locator']:
                raise ValidationError('需保留原文片段和明确定位')
            source=storage.relative_file(self.repository.root,batch['source']['path']) if data['source_file']=='batch_source' else Path(data['source_file']).resolve()
            if not source.is_file() or storage.file_sha256(source)!=data['source_sha256'].lower():
                raise ValidationError('证据来源不存在或实际SHA不符')
            scope=data['applies_to']
            snap=batch['import_parse']['snapshot']
            if (not isinstance(scope,dict) or set(scope)-{'source_sha256','sheet','columns','rows'}
                    or scope.get('source_sha256')!=batch['source']['sha256'] or scope.get('sheet')!=snap['sheet']
                    or not isinstance(scope.get('columns'),list) or not scope['columns']
                    or any(type(c) is not int or not 1<=c<=snap['max_column'] for c in scope['columns'])
                    or ('rows' in scope and (not isinstance(scope['rows'],list) or any(type(r) is not int or not 1<=r<=snap['max_row'] for r in scope['rows'])))):
                raise ValidationError('证据目标文件/sheet/列行范围不符')
            records.append({**copy.deepcopy(data),'recorded_by':self.repository.actor,'recorded_at':now()})
        return records

    def _check_refs(self,refs,prep,batch,columns,rows):
        found=check_evidence(refs,prep['evidence_records'],source_sha=batch['source']['sha256'],
            sheet=batch['import_parse']['snapshot']['sheet'],columns=columns,rows=rows)
        # Do not accept a handwritten SHA as proof; recheck actual source at confirmation time.
        for e in found:
            path=storage.relative_file(self.repository.root,batch['source']['path']) if e['source_file']=='batch_source' else Path(e['source_file']).resolve()
            if not path.is_file() or storage.file_sha256(path)!=e['source_sha256'].lower():
                raise ValidationError('当前证据原件不可核对或SHA变化')
        return found

    def get_evidence_source_info(self,batch_id,source_file):
        """Read-only identity lookup for a user-selected evidence original."""
        _,batch=self._batch(batch_id)
        path=storage.relative_file(self.repository.root,batch['source']['path']) if source_file=='batch_source' else Path(source_file).resolve()
        if not path.is_file():
            raise ValidationError('证据原件不存在；请选择实际文件')
        return {'source_file':source_file,'source_sha256':storage.file_sha256(path)}

    def _commit(self,batch_id,view,*,command_id,expected_revision,operation,payload,prep,
                start,end,kind,participants,details=None,audit_candidate=None,build_prep=None):
        storage.uuid_text(command_id)
        batch=view.state['batches'][batch_id]
        fp=fingerprint({'operation':operation,'project':view.project_id,'batch':batch_id,
            'parse':batch['import_parse']['fingerprint'],'input':payload,'actor':self.repository.actor,
            'software':software_identity()})
        old_path=self.repository.root/'intents'/(command_id+'.json')
        if old_path.exists():
            if storage.read_json(old_path)['fingerprint']!=fp:
                raise ValidationError('同一command_id不得用于不同输入')
        else:
            if expected_revision!=view.revision_id:
                raise StaleRevisionError('页面版本已变化，请重新读取后提交')
            prior=batch.get('preparation',{}).get('commands',{}).get(operation)
            if prior and prior['fingerprint']==fp:
                return CommandResult(view.revision_id,prior['command_id'],prior['object_id'],
                                     (prior['terminal_event_id'],),reused=True)
        object_id=str(uuid4())
        def build(state,directory,actual):
            if build_prep:
                build_prep(prep)
            intent=storage.read_json(self.repository.root/'intents'/(command_id+'.json'))
            prep['commands'][operation]={'fingerprint':fp,'command_id':command_id,'object_id':object_id,
                'terminal_event_id':intent['terminal_event_id']}
            state['batches'][actual]['preparation']=copy.deepcopy(prep)
            return state
        return self.repository.publish(project=storage.read_json(self.repository.root/'project.json'),
            command_id=command_id,fingerprint=fp,batch_id=batch_id,object_id=object_id,
            started_type=start,terminal_type=end,expected_revision=expected_revision,
            sample_ids=participants,object_type=kind,build_state=build,audit_candidate=audit_candidate,
            audit_details={'scope':operation,**(details or {})})

    def save_mapping_review(self,batch_id,review,*,command_id,expected_revision):
        allowed={'settings','column_fields','conflict_selections','extra_excluded_rows','exclusions_acknowledged',
                 'declarations','reviews','evidence_records'}
        if not isinstance(review,dict) or set(review)-allowed:
            raise ValidationError('输入声明提交含未知字段')
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            if 'import_parse' not in batch:
                raise ValidationError('请先解析工作表')
            snap=batch['import_parse']['snapshot']
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            mapping=workflow.mapping_candidate(snap,review)
            declarations=workflow.declaration_defaults(snap,mapping,batch['import_parse']['fingerprint'],prep)
            edits=review.get('declarations',{})
            if not isinstance(edits,dict) or set(edits)-{str(d['column_index']) for d in declarations}:
                raise ValidationError('声明列不存在')
            for d in declarations:
                edit=edits.get(str(d['column_index']),{})
                if not isinstance(edit,dict) or set(edit)-{'unit_selection','source_nature_selection','reporting_basis_selection','reporting_basis_override_reason'}:
                    raise ValidationError('本版仅列级单位/来源/报告基准；指标请在逐列映射中指定')
                for key,value in edit.items():
                    if key=='reporting_basis_override_reason':
                        # R02 冲突理由逐列入口：理由变更使基准轴须重新正式核对。
                        if value is not None and not isinstance(value,str):
                            raise ValidationError('报告基准冲突覆盖理由必须是文本')
                        value=(value or '').strip() or None
                        if d.get(key)!=value:
                            d['axis_reviews'].pop('reporting_basis',None)
                        d[key]=value
                        continue
                    axis={'unit_selection':'unit','source_nature_selection':'source_nature',
                          'reporting_basis_selection':'reporting_basis'}[key]
                    if d[key]!=value:
                        d['axis_reviews'].pop(axis,None)
                        if key=='reporting_basis_selection':
                            # 改基准后旧冲突理由失效，须按新声明重新填写。
                            d['reporting_basis_override_reason']=None
                    d[key]=value
                metric=d['metric_selection']
                allowed_units=('mg/L',) if metric=='TDS' else ('µS/cm','mS/cm') if metric=='EC' else ('°C',) if metric=='TEMP' else ('无量纲',) if metric=='pH' else ('mg/L','mmol/L','meq/L')
                if d['unit_selection'] is not None and d['unit_selection'] not in allowed_units:
                    raise ValidationError('列单位不适用当前指标；混单位请整理新副本并重导入')
                if d['source_nature_selection'] not in ('measured','formula_derived','unverified'):
                    raise ValidationError('未知来源性质')
                basis_selection=d.get('reporting_basis_selection')
                if basis_selection is not None:
                    if metric not in IONS:
                        raise ValidationError('非离子指标不声明报告基准')
                    if basis_selection not in allowed_bases(metric):
                        raise ValidationError(
                            f"{d['column_letter']}列 {metric} 报告基准 {basis_selection!r} "
                            f"与该离子冲突；可选 {basis_options_text(metric)}")
                override_reason=d.get('reporting_basis_override_reason')
                if override_reason:
                    if basis_selection is None:
                        raise ValidationError(
                            f"{d['column_letter']}列未声明报告基准，冲突覆盖理由无所指；"
                            '请先声明基准')
                    probe=dict(d)
                    probe['reporting_basis_override_reason']=None
                    resolved=resolve_declaration_basis(
                        probe,[],effective_basis=basis_selection)
                    if not resolved['basis_conflict']:
                        raise ValidationError(
                            f"{d['column_letter']}列表头证据与声明基准无冲突，"
                            '不得登记冲突覆盖理由')
            prep['evidence_records']=self._evidence(batch,prep,review.get('evidence_records',[]))
            submitted=review.get('reviews',[])
            if not isinstance(submitted,list) or not submitted:
                raise ValidationError('保存草稿或确认都需结构化核对记录')
            modes={r.get('review_state') for r in submitted}
            if len(modes)!=1:
                raise ValidationError('同一次命令只能保存草稿或提交正式确认')
            new_reviews=[]
            targets=set()
            review_participants=set()
            review_rows=set()
            for item in submitted:
                if not isinstance(item,dict) or set(item)-{'target','review_state','basis_type','reason','evidence_refs','decision'}:
                    raise ValidationError('核对提交含未知字段')
                target=item.get('target',{})
                axis=target.get('axis')
                identity=(axis,target.get('column'))
                if identity in targets:
                    raise ValidationError('同一目标不能重复提交')
                targets.add(identity)
                control={k:v for k,v in item.items() if k not in ('target','decision')}
                if axis=='structure':
                    review_participants.update(mapping['sample_ids'])
                    review_rows.update(mapping['included_rows'])
                    decision={k:mapping[k] for k in ('effective_columns','included_rows','excluded_rows')}
                    ref=workflow.structure_target(snap,mapping,batch['import_parse']['fingerprint'])
                    rr=validate_review(control,target=ref,decision=decision,actor=self.repository.actor,
                        prior=prep.get('structure_review_id'))
                    if rr.review_state=='user_confirmed' and (mapping['blockers'] or not mapping['exclusions_acknowledged']):
                        raise ValidationError('正式结构核对需解决冲突并明确确认排除行')
                    prep['structure_review_id']=rr.review_id
                elif axis in AXES:
                    review_participants.update(mapping['sample_ids'])
                    review_rows.update(mapping['included_rows'])
                    d=next((d for d in declarations if d['column_index']==target.get('column')),None)
                    if d is None or d['column_role']!='input':
                        raise ValidationError('确认目标必须是实际选中输入列')
                    value=workflow.axis_value(d,axis)
                    rr=validate_review(control,target=workflow.axis_target(d,axis),decision=value,
                        actor=self.repository.actor,prior=d['axis_reviews'].get(axis))
                    if rr.review_state=='user_confirmed':
                        if value is None or (axis=='source_nature' and value=='unverified'):
                            raise ValidationError('待确认/未核实不能提交为正式声明')
                        refs=self._check_refs(list(rr.evidence_refs),prep,batch,[d['column_index']],d['row_scope'])
                        if axis=='source_nature':
                            if value=='measured' and d['source_observations']['formula_rows']:
                                raise ValidationError('已知公式不能声明为原始实测')
                            if value=='formula_derived' and not refs:
                                raise ValidationError('公式只证明派生观察；整列派生需覆盖来源链的实际依据')
                    d['axis_reviews'][axis]=rr.review_id
                elif axis=='marker':
                    table=self._traces(prep)
                    trace=next((t for t in table.records if t.trace_id==target.get('trace_id')),None)
                    meaning=item.get('decision')
                    if trace is None or trace.formula is not None or meaning not in (
                            'missing','nd','not_applicable','invalid_result','detected_below_quantification'):
                        raise ValidationError('标记解释需精确定位实际非公式格及明确语义')
                    review_participants.add(trace.sample_id)
                    review_rows.add(trace.excel_row)
                    token=detect_bdl(trace.raw_text).token_type
                    if token not in ('dash','less_than','nd_en','nd_zh') and meaning!='invalid_result':
                        raise ValidationError('当前原始标记不在本批解释白名单')
                    allowed_meanings={'missing','nd','not_applicable','invalid_result','detected_below_quantification'} if token=='dash' else (
                        {'nd','detected_below_quantification','invalid_result'} if token=='less_than' else {'nd','invalid_result'})
                    if meaning not in allowed_meanings:
                        raise ValidationError('此解释不适用于原始标记；不得静默合并缺失与ND')
                    rr=validate_review(control,target={'axis':'marker','trace_id':trace.trace_id,
                        'source_sha256':batch['source']['sha256'],'parse_fingerprint':batch['import_parse']['fingerprint']},
                        decision=meaning,actor=self.repository.actor)
                    prep.setdefault('interpretations',{}).pop(trace.trace_id,None)
                    if rr.review_state=='user_confirmed':
                        if not rr.evidence_refs:
                            raise ValidationError('标记解释必须引用原表注/实验室说明')
                        self._check_refs(list(rr.evidence_refs),prep,batch,[trace.excel_column],[trace.excel_row])
                        prep['interpretations'][trace.trace_id]={'meaning':meaning,'review_id':rr.review_id,
                            'evidence_refs':list(rr.evidence_refs)}
                else:
                    raise ValidationError('未知确认目标；不能用万能确认解除问题')
                if axis=='structure' and rr.evidence_refs:
                    self._check_refs(list(rr.evidence_refs),prep,batch,
                        list(mapping['effective_columns'].values()),mapping['included_rows'])
                new_reviews.append(asdict(rr))
            prior_mapping=prep.get('mapping')
            old_semantics=workflow.semantic_declarations(prep['input_declarations'])
            prep['mapping']=mapping
            prep['mapping_valid']=True
            prep['input_declarations']=declarations
            prep['source_capabilities']={'formulas_available':snap['formulas_available'],'merges_available':snap['merges_available']}
            prep['review_records'].extend(new_reviews)
            # Exact re-submission is caught by _commit; real changes invalidate the batch.
            structure_changed=not prior_mapping or any(prior_mapping.get(k)!=mapping.get(k) for k in
                ('settings','effective_columns','included_rows','excluded_rows'))
            invalidate_needed=old_semantics!=workflow.semantic_declarations(declarations) or bool(new_reviews)
            if invalidate_needed:
                workflow.invalidate(prep,'输入声明/核对变化；整批依赖结果失效',traces=structure_changed)
            is_formal=next(iter(modes))=='user_confirmed'
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='mapping_review',payload=review,prep=prep,
                start='manual_confirmation_started' if is_formal else 'layout_mapping_started',
                end='manual_confirmation_recorded' if is_formal else 'layout_mapping_completed',
                kind='input_declaration' if is_formal else 'mapping_draft',participants=sorted(review_participants),
                details={'formal_confirmation':is_formal,'review_state':next(iter(modes)),
                    'review_ids':[r['review_id'] for r in new_reviews],
                    'targets':[r['target_ref'] for r in new_reviews],
                    'sample_row_count':len(review_rows),'distinct_sample_id_count':len(review_participants),
                    'batch_sample_row_count':mapping['sample_row_count'],
                    'reason':[r['reason'] for r in new_reviews],'basis_types':[r['basis_type'] for r in new_reviews]})

    def confirm_unit(self,batch_id,target,review,*,command_id,expected_revision):
        data=self.get_preparation_view(batch_id)
        if data['preparation']['mapping'] is None:
            raise ValidationError('请先保存结构草稿')
        mapping=data['preparation']['mapping']
        body={k:copy.deepcopy(mapping[k]) for k in ('settings','column_fields','conflict_selections','extra_excluded_rows','exclusions_acknowledged')}
        if not isinstance(target,dict) or set(target)!={'column','unit'}:
            raise ValidationError('单位确认需明确列与单位')
        if review.get('review_state')!='user_confirmed':
            raise ValidationError('此入口仅接受正式单位确认；草稿请保存声明')
        body['declarations']={str(target['column']):{'unit_selection':target['unit']}}
        body['reviews']=[{'target':{'axis':'unit','column':target['column']},**review}]
        return self.save_mapping_review(batch_id,body,command_id=command_id,expected_revision=expected_revision)

    def _structure(self,batch,prep):
        if not prep.get('mapping_valid') or not prep.get('mapping'):
            raise ValidationError('请保存当前映射并正式核对结构')
        review=next((r for r in prep['review_records'] if r['review_id']==prep.get('structure_review_id')),None)
        ref=workflow.structure_target(batch['import_parse']['snapshot'],prep['mapping'],batch['import_parse']['fingerprint'])
        if not formal(review) or review['target_ref']!=ref:
            raise ValidationError('当前结构/排除行尚未正式确认；草稿不能建立正式追溯')
        for d in prep['input_declarations']:
            if d['column_role']=='input' and workflow.effective_axis(d,'metric',prep['review_records']) is None:
                raise ValidationError('输入列的指标尚未正式确认')

    def build_trace_artifact(self,batch_id,*,command_id,expected_revision):
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            self._structure(batch,prep)
            mapping=prep['mapping']
            # Build only after audit_start; preserve original physical units (not chosen units).
            source=storage.relative_file(self.repository.root,batch['source']['path'])
            book=read_workbook(source)
            if book.sha256!=batch['source']['sha256']:
                raise ValidationError('原件副本SHA变化')
            report=DetectionReport()
            ion_cols={v:k for k,v in mapping['effective_columns'].items() if k in IONS}
            if not ion_cols:
                raise ValidationError('没有可建立追溯的实际离子列')
            sheet=book.sheet(batch['import_parse']['snapshot']['sheet'])
            def construct(prepared):
                table=build_traces(sheet,file_sha256=book.sha256,ion_columns=ion_cols,
                    header_texts={c:sheet.cell(mapping['settings']['header_row'],c).raw_text for c in ion_cols},
                    mapping_methods={c:'user_confirmed_application_mapping' for c in ion_cols},
                    sample_ids={r:sheet.cell(r,mapping['settings']['sample_column']).raw_text.strip() for r in mapping['included_rows']},
                    unit_by_column={d['column_index']:(d['raw_unit_evidence'][0]['text'] if d['raw_unit_evidence'] else None) for d in prep['input_declarations']},
                    detection_report=report)
                prepared['artifacts']['traces']={'kind':'traces','status':'completed','value':pack_traces(table),'report':pack_report(report)}
                prepared['steps']['traces']='completed'
                prepared['duplicate_decisions']=[]
                prepared['selected_source_index']=workflow.source_index(table)
                prepared.pop('interpretations',None)
                workflow.invalidate(prepared,'追溯重建使清洗失效')
            payload={'mapping':mapping,'reviews':[r['input_fingerprint'] for r in prep['review_records']
                if r['target_ref'].get('axis') in ('structure','metric')]}
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='build_traces',payload=payload,prep=prep,start='trace_build_started',end='trace_build_completed',
                kind='trace_table',participants=mapping['sample_ids'],build_prep=construct,
                details={'source_sha256':book.sha256,'sample_row_count':mapping['sample_row_count']})

    def _traces(self,prep):
        artifact=prep['artifacts'].get('traces')
        if not artifact or artifact['status']!='completed':
            raise ValidationError('请先建立当前有效追溯；失效对象不能继续使用')
        return load_traces(artifact['value'])

    def run_cleaning(self,batch_id,policy,*,command_id,expected_revision):
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            self._structure(batch,prep)
            table=self._traces(prep)
            # Batch6: active manual corrections feed cleaning through a transient
            # corrected copy of the trace table; the stored artifact is untouched.
            corrections={c['trace_id']:c for c in prep.get('corrections',[]) if c.get('active')}
            if corrections and isinstance(policy,dict) and set(policy.get('limits',{})) & set(corrections):
                raise ValidationError('已人工更正的单元格不能同时提交ND限值；请移除对应限值后重新清洗')
            effective_table=_corrected_table(table,corrections)
            # Marker interpretation input is never accepted as an unaudited free-form override.
            interpretations=prep.get('interpretations',{})
            validate_cleaning_policy(table,policy,interpretations)
            for tid,limit in policy.get('limits',{}).items():
                t=next(t for t in table.records if t.trace_id==tid)
                if set(limit)!={'value','unit','limit_type','review_state','basis_type','reason','evidence_refs'}:
                    raise ValidationError('ND限值记录含未知字段或缺少依据')
                if (t.formula is not None or (detect_bdl(t.raw_text).token_type not in ('nd_en','nd_zh') and
                        not (detect_bdl(t.raw_text).token_type=='dash' and interpretations.get(tid,{}).get('meaning')=='nd'))):
                    raise ValidationError('外部限值仅适用于当前实际ND；不能扩展到其他标记')
                if limit.get('review_state')!='user_confirmed' or limit.get('basis_type')=='temporary_inference':
                    raise ValidationError('ND外部界限需真实正式确认，临时推断不能产生替代值')
                validate_review({k:limit[k] for k in ('review_state','basis_type','reason','evidence_refs') if k in limit},
                    target={'trace_id':tid},decision=limit['value'],actor=self.repository.actor)
                if not limit.get('evidence_refs'):
                    raise ValidationError('ND限值必须引用真实来源依据')
                self._check_refs(limit['evidence_refs'],prep,batch,[t.excel_column],[t.excel_row])
            values,actors,times={},{},{}
            for d in prep['input_declarations']:
                ion=workflow.effective_axis(d,'metric',prep['review_records'])
                unit=workflow.effective_axis(d,'unit',prep['review_records'])
                if ion in IONS and unit is not None:
                    values[ion]=unit
                    rr=next(r for r in prep['review_records'] if r['review_id']==d['axis_reviews']['unit'])
                    actors[ion],times[ion]=rr['actor'],rr['recorded_at']
            def construct(prepared):
                artifact=apply_cleaning_policy(effective_table,policy,batch_id=batch_id,unit_values=values,
                    unit_actors=actors,unit_times=times,interpretations=interpretations)
                self._resolve_report_duplicates(effective_table,artifact.report,prepared['duplicate_decisions'])
                self._add_source_issues(artifact.report,prepared,effective_table)
                prepared['artifacts']['cleaning']={'kind':'cleaning','status':'completed','value':pack_cleaning(artifact.result),
                    'report':pack_report(artifact.report),'policy':copy.deepcopy(policy),
                    'policy_decisions':list(artifact.policy_decisions),'detection_states':list(artifact.detection_states)}
                prepared['steps']['cleaning']='awaiting_confirmation' if artifact.report.blocking_reasons else 'completed'
            def audit(adapter,state,actual):
                current=state['batches'][actual]['preparation']['artifacts']['cleaning']
                result=load_cleaning(current['value'])
                report=load_report(current['report'])
                adapter.current_workbook_sha256=batch['source']['sha256']
                confirmations=[]
                for tid,limit in policy.get('limits',{}).items():
                    t=next(t for t in table.records if t.trace_id==tid)
                    limit_id='limit-'+fingerprint({'trace_id':tid,'limit':limit})
                    start=adapter.record('manual_confirmation_started',status='started',object_type='detection_limit',
                        object_id=limit_id,sample_ids=(t.sample_id,),details={'trace_id':tid,'formal_confirmation':True})
                    end=adapter.record('manual_confirmation_recorded',parent_event_id=start.event_id,
                        object_type='detection_limit',object_id=limit_id,sample_ids=(t.sample_id,),
                        details={'trace_id':tid,'formal_confirmation':True,'limit':limit})
                    confirmations.extend((start.event_id,end.event_id))
                event_ids=tuple(confirmations)+ (tuple(e.event_id for e in adapter.record_bdl(result)) if result.bdl_count else ())
                states=current['detection_states']
                return {'event_ids':event_ids,'details':{'record_count':len(result.records),
                    'unresolved_count':len(report.unresolved_items),
                    'detection_state_counts':{s:sum(d['detection_state']==s for d in states)
                        for s in sorted({d['detection_state'] for d in states})}}}
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='cleaning',payload={'policy':policy,'trace_sha':prep['artifacts']['traces']['value']['sha256'],
                    'declarations':workflow.semantic_declarations(prep['input_declarations']),
                    'corrections':{tid:c['correction_id'] for tid,c in sorted(corrections.items())},
                    'reviews':[r['input_fingerprint'] for r in prep['review_records']]},prep=prep,
                start='data_cleaning_started',end='data_cleaning_completed',kind='cleaning_result',
                participants=prep['mapping']['sample_ids'],audit_candidate=audit,build_prep=construct,
                details={'policy_version':POLICY,'bdl_method':policy['method'],
                    'corrected_trace_ids':sorted(corrections)})

    @staticmethod
    def _resolve_report_duplicates(table,report,decisions):
        for decision in decisions:
            duplicate=next((d for d in table.duplicates if duplicate_event_id(d.sheet,d.sample_id,d.ion,d.conflicting_trace_ids)==decision['event_id']),None)
            if duplicate is None:
                raise ValidationError('重复确认已经失效')
            for kind in ('DUPLICATE_SAMPLE_ION','DUPLICATE_SAMPLE_ID'):
                exists=any(r.error_type==kind and r.event_id==decision['event_id'] for r in report.items)
                if exists and not report.mark_resolved(sheet=duplicate.sheet,sample_id=duplicate.sample_id,
                    ion=duplicate.ion,error_type=kind,confirmed_by=decision['confirmed_by'],
                    note=decision['note'],event_id=decision['event_id']):
                    raise ValidationError('重复问题未能精确解决')

    @staticmethod
    def _add_source_issues(report,prep,table):
        for d in prep['input_declarations']:
            if d['column_role']!='input':
                continue
            nature=workflow.effective_axis(d,'source_nature',prep['review_records'])
            if nature!='measured' or not prep['source_capabilities']['formulas_available']:
                records=[t for t in table.records if t.excel_column==d['column_index']]
                report.add(ConfirmationItem('SOURCE_UNVERIFIED' if nature is None else 'FORMULA_SOURCE_PENDING',
                    '来源/公式能力尚待核实；批次2不解除后续公式门禁',sheet=d['sheet'],
                    conflicting_trace_ids=tuple(t.trace_id for t in records),
                    conflicting_cells=tuple(t.cell_address for t in records),
                    event_id='source-'+fingerprint(workflow.axis_target(d,'source_nature'))))

    def confirm_duplicates(self,batch_id,decisions,*,command_id,expected_revision):
        if not isinstance(decisions,list) or not decisions:
            raise ValidationError('必须显式提交确切重复事件')
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            table=self._traces(prep)
            report=load_report(prep['artifacts']['traces']['report'])
            resolutions=[]
            participants=set()
            for item in decisions:
                if not isinstance(item,dict) or set(item)!={'event_id','selected_trace_id','review'}:
                    raise ValidationError('重复确认必须显式给出来源或明确None')
                duplicate=next((d for d in table.duplicates if duplicate_event_id(d.sheet,d.sample_id,d.ion,d.conflicting_trace_ids)==item['event_id']),None)
                if duplicate is None:
                    raise ValidationError('重复事件不属于当前来源')
                if any(r.event_id==item['event_id'] for r in resolutions):
                    raise ValidationError('同一重复事件不能重复提交')
                if item['selected_trace_id'] is not None and item['selected_trace_id'] not in duplicate.conflicting_trace_ids:
                    raise ValidationError('所选来源不在当前重复冲突集合')
                rr=validate_review(item['review'],target={'event_id':item['event_id'],
                    'source_sha256':table.file_sha256,'trace_ids':list(duplicate.conflicting_trace_ids)},
                    decision=item['selected_trace_id'],actor=self.repository.actor)
                if rr.review_state!='user_confirmed':
                    raise ValidationError('重复来源选择必须是真实正式确认')
                if rr.evidence_refs:
                    records=[t for t in table.records if t.trace_id in duplicate.conflicting_trace_ids]
                    self._check_refs(list(rr.evidence_refs),prep,batch,[t.excel_column for t in records],[t.excel_row for t in records])
                resolutions.append(DuplicateEventResolution(item['event_id'],duplicate.sample_id,duplicate.ion,
                    item['selected_trace_id'],self.repository.actor,rr.reason,rr.recorded_at))
                participants.add(duplicate.sample_id)
                prep['review_records'].append(asdict(rr))
            stored=[r.__dict__ for r in resolutions]
            chosen={r['event_id'] for r in stored}
            prep['duplicate_decisions']=[d for d in prep['duplicate_decisions'] if d['event_id'] not in chosen]+stored
            def construct(prepared):
                updated=resolve_duplicate_events(table,resolutions,detection_report=None)
                self._resolve_report_duplicates(updated,report,stored)
                prepared['artifacts']['traces']['value']=pack_traces(updated)
                prepared['artifacts']['traces']['report']=pack_report(report)
                prepared['selected_source_index']=workflow.source_index(updated)
                workflow.invalidate(prepared,'重复来源选择改变；需重新清洗')
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='duplicates',payload={'decisions':decisions,'source':table.file_sha256},prep=prep,
                start='manual_confirmation_started',end='manual_confirmation_recorded',kind='duplicate_resolution',
                participants=sorted(participants),build_prep=construct,details={'formal_confirmation':True,
                    'event_ids':[r.event_id for r in resolutions],'decisions':decisions})

    # ------------------------------------------------------------------
    # Batch6 / N06: manual value correction and confirmation revocation.
    # Both are ordinary audited commands on the revision chain: they publish a
    # new revision and never rewrite an earlier revision, the stored trace
    # artifact or the original workbook copy. Audit start/terminal types reuse
    # the existing manual_confirmation pair (the audit EVENT_TYPES set is
    # closed); the operation is distinguished by details['scope'].
    # ------------------------------------------------------------------

    @staticmethod
    def _batch6_reason(value,label):
        if not isinstance(value,str) or len(value.strip())<5:
            raise ValidationError(label+'至少5字')
        return value.strip()

    def correct_value(self,batch_id,correction,*,command_id,expected_revision):
        """Correct one traced cell's numeric value as a new revision.

        The correction record keeps the original cell text/value; cleaning is
        invalidated and only re-derives from the corrected value on the next
        run_cleaning. The source workbook copy and prior revisions never move.
        """
        if not isinstance(correction,dict) or set(correction)!={'trace_id','new_value','reason'}:
            raise ValidationError('数值更正必须明确目标单元格、新数值与理由')
        reason=self._batch6_reason(correction['reason'],'更正理由')
        value=correction['new_value']
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:
            raise ValidationError('更正值必须是有限非负数值')
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            table=self._traces(prep)
            trace=next((t for t in table.records if t.trace_id==correction['trace_id']),None)
            if trace is None:
                raise ValidationError('目标单元格不属于当前有效追溯')
            record={'correction_id':str(uuid4()),'trace_id':trace.trace_id,
                'sample_id':trace.sample_id,'ion':trace.ion,'sheet':trace.sheet,
                'cell_address':trace.cell_address,'excel_row':trace.excel_row,
                'excel_column':trace.excel_column,
                'original_raw_text':trace.raw_text,'original_parsed_value':trace.parsed_value,
                'original_parse_status':trace.parse_status,'original_formula':trace.formula,
                'corrected_value':float(value),'reason':reason,'actor':self.repository.actor,
                'recorded_at':now(),'command_id':command_id,'active':True,
                'supersedes':None,'superseded_by':None}
            corrections=prep.setdefault('corrections',[])
            for prior in corrections:
                if prior['trace_id']==trace.trace_id and prior.get('active'):
                    prior['active']=False
                    prior['superseded_by']=record['correction_id']
                    record['supersedes']=prior['correction_id']
            corrections.append(record)
            workflow.invalidate(prep,'人工数值更正；清洗结果失效，须按更正值重新清洗')
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='value_correction',
                payload={'correction':{'trace_id':correction['trace_id'],'new_value':float(value),
                    'reason':reason}},prep=prep,
                start='manual_confirmation_started',end='manual_confirmation_recorded',
                kind='value_correction',participants=[trace.sample_id],
                details={'formal_confirmation':False,'correction_id':record['correction_id'],
                    'trace_id':trace.trace_id,'sample_id':trace.sample_id,'ion':trace.ion,
                    'cell_address':trace.cell_address,
                    'original_raw_text':trace.raw_text,'original_parsed_value':trace.parsed_value,
                    'corrected_value':float(value),'reason':reason,
                    'supersedes':record['supersedes']})

    def _origin_command_id(self,batch_id,review_id):
        """Best-effort lookup of the command that recorded a review.

        Preparation terminal audit events carry details['review_ids']; the
        duplicates command does not, so its revocations fall back to the
        per-operation command registry in prep['commands'].
        """
        for event in self.query_audit(batch_id=batch_id):
            details=event.get('details') or {}
            if review_id in details.get('review_ids',()):
                return details.get('command_id')
        return None

    def _reused_revocation(self,view,prep,command_id,match):
        """批08幂等：失败重试按原命令核对，返回原回执不重复提交。

        同 command_id 且载荷一致（match 逐字段核对已登记撤销记录）时
        返回 reused 回执；同 command_id 载荷不同则明确拒绝。无登记
        记录时返回 None，走正常路径（新命令重复撤销仍被拒绝）。
        """
        entry=next((r for r in prep.get('revocations',[])
                    if r.get('command_id')==command_id),None)
        if entry is None:
            return None
        if any(entry.get(k)!=v for k,v in match.items()):
            raise ValidationError('同一command_id不得用于不同输入')
        intent_path=self.repository.root/'intents'/(command_id+'.json')
        intent=storage.read_json(intent_path) if intent_path.exists() else {}
        return CommandResult(intent.get('revision_id',view.revision_id),command_id,
                             intent.get('object_id'),(intent.get('terminal_event_id'),),
                             reused=True)

    def revoke_confirmation(self,batch_id,revocation,*,command_id,expected_revision):
        """Revoke one currently-effective formal confirmation (Batch6).

        Scope: the structure confirmation, per-column axis confirmations
        (metric/unit/source_nature, i.e. confirm_unit and the axis part of
        save_mapping_review) and marker interpretations. The review record
        itself stays in review_records as history; only its effect pointer is
        removed and a revocation record is appended. Duplicate resolutions
        have their own command (revoke_duplicate_resolution); ND limits inside
        a cleaning command and Batch3 analysis confirmations are out of scope.
        """
        if not isinstance(revocation,dict) or set(revocation)!={'review_id','reason'}:
            raise ValidationError('撤销确认必须明确确认记录与理由')
        reason=self._batch6_reason(revocation['reason'],'撤销理由')
        review_id=revocation['review_id']
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            reused=self._reused_revocation(view,prep,command_id,
                                           {'review_id':review_id,'reason':reason})
            if reused is not None:
                return reused
            revocations=prep.setdefault('revocations',[])
            if any(r['review_id']==review_id for r in revocations):
                raise ValidationError('该确认已被撤销，不能重复撤销')
            record=next((r for r in prep['review_records'] if r['review_id']==review_id),None)
            if record is None:
                raise ValidationError('确认记录不存在')
            if not formal(record):
                raise ValidationError('仅可撤销正式确认；草稿核对不构成确认')
            kind=None
            target={}
            participants=list(prep.get('mapping',{}).get('sample_ids',[]))
            if prep.get('structure_review_id')==review_id:
                kind='structure'
                target={'axis':'structure'}
                prep['structure_review_id']=None
            else:
                for declaration in prep['input_declarations']:
                    axis=next((a for a,rid in declaration.get('axis_reviews',{}).items()
                               if rid==review_id),None)
                    if axis is not None:
                        kind='axis'
                        target={'axis':axis,'column':declaration['column_index'],
                            'column_letter':declaration['column_letter'],
                            'metric':declaration['metric_selection']}
                        declaration['axis_reviews'].pop(axis)
                        break
                if kind is None:
                    for trace_id,interpretation in list(prep.get('interpretations',{}).items()):
                        if interpretation.get('review_id')==review_id:
                            kind='marker'
                            target={'axis':'marker','trace_id':trace_id}
                            prep['interpretations'].pop(trace_id)
                            artifact=prep['artifacts'].get('traces')
                            if artifact and artifact['status']=='completed':
                                trace=next((t for t in load_traces(artifact['value']).records
                                            if t.trace_id==trace_id),None)
                                if trace is not None:
                                    participants=[trace.sample_id]
                            break
            if kind is None:
                raise ValidationError('该确认当前未生效（已被后续确认取代），请撤销当前生效的确认')
            origin=self._origin_command_id(batch_id,review_id)
            entry={'revocation_id':str(uuid4()),'kind':kind,'review_id':review_id,
                'target':target,'review_target_ref':record['target_ref'],
                'review_decision':record['decision'],'reason':reason,
                'actor':self.repository.actor,'recorded_at':now(),'command_id':command_id,
                'revoked_command_id':origin}
            revocations.append(entry)
            workflow.invalidate(prep,'确认被撤销；依赖结果失效',traces=(kind=='structure'))
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='confirmation_revocation',
                payload={'revocation':{'review_id':review_id,'reason':reason}},prep=prep,
                start='manual_confirmation_started',end='manual_confirmation_recorded',
                kind='confirmation_revocation',participants=sorted(set(participants)),
                details={'formal_confirmation':False,'revocation_id':entry['revocation_id'],
                    'revocation_kind':kind,'revoked_review_id':review_id,'target':target,
                    'revoked_command_id':origin,'reason':reason})

    def revoke_duplicate_resolution(self,batch_id,revocation,*,command_id,expected_revision):
        """Revoke one confirm_duplicates decision (Batch6).

        Removes the decision, un-applies its resolution in the trace artifact
        and un-resolves the matching report items, so the duplicate group is
        blocking again until re-confirmed. The review records appended by the
        original command remain in review_records as history.
        """
        if not isinstance(revocation,dict) or set(revocation)!={'event_id','reason'}:
            raise ValidationError('撤销重复确认必须明确重复事件与理由')
        reason=self._batch6_reason(revocation['reason'],'撤销理由')
        event_id=revocation['event_id']
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
            reused=self._reused_revocation(view,prep,command_id,
                                           {'duplicate_event_id':event_id,'reason':reason})
            if reused is not None:
                return reused
            revocations=prep.setdefault('revocations',[])
            if any(r.get('duplicate_event_id')==event_id for r in revocations):
                raise ValidationError('该重复确认已被撤销，不能重复撤销')
            stored=next((d for d in prep.get('duplicate_decisions',[])
                         if d['event_id']==event_id),None)
            if stored is None:
                raise ValidationError('该重复确认不存在或已被撤销')
            table=self._traces(prep)
            remaining=tuple(r for r in table.resolutions
                if not (r.sample_id==stored['sample_id'] and r.ion==stored['ion']))
            if len(remaining)==len(table.resolutions):
                raise ValidationError('追溯对象中未找到该重复确认的生效记录')
            updated=replace(table,resolutions=remaining)
            report=load_report(prep['artifacts']['traces']['report'])
            items=[]
            unresolved_any=False
            for item in report.items:
                if item.event_id==event_id and item.resolved:
                    items.append(replace(item,resolved=False,confirmed_by='',resolution_note=''))
                    unresolved_any=True
                else:
                    items.append(item)
            if not unresolved_any:
                raise ValidationError('追溯报告中未找到该重复确认的已解决项')
            prep['duplicate_decisions']=[d for d in prep['duplicate_decisions']
                                         if d['event_id']!=event_id]
            prep['artifacts']['traces']['value']=pack_traces(updated)
            prep['artifacts']['traces']['report']=pack_report(DetectionReport(items))
            prep['selected_source_index']=workflow.source_index(updated)
            origin=prep.get('commands',{}).get('duplicates',{}).get('command_id')
            entry={'revocation_id':str(uuid4()),'kind':'duplicate_resolution',
                'duplicate_event_id':event_id,'sample_id':stored['sample_id'],'ion':stored['ion'],
                'revoked_selected_trace_id':stored['selected_trace_id'],'reason':reason,
                'actor':self.repository.actor,'recorded_at':now(),'command_id':command_id,
                'revoked_command_id':origin}
            revocations.append(entry)
            workflow.invalidate(prep,'重复来源确认被撤销；清洗结果失效')
            return self._commit(batch_id,view,command_id=command_id,expected_revision=expected_revision,
                operation='duplicate_revocation',
                payload={'revocation':{'event_id':event_id,'reason':reason}},prep=prep,
                start='manual_confirmation_started',end='manual_confirmation_recorded',
                kind='duplicate_resolution_revocation',participants=[stored['sample_id']],
                details={'formal_confirmation':False,'revocation_id':entry['revocation_id'],
                    'duplicate_event_id':event_id,'sample_id':stored['sample_id'],
                    'ion':stored['ion'],'revoked_selected_trace_id':stored['selected_trace_id'],
                    'revoked_command_id':origin,'reason':reason})

    def get_preparation_view(self,batch_id):
        view,batch=self._batch(batch_id)
        prep=copy.deepcopy(batch.get('preparation',workflow.empty()))
        rows=[]
        cleaning=prep['artifacts'].get('cleaning')
        if cleaning:
            selected={r['selected_trace_id'] for r in prep.get('selected_source_index',[]) if r['state']=='selected'}
            by_column={d['column_letter']:d for d in prep['input_declarations']}
            rows=[{**r.__dict__,'is_current':cleaning['status']=='completed',
                'participates_in_analysis':r.trace_id in selected,
                'source_nature':workflow.effective_axis(by_column[r.excel_column_letter],'source_nature',prep['review_records']) or 'unverified'}
                for r in load_cleaning(cleaning['value']).records]
        declarations=[]
        for d in prep['input_declarations']:
            declarations.append({**d,'effective':{axis:workflow.effective_axis(d,axis,prep['review_records']) for axis in AXES}})
        prep['input_declarations']=declarations
        trace_rows=[]
        duplicate_events=[]
        if prep['artifacts'].get('traces'):
            table=load_traces(prep['artifacts']['traces']['value'])
            trace_rows=[{**t.__dict__,'marker_type':detect_bdl(t.raw_text).token_type} for t in table.records]
            duplicate_events=[{'event_id':duplicate_event_id(d.sheet,d.sample_id,d.ion,d.conflicting_trace_ids),
                'sheet':d.sheet,'sample_id':d.sample_id,'ion':d.ion,'trace_ids':list(d.conflicting_trace_ids),
                'cells':list(d.conflicting_cells)} for d in table.duplicates]
        return {'revision_id':view.revision_id,'project_id':view.project_id,'batch_id':batch_id,
                'writes_allowed':view.writes_allowed,'preparation':prep,'records':rows,
                'trace_records':trace_rows,'duplicate_events':duplicate_events,
                'formal_calculation_available':False,'future_steps':'not_implemented'}

    def get_preparation_cell_details(self,batch_id,trace_id,*,revision_id):
        view,batch=self._batch(batch_id)
        if revision_id!=view.revision_id:
            raise StaleRevisionError('详情属于旧版本，请重新读取；本入口不混合历史与当前对象')
        prep=batch.get('preparation',workflow.empty())
        table=self._traces(prep)
        trace=next((t for t in table.records if t.trace_id==trace_id),None)
        if trace is None:
            raise ValidationError('trace不属于当前批次')
        declaration=next(d for d in prep['input_declarations'] if d['column_index']==trace.excel_column)
        artifact=prep['artifacts'].get('cleaning')
        record=next((r.__dict__ for r in load_cleaning(artifact['value']).records if r.trace_id==trace_id),None) if artifact else None
        event_ids=[]
        for event in self.query_audit(batch_id=batch_id,sample_id=trace.sample_id):
            if event['object_id'] in {c['object_id'] for c in prep['commands'].values()}:
                event_ids.append(event['event_id'])
        return {'file':batch['source']['filename'],'file_sha256':batch['source']['sha256'],
            'trace':trace.__dict__,'declaration':declaration,'cleaning':record,
            'cleaning_status':artifact['status'] if artifact else 'not_started',
            'source_capabilities':prep['source_capabilities'],
            'reviews':[r for r in prep['review_records'] if r['review_id'] in declaration['axis_reviews'].values()],
            'audit_event_ids':event_ids,'audit_scope':'当前样品及关联准备对象；非宣称逐格专属事件'}
