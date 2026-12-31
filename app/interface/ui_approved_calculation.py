"""Explicit authorization to use external results, separate from method verification.

All durable writes use the unchanged publisher and audit chain. No formula
evaluation, numerical override, blanket issue suppression or BDL policy change.
"""
import copy
import math
from dataclasses import replace
from uuid import uuid4

from application.bulk_preparation import mapping_body
from application.calculation_models import CalculationBlocked
from application.calculation_codecs import load_verified, pack_verified
from application.calculation_workflow import dependencies
from application.confirmation_policy import fingerprint
from application.errors import ValidationError
from application.models import CommandResult
from application.preparation_codecs import pack_report
from application.preparation_workflow import effective_axis, axis_target
from application.calculation_reference_view import ReferenceCalculationService
from ui_external_inputs import ExternalInputService, scope_for
from core.reporting_basis import allowed_bases, basis_options_text, resolve_declaration_basis

KIND='external_input_calculation_authorization_v1'
NOTICE='基于用户明确批准的外部处理结果计算；上游修正依据未独立核实。'


SYNTHETIC_CLASSIFICATIONS=('synthetic','simulated')


def grant_is_synthetic(grant_or_meta):
    """R11：模拟判定只认结构化 source_classification。

    provider/note 是自由文本说明（可含「非模拟」「not synthetic」等
    否定或混合语言），不得改变已声明来源；无结构化分类的历史授权
    按外部处理（仍未独立核实），不靠备注翻转为模拟。
    """
    if not isinstance(grant_or_meta,dict):
        return False
    meta=grant_or_meta.get('metadata')
    if not isinstance(meta,dict):
        meta=grant_or_meta
    return meta.get('source_classification') in SYNTHETIC_CLASSIFICATIONS


def authorization_metadata(evidence):
    locator=evidence.get('source_locator',{})
    value=locator.get('external_calculation_authorization') if isinstance(locator,dict) else None
    return value if isinstance(value,dict) and value.get('kind')==KIND else None


def current_authorizations(prep, project_id, batch_id):
    if any('effective' not in d for d in prep['input_declarations']):
        prep=copy.deepcopy(prep)
        for d in prep['input_declarations']:
            d['effective']={a:effective_axis(d,a,prep['review_records']) for a in ('metric','unit','source_nature','reporting_basis')}
    by_column={d['column_index']:d for d in prep['input_declarations'] if d['column_role']=='input'}
    reviews={r['review_id']:r for r in prep['review_records']}
    result=[]
    for evidence in prep['evidence_records']:
        meta=authorization_metadata(evidence)
        if not meta or meta.get('calculation_use')!='user_approved' or meta.get('correction_verification')!='not_independently_verified':
            continue
        scope=meta['scope']
        try:
            if scope_for(prep,scope['columns'],project_id,batch_id)!=scope:
                continue
        except (KeyError,ValidationError):
            continue
        columns=[]
        for column in scope['columns']:
            d=by_column[column]
            rr=reviews.get(d['axis_reviews'].get('source_nature'),{})
            if (d['effective']['source_nature']=='formula_derived'
                    and rr.get('review_state')=='user_confirmed'
                    and any(r['evidence_id']==evidence['evidence_id'] for r in rr.get('evidence_refs',[]))):
                columns.append(column)
        if columns:
            result.append({'evidence':evidence,'metadata':meta,'columns':columns})
    return result


