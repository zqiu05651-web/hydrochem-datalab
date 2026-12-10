"""Non-frozen missing/ND policy. Raw traces and frozen algorithms stay intact."""
from dataclasses import dataclass, replace
import math
from core.cleaning import BdlDetection, CleaningIssue, CleaningResult, clean_records, detect_bdl, bdl_replacement_value
from detection_report import ConfirmationItem, DetectionReport
from .errors import ValidationError
from .preparation_models import CleaningArtifact, POLICY
from .confirmation_policy import fingerprint

@dataclass(frozen=True)
class BaseScanMaterial:
    result: object

def validate_cleaning_policy(traces, policy, interpretations=None):
    if not isinstance(policy,dict) or set(policy) - {'method','limits'}:
        raise ValidationError('清洗政策含未知字段')
    if type(policy.get('method')) is not int or policy['method'] not in (0,1,2):
        raise ValidationError('必须显式选择BDL方法0/1/2')
    ids={t.trace_id for t in traces.records}
    if not isinstance(policy.get('limits',{}),dict) or set(policy.get('limits',{})) - ids:
        raise ValidationError('检出限必须精确定位当前trace')
    for t in traces.records:
        if t.formula is not None:
            continue
        d=detect_bdl(t.raw_text)
        if d.token_type=='less_than' and d.detection_limit is not None and not math.isfinite(d.detection_limit):
            raise ValidationError('原始数值界限非有限数；不得产生替代值')
        meaning=(interpretations or {}).get(t.trace_id,{}).get('meaning')
        if policy['method']==0 and (d.token_type in ('nd_en','nd_zh') or
                                   (d.token_type=='dash' and meaning=='nd')):
            raise ValidationError('ND禁止方法0；请选择方法1/2，无有效限值时保持缺失')
    for tid, item in policy.get('limits',{}).items():
        limit=item.get('value') if isinstance(item,dict) else None
        if type(limit) not in (int,float) or not math.isfinite(limit) or limit<=0:
            raise ValidationError('检出限必须是有限正数')
        if item.get('limit_type') not in ('MDL','LOD','LOQ','MQL','RL','unknown'):
            raise ValidationError('请保留界限类型，不得混用DL/LOQ/RL')

def _issue(t, kind, text):
    return CleaningIssue(kind,text,t.trace_id,t.sample_id,t.ion,t.sheet,t.cell_address,
                         'error',True)