class ApprovedCalculationService(ExternalInputService):
    def _reject_usage_as_scientific_evidence(self,batch_id,refs,submitted=()):
        prep=self.get_preparation_view(batch_id)['preparation']
        known={e['evidence_id']:e for e in [*prep['evidence_records'],*submitted]}
        if any(authorization_metadata(known.get(ref.get('evidence_id'),{})) for ref in refs):
            raise ValidationError('计算使用批准不能充当检出限、原始实测或独立修正依据')

    def save_mapping_review(self,batch_id,review,*,command_id,expected_revision):
        if isinstance(review,dict):
            refs=[ref for rr in review.get('reviews',[]) for ref in rr.get('evidence_refs',[])]
            self._reject_usage_as_scientific_evidence(batch_id,refs,review.get('evidence_records',[]))
            prep=self.get_preparation_view(batch_id)['preparation']
            usage_evidence={e['evidence_id'] for e in prep['evidence_records'] if authorization_metadata(e)}
            reviews={r['review_id']:r for r in prep['review_records']}
            for d in prep['input_declarations']:
                source=reviews.get(d['axis_reviews'].get('source_nature'),{})
                new=review.get('declarations',{}).get(str(d['column_index']),{})
                if new.get('source_nature_selection')=='measured' and any(r['evidence_id'] in usage_evidence for r in source.get('evidence_refs',[])):
                    raise ValidationError('已批准的外部处理结果不能改标原始实测')
        return super().save_mapping_review(batch_id,review,command_id=command_id,expected_revision=expected_revision)

    def confirm_analysis_issue(self,batch_id,event_id,review,*,command_id,expected_revision):
        self._reject_usage_as_scientific_evidence(batch_id,review.get('evidence_refs',[]))
        return super().confirm_analysis_issue(batch_id,event_id,review,command_id=command_id,expected_revision=expected_revision)

    def confirm_pairing_issue(self,batch_id,issue_ref,review,*,command_id,expected_revision):
        self._reject_usage_as_scientific_evidence(batch_id,review.get('evidence_refs',[]))
        return super().confirm_pairing_issue(batch_id,issue_ref,review,command_id=command_id,expected_revision=expected_revision)

    def run_cleaning(self,batch_id,policy,*,command_id,expected_revision):
        refs=[r for limit in policy.get('limits',{}).values() for r in limit.get('evidence_refs',[])]
        self._reject_usage_as_scientific_evidence(batch_id,refs)
        return super().run_cleaning(batch_id,policy,command_id=command_id,expected_revision=expected_revision)

    def approve_external_inputs(self,batch_id,*,columns,units,provider,note,acknowledged,
                                command_id,expected_revision,bases=None,
                                basis_override_reasons=None,
                                source_classification='externally_processed'):
        # R11：来源分类结构化登记（externally_processed/synthetic），
        # provider/note 仅说明，不参与来源判定。
        if source_classification not in ('externally_processed','synthetic'):
            raise ValidationError('来源分类必须是 externally_processed 或 synthetic')
        if acknowledged is not True:
            raise ValidationError('请明确勾选采用当前外部结果用于计算')
        if not isinstance(provider,str) or not provider.strip() or not isinstance(note,str) or len(note.strip())<5:
            raise ValidationError('请记录提供者和采用说明；不要求填写未知修正依据')
        view,batch=self._batch(batch_id,writable=True)
        self._revision(view,expected_revision)
        prep=self.get_preparation_view(batch_id)['preparation']
        self._structure(batch,prep)
        scope_for(prep,columns,view.project_id,batch_id)
        if not isinstance(units,dict) or set(units)-set(columns):
            raise ValidationError('单位声明必须定位所选输入列')
        if bases is None:
            bases={}
        if not isinstance(bases,dict) or set(bases)-set(columns):
            raise ValidationError('报告基准声明必须定位所选输入列')
        if basis_override_reasons is None:
            basis_override_reasons={}
        if (not isinstance(basis_override_reasons,dict)
                or set(basis_override_reasons)-set(columns)):
            raise ValidationError('报告基准冲突理由必须定位所选输入列')
        selected={d['column_index']:d for d in prep['input_declarations'] if d['column_index'] in columns}
        projected=copy.deepcopy(prep)
        for d in projected['input_declarations']:
            if d['column_index'] not in selected:
                continue
            unit=units.get(d['column_index']) or d['effective']['unit']
            if unit not in self.get_reference_unit_options(d['metric_selection']):
                raise ValidationError(d['column_letter']+'列请明确最终输入单位，不能默认mg/L')
            d['effective']['unit']=unit
            basis=bases.get(d['column_index']) or d['effective'].get('reporting_basis')
            if basis is not None and basis not in allowed_bases(d['metric_selection']):
                raise ValidationError(
                    d['column_letter']+'列 '+str(d['metric_selection'])
                    +' 报告基准不适用；可选 '+basis_options_text(d['metric_selection']))
            d['effective']['reporting_basis']=basis
            if d['column_index'] in basis_override_reasons:
                reason=basis_override_reasons[d['column_index']]
                d['reporting_basis_override_reason']=(
                    str(reason).strip() or None) if reason is not None else None
            resolved=resolve_declaration_basis(d,prep['review_records'],basis)
            if resolved['blocking']:
                raise ValidationError(
                    d['column_letter']+'列 '+str(d['metric_selection'])
                    +' 报告基准未解析，已阻断：'+resolved['evidence']
                    +'；请声明基准，可选 '+basis_options_text(d['metric_selection']))
        scope=scope_for(projected,columns,view.project_id,batch_id)
        meta={'kind':KIND,'schema_version':1,'calculation_use':'user_approved',
            'source_classification':source_classification,'correction_verification':'not_independently_verified',
            'provider':provider.strip(),'provider_information_basis':'user_statement',
            'note':note.strip(),'declared_by':self.repository.actor,'scope':scope,
            'numeric_policy':'use_imported_final_values_without_reapplying_upstream_corrections'}
        signature=fingerprint(meta)
        for grant in current_authorizations(prep,view.project_id,batch_id):
            if grant['metadata'].get('authorization_fingerprint')==signature and set(grant['columns'])==set(columns):
                return CommandResult(view.revision_id,command_id,grant['evidence']['evidence_id'],(),reused=True)
        meta['authorization_fingerprint']=signature
        snapshot=batch['import_parse']['snapshot']
        excerpts=[]
        for row in scope['rows']:
            for col in scope['columns']:
                c=snapshot['cells'][row-1][col-1]
                excerpts.append(c['address']+': '+str(c.get('formula') or c.get('raw_text','')))
        evidence={'evidence_id':str(uuid4()),'evidence_kind':'data_dictionary','source_file':'batch_source',
            'source_sha256':scope['source_sha256'],
            'applies_to':{k:copy.deepcopy(scope[k]) for k in ('source_sha256','sheet','columns','rows')},
            'original_excerpt':'\n'.join(excerpts),
            'source_locator':{'description':'用户计算使用批准；不是上游修正核实证明',
                'external_calculation_authorization':meta}}
        ref={k:evidence[k] for k in ('evidence_id','source_sha256','source_locator')}
        body=mapping_body(prep['mapping'])
        body.update(evidence_records=[evidence],declarations={},reviews=[])
        for col in columns:
            d=selected[col]
            unit=next(t['unit'] for t in scope['targets'] if t['column']==col)
            body['declarations'][str(col)]={'source_nature_selection':'formula_derived'}
            control={'review_state':'user_confirmed','basis_type':'user_formal_review',
                'reason':'用户明确批准采用'+provider.strip()+'提供的外部处理结果用于计算；修正依据未独立核实，不声明原始实测。'+note.strip(),
                'evidence_refs':[copy.deepcopy(ref)]}
            body['reviews'].append({'target':{'axis':'source_nature','column':col},**copy.deepcopy(control)})
            if d['effective']['unit']!=unit:
                body['declarations'][str(col)]['unit_selection']=unit
                body['reviews'].append({'target':{'axis':'unit','column':col},**copy.deepcopy(control)})
            basis=next(t['reporting_basis'] for t in scope['targets'] if t['column']==col)
            basis_changed=(basis is not None
                           and d['effective'].get('reporting_basis')!=basis)
            if basis_changed:
                body['declarations'][str(col)]['reporting_basis_selection']=basis
            if col in basis_override_reasons:
                reason=basis_override_reasons[col]
                reason=(str(reason).strip() or None) if reason is not None else None
                # 批 B：同 bulk——显式理由必须重发，改基准清旧理由时
                # 同文理由不得被静默丢弃。
                body['declarations'][str(col)][
                    'reporting_basis_override_reason']=reason
                if d.get('reporting_basis_override_reason')!=reason:
                    basis_changed=True
            if basis_changed:
                body['reviews'].append({'target':{'axis':'reporting_basis','column':col},**copy.deepcopy(control)})
        # The dedicated, acknowledged use-approval command calls the existing
        # frozen declaration validator. Generic evidence confirmation stays strict.
        return ReferenceCalculationService.save_mapping_review(self,batch_id,body,
            command_id=command_id,expected_revision=expected_revision)

    def _grants(self,view,batch_id):
        prep=self.get_preparation_view(batch_id)['preparation']
        return current_authorizations(prep,view.project_id,batch_id)

    def confirm_external_formula_use(self,batch_id,*,command_id,expected_revision):
        with self.repository.lock():
            view,batch=self._batch(batch_id,writable=True)
            self._revision(view,expected_revision)
            self._evidence_current(batch)
            prep=batch['preparation']
            grants=current_authorizations(prep,view.project_id,batch_id)
            columns={c for g in grants for c in g['columns']}
            if not columns:
                raise ValidationError('当前范围尚无用户计算使用批准')
            table=self._traces(prep)
            report=self._report(batch,view.state,'raw')
            by_id={t.trace_id:t for t in table.records}
            exact=[]
            for item in list(report.items):
                if item.resolved or item.error_type not in ('FORMULA_DERIVED','FORMULA_SOURCE_PENDING'):
                    continue
                traces=[by_id.get(tid) for tid in item.conflicting_trace_ids]
                nonion=next((d for d in prep['input_declarations'] if d['column_index'] in columns
                    and item.error_type=='FORMULA_SOURCE_PENDING'
                    and item.event_id=='source-'+fingerprint(axis_target(d,'source_nature'))
                    and not item.conflicting_trace_ids),None)
                if (not traces and nonion is None) or any(t is None or t.excel_column not in columns for t in traces):
                    continue
                if not item.event_id or sum(x.event_id==item.event_id for x in report.items)!=1:
                    raise ValidationError('公式来源问题标识缺失或不唯一，不能确认')
                if not report.mark_resolved(sheet=item.sheet,sample_id=item.sample_id,ion=item.ion,
                        error_type=item.error_type,confirmed_by=self.repository.actor,note=NOTICE,event_id=item.event_id):
                    raise ValidationError('公式计算使用确认未能精确定位')
                exact.append({'event_id':item.event_id,'error_type':item.error_type,
                    'trace_ids':list(item.conflicting_trace_ids),'original_issue':item.to_dict(),
                    'authorization_ids':[g['evidence']['evidence_id'] for g in grants
                        if any(t.excel_column in g['columns'] for t in traces)
                        or (nonion is not None and nonion['column_index'] in g['columns'])]})
            if not exact:
                return CommandResult(view.revision_id,command_id,'no_pending_authorized_formula_use',(),reused=True)
            deps=dependencies(view.state,[batch_id])
            def builder(state,oid):
                return {'object_id':oid,'kind':'source_confirmation','branch':'raw','dependencies':deps,
                    'status':'completed','report':pack_report(report),
                    'event_id':'external-group-'+fingerprint(exact),'review':{'actor':self.repository.actor,
                        'reason':NOTICE,'input_fingerprint':fingerprint(exact)},
                    'external_input_notice':NOTICE,'exact_formula_use_confirmations':exact,
                    'external_input_authorizations':[g['evidence']['evidence_id'] for g in grants]}
            return self._analysis_command(view,batch_id,'source_confirmation',
                {'external_formula_use':exact,'dependencies':deps},builder,
                start='manual_confirmation_started',end='manual_confirmation_recorded',
                command_id=command_id,expected_revision=expected_revision,
                samples=sorted({by_id[t].sample_id for item in exact for t in item['trace_ids']}))

    def prepare_approved_inputs(self,batch_id,*,expected_revision):
        view,batch=self._batch(batch_id,writable=True)
        self._revision(view,expected_revision)
        prep=self.get_preparation_view(batch_id)['preparation']
        inputs=[d for d in prep['input_declarations'] if d['column_role']=='input']
        if not inputs or any(d['effective'].get(a) is None for d in inputs for a in ('metric','unit','source_nature')):
            raise ValidationError('请保存输入单位，并明确批准待核实外部列用于计算；不会把缺少声明自动填成实测')
        for d in inputs:
            resolved=resolve_declaration_basis(
                d,prep['review_records'],d['effective'].get('reporting_basis'))
            if resolved['blocking']:
                raise ValidationError(
                    d['column_letter']+'列 '+str(d['metric_selection'])
                    +' 报告基准未解析，已阻断正式计算：'+resolved['evidence']
                    +'；请声明基准，可选 '+basis_options_text(d['metric_selection']))
        self._validate_authorization_scope(view,batch_id)
        revision=expected_revision
        if prep['artifacts'].get('traces',{}).get('status')!='completed':
            r=self.build_trace_artifact(batch_id,command_id=str(uuid4()),expected_revision=revision)
            revision=r.revision_id
        current=self.get_preparation_view(batch_id)
        bad=[]
        for t in current['trace_records']:
            if t['formula'] is not None:
                value=t['parsed_value']
                if type(value) not in (float,int) or not math.isfinite(value) or value<0:
                    bad.append(t['cell_address']+'：公式缺少有效缓存数值；请由提供者重新保存有结果的文件')
        if bad:
            raise ValidationError('；'.join(bad[:12]))
        cleaning=current['preparation']['artifacts'].get('cleaning',{})
        if cleaning.get('status')!='completed':
            policy=copy.deepcopy(cleaning.get('policy') or {'method':1})
            r=self.run_cleaning(batch_id,policy,command_id=str(uuid4()),expected_revision=revision)
            revision=r.revision_id
        view=self.get_project_view()
        if view.revision_id!=revision:
            raise ValidationError('准备期间项目已变化，未继续提交公式使用确认')
        if self._grants(view,batch_id):
            r=self.confirm_external_formula_use(batch_id,command_id=str(uuid4()),expected_revision=revision)
            revision=r.revision_id
        return revision,self.preview_calculation_inputs(batch_id,'raw',expected_revision=revision)

    def _validate_authorization_scope(self,view,batch_id):
        prep=view.state['batches'][batch_id].get('preparation',{})
        if not prep.get('mapping'):
            return []
        grants=current_authorizations(prep,view.project_id,batch_id)
        current={c for g in grants for c in g['columns']}
        evidence={e['evidence_id']:e for e in prep['evidence_records']}
        reviews={r['review_id']:r for r in prep['review_records']}
        for d in prep['input_declarations']:
            rr=reviews.get(d['axis_reviews'].get('source_nature'),{})
            if any(authorization_metadata(evidence.get(r['evidence_id'],{})) for r in rr.get('evidence_refs',[])) and d['column_index'] not in current:
                raise CalculationBlocked(d['column_letter']+'列的单位、指标或范围已变更；请重新批准外部结果，不沿用旧授权')
        return grants

    def _inputs(self,view,batch_id,branch,oid):
        grants=self._validate_authorization_scope(view,batch_id)
        result=super()._inputs(view,batch_id,branch,oid)
        by_col={c:g for g in grants for c in g['columns']}
        traces={t.trace_id:t for t in result.trace_table.records}
        tags=[]
        for p in result.provenance:
            t=traces[p['trace_id']]
            grant=by_col.get(t.excel_column)
            if grant:
                _synthetic=grant_is_synthetic(grant)
                tags.append({**p,'source_classification':'synthetic' if _synthetic else 'externally_processed',
                    'calculation_authorization_id':grant['evidence']['evidence_id'],
                    'correction_verification':'not_independently_verified',
                    'input_notice':NOTICE,
                    # 批 06：授权不等于核实；模拟/外部标签覆盖声明标签，
                    # 独立性降为非独立/未知，绝不标实测。
                    'authorization':'approved_for_calculation',
                    'source_verification_state':'not_independently_verified',
                    'synthetic':_synthetic,
                    'source_label':'模拟' if _synthetic else '外部处理·公式派生·未独立核实',
                    'independence':'nonindependent_derived'})
            else:
                tags.append({**p})
        return replace(result,provenance=tuple(tags))

    def _analysis_command(self,view,bid,operation,payload,builder,**kwargs):
        def annotated_builder(state,oid):
            artifact=builder(state,oid)
            if artifact['kind']=='cbe' and artifact.get('outcome')=='completed':
                grants=self._validate_authorization_scope(view,bid)
                if grants:
                    annotations=[{'evidence_id':g['evidence']['evidence_id'],**copy.deepcopy(g['metadata'])} for g in grants]
                    artifact['external_input_authorizations']=annotations
                    artifact['external_input_notice']=NOTICE
                    verified=load_verified(artifact['value'])
                    verified.cbe.attrs['external_input_notice']=NOTICE
                    verified.cbe.attrs['external_input_authorizations']=annotations
                    artifact['value']=pack_verified(verified)
            return artifact
        return super()._analysis_command(view,bid,operation,payload,annotated_builder,**kwargs)

    def get_cbe_explanation(self,batch_id,result_object_id,sample_id,*,revision_id):
        result=super().get_cbe_explanation(batch_id,result_object_id,sample_id,revision_id=revision_id)
        artifact=self.get_project_view().state['batches'][batch_id]['analysis']['artifacts'][result_object_id]
        if artifact.get('external_input_notice'):
            result['external_input_notice']=artifact['external_input_notice']
            result['external_input_authorizations']=artifact['external_input_authorizations']
        return result