def apply_cleaning_policy(traces, policy, *, batch_id, unit_values=None, unit_actors=None,
                          unit_times=None, interpretations=None, mapping_report=None):
    interpretations=interpretations or {}
    validate_cleaning_policy(traces,policy,interpretations)
    units=unit_values or {}
    base=BaseScanMaterial(clean_records(traces,bdl_method=1,batch_id=batch_id,
        unit_status={t.ion:'confirmed' if t.ion in units else 'missing' for t in traces.records},
        unit_confirmed_values=units,unit_confirmed_by=unit_actors,unit_confirmed_at=unit_times,
        mapping_report=mapping_report,detection_report=None))
    records, decisions, states=[],[],[]
    changed=set()
    new_issues=[]
    for t,r in zip(traces.records,base.result.records,strict=True):
        d=detect_bdl(t.raw_text)
        note=interpretations.get(t.trace_id,{})
        meaning=note.get('meaning')
        branch='formula' if t.formula is not None else 'ordinary'
        state='marker_unresolved'
        out=replace(r)
        effective_limit=None
        if t.formula is None:
            if not t.raw_text.strip():
                branch,state='missing','missing'
            elif d.token_type=='dash':
                branch={'missing':'missing','not_applicable':'not_applicable','nd':'nd'}.get(meaning,'dash_unresolved')
                state={'missing':'missing','not_applicable':'not_applicable'}.get(branch,'marker_unresolved')
            elif d.token_type in ('nd_en','nd_zh'):
                branch='nd'
            elif d.token_type=='less_than':
                branch='numeric_bdl'
            elif d.token_type=='unknown_limit':
                branch='unknown_limit'
            elif t.parse_status=='non_numeric':
                branch='non_numeric'
            elif t.parsed_value is not None and (not math.isfinite(t.parsed_value) or t.parsed_value<0):
                branch='invalid_numeric'
            else:
                state='detected_quantified'
            if meaning=='invalid_result':
                branch,state='invalid_result','invalid_result'
            elif meaning=='detected_below_quantification':
                state='detected_below_quantification'
            if branch in ('missing','dash_unresolved','not_applicable','invalid_result'):
                changed.add(t.trace_id)
                kind='EMPTY_VALUE' if branch=='missing' else 'MARKER_UNRESOLVED' if branch=='dash_unresolved' else None
                out=replace(r,parsed_value=t.parsed_value,analysis_value=None,is_bdl=False,is_bdl_replacement=False,
                    detection_limit=None,bdl_method=None,bdl_replacement_value=None,
                    value_type='empty' if branch=='missing' else 'non_numeric',
                    requires_confirmation=r.unit_status!='confirmed' or branch=='dash_unresolved',
                    issue_type=kind,issue_detail='请核实原表注' if branch=='dash_unresolved' else '无数值；原文保留')
                if kind:
                    new_issues.append(_issue(t,kind,out.issue_detail))
            elif branch in ('nd','numeric_bdl','unknown_limit'):
                changed.add(t.trace_id)
                external=policy.get('limits',{}).get(t.trace_id)
                if branch=='nd' and external:
                    # Service checks real evidence/scope; low-level entry also refuses provisional evidence.
                    if (external.get('review_state')=='user_confirmed' and external.get('evidence_refs')
                            and external.get('basis_type')!='temporary_inference'
                            and external.get('unit')==r.effective_unit and r.effective_unit is not None):
                        effective_limit=external['value']
                elif branch=='numeric_bdl':
                    effective_limit=d.detection_limit
                if effective_limit is not None and (not math.isfinite(effective_limit) or effective_limit<0):
                    effective_limit=None
                final_detection=BdlDetection(t.raw_text,True,
                    'unknown_limit' if branch=='unknown_limit' else 'less_than' if effective_limit is not None else 'nd_en',
                    effective_limit,effective_limit is not None,'应用政策；外部限值单独保留')
                value,reason=bdl_replacement_value(final_detection,policy['method'])
                if branch=='nd' and effective_limit is None:
                    value=None
                if meaning=='detected_below_quantification':
                    value=None  # qualifiers never manufacture an estimated concentration
                out=replace(r,is_bdl=True,parsed_value=float('nan'),detection_limit=effective_limit,
                    bdl_method=policy['method'],analysis_value=value,bdl_replacement_value=value,
                    is_bdl_replacement=value is not None,value_type='BDL_replacement' if value is not None else 'measured',
                    requires_confirmation=r.unit_status!='confirmed' or value is None,
                    issue_type=None if value is not None else 'UNPARSEABLE_BDL',
                    issue_detail='' if value is not None else '缺少有效界限或语义依据；不产生数值')
                if out.issue_type:
                    new_issues.append(_issue(t,out.issue_type,out.issue_detail))
                if branch=='nd' or meaning=='nd':
                    state='nondetect_limit_known' if effective_limit is not None else 'nondetect_limit_unknown'
                if meaning=='detected_below_quantification':
                    state='detected_below_quantification'
        records.append(out)
        decisions.append({'trace_id':t.trace_id,'policy_version':POLICY,'branch':branch,
            'method':policy['method'],'analysis_value':out.analysis_value,
            'external_limit':policy.get('limits',{}).get(t.trace_id),'interpretation':note})
        states.append({'trace_id':t.trace_id,'detection_state':state,
                       'marker_kind':branch,'evidence_refs':note.get('evidence_refs',[])})
    # Exact trace/type replacement only. Units, duplicates, formulas and unknown issues survive.
    issues=[i for i in base.result.issues if not (i.trace_id in changed and
            i.issue_type in ('UNPARSEABLE_BDL','EMPTY_VALUE'))]
    issues.extend(new_issues)
    result=CleaningResult(tuple(records),tuple(issues),base.result.units,policy['method'],batch_id,
                          base.result.combined_columns)
    validate_final(result,decisions,base.result)
    report=DetectionReport()
    report.extend(traces.duplicates)
    for issue in issues:
        if issue.requires_confirmation:
            item=ConfirmationItem.from_issue(issue)
            if issue.trace_id:
                item=replace(item,event_id='prep-'+fingerprint({'trace':issue.trace_id,'kind':issue.issue_type,
                    'source':traces.file_sha256,'policy':POLICY}))
            report.add(item)
    return CleaningArtifact(result,report,tuple(decisions),tuple(states))

def validate_final(result,decisions,base=None):
    if not isinstance(result,CleaningResult) or result is base:
        raise ValidationError('基础扫描不能发布为最终结果')
    if len(result.records)!=len(decisions) or len({r.trace_id for r in result.records})!=len(result.records):
        raise ValidationError('清洗记录与政策凭据数量不一致')
    if {r.trace_id for r in result.records}!={d['trace_id'] for d in decisions}:
        raise ValidationError('清洗记录与政策凭据身份不一致')
    for r,d in zip(result.records,decisions,strict=True):
        if r.trace_id!=d['trace_id'] or r.analysis_value!=d['analysis_value']:
            raise ValidationError('清洗值与政策凭据不一致')
        if d['branch'] in ('missing','dash_unresolved','not_applicable','invalid_result') and (
                r.analysis_value is not None or r.is_bdl or r.is_bdl_replacement or r.detection_limit is not None
                or r.bdl_method is not None or r.bdl_replacement_value is not None):
            raise ValidationError('无数值分支被错误赋值')
        if d['branch'] in ('nd','numeric_bdl','unknown_limit'):
            if not r.is_bdl or r.bdl_method!=d['method'] or d['method']!=result.bdl_method:
                raise ValidationError('BDL记录与政策方法不一致')
            meaning=d['interpretation'].get('meaning')
            expected=None
            if d['branch']!='unknown_limit' and meaning!='detected_below_quantification' and r.detection_limit is not None:
                expected=0.0 if d['method']==0 else r.detection_limit/(2 if d['method']==1 else 1)
            if d['branch']=='nd' and d['method']==0:
                raise ValidationError('ND禁止方法0')
            if (r.analysis_value!=expected or r.bdl_replacement_value!=expected
                    or r.is_bdl_replacement is not (expected is not None)):
                raise ValidationError('BDL记录与限值算法不一致')
        if base is not None and any(r is original for original in base.records):
            raise ValidationError('基础扫描记录实例泄漏')
