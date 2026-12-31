"""Projection, per-axis dependencies and conservative batch invalidation."""
import copy
from collections import Counter
from uuid import uuid4
from . import importing
from .errors import ValidationError
from .confirmation_policy import fingerprint, formal
from .preparation_models import SCHEMA, FUTURE
from core.reporting_basis import detect_basis_suggestion

def empty():
    return {'schema':SCHEMA,'mapping_valid':False,'mapping':None,'input_declarations':[],
        'review_records':[],'evidence_records':[],'artifacts':{},'commands':{},
        'steps':{'traces':'not_started','cleaning':'not_started',**{k:'not_implemented' for k in FUTURE}},
        'invalidation_reasons':[],'duplicate_decisions':[],
        # Batch6 (N06): append-only manual corrections and confirmation revocations.
        # Legacy preparation snapshots lack these keys; readers must use .get defaults.
        'corrections':[],'revocations':[]}

def invalidate(prep,reason,*,traces=False):
    for key in ('traces','cleaning') if traces else ('cleaning',):
        if key in prep['artifacts']:
            prep['artifacts'][key]['status']='invalidated'
            prep['steps'][key]='invalidated'
    prep['invalidation_reasons'].append(reason)
    for key in FUTURE:
        prep['steps'][key]='not_implemented'

def mapping_candidate(snapshot,body):
    proposal=importing.propose(snapshot,body['settings'],column_fields=body.get('column_fields'))
    selected=body.get('conflict_selections',{})
    if not isinstance(selected,dict) or set(selected)-{c['field'] for c in proposal['conflicts']}:
        raise ValidationError('冲突选择含未知组')
    for c in proposal['conflicts']:
        value=selected.get(c['field'])
        if value is not None and (type(value) is not int or value not in (0,*c['columns'])):
            raise ValidationError('冲突必须逐组明确选真实列或全部参考')
    extra=body.get('extra_excluded_rows',[])
    if not isinstance(extra,list) or any(type(r) is not int or r not in proposal['included_rows'] for r in extra) or len(set(extra))!=len(extra):
        raise ValidationError('排除行必须来自当前真实样品候选')
    rows=[r for r in proposal['included_rows'] if r not in extra]
    conflict_fields={c['field'] for c in proposal['conflicts']}
    effective={c['field']:c['column'] for c in proposal['columns'] if c['field'] and
        (c['field'] not in conflict_fields or selected.get(c['field'])==c['column'])}
    sample=proposal['settings']['sample_column']
    counts=Counter(snapshot['cells'][r-1][sample-1]['raw_text'].strip() for r in rows) if sample else Counter()
    return {'settings':proposal['settings'],'column_fields':proposal['column_fields'],
        'conflict_selections':selected,'extra_excluded_rows':extra,'effective_columns':effective,
        'columns':proposal['columns'],'included_rows':rows,'excluded_rows':proposal['excluded_rows']+[
            {'row':r,'reason':'用户明确排除','values':[c['value'] for c in snapshot['cells'][r-1]]} for r in extra],
        'sample_ids':sorted(counts),'sample_row_count':len(rows),
        'duplicate_sample_ids':{k:v for k,v in counts.items() if v>1},
        'blockers':proposal['blockers']+(['尚有冲突未选择'] if set(selected)!=conflict_fields else [])+
                   ([] if rows else ['没有有效样品行']),
        'warnings':proposal['warnings'],'exclusions_acknowledged':body.get('exclusions_acknowledged') is True}

def declaration_defaults(snapshot,mapping,parse_fingerprint,previous):
    result=[]
    same_scope=bool(previous and previous.get('mapping') and
        previous['mapping']['settings']==mapping['settings'] and
        previous['mapping']['included_rows']==mapping['included_rows'])
    old={d['column_index']:d for d in previous.get('input_declarations',[])} if same_scope else {}
    for col in mapping['columns']:
        index=col['column']
        metric=next((k for k,v in mapping['effective_columns'].items() if v==index),None)
        cells=[snapshot['cells'][r-1][index-1] for r in mapping['included_rows']]
        evidence=[]
        if col['raw_unit']:
            evidence=[{'text':col['raw_unit'],'source':col['unit_source'],
                       'row':mapping['settings'].get('unit_row') if col['unit_source']=='unit_row' else mapping['settings']['header_row']}]
        d={'schema_version':1,'declaration_id':str(uuid4()),'source_file_sha256':snapshot['file_sha256'],
            'sheet':snapshot['sheet'],'column_index':index,'column_letter':col['letter'],
            'original_header':col['header'],'header_row':mapping['settings']['header_row'],
            'row_scope':list(mapping['included_rows']),'parse_fingerprint':parse_fingerprint,
            'column_role':'sample' if index==mapping['settings']['sample_column'] else 'input' if metric else 'reference',
            'metric_suggestion':col['frozen_match'],'metric_selection':metric,
            'unit_selection':None,'source_nature_selection':'unverified','raw_unit_evidence':evidence,
            # B2: 报告基准选择与表头证据（建议不代替正式声明；旧声明无此字段时按表头回退解析）
            'reporting_basis_selection':None,
            # R02: 表头明示基准与声明冲突时的显式覆盖理由（逐列留痕）。
            'reporting_basis_override_reason':None,
            'reporting_basis_suggestion':detect_basis_suggestion(col['header'],metric)[0],
            'raw_basis_evidence':([{'text':detect_basis_suggestion(col['header'],metric)[1],
                'source':'header','row':mapping['settings']['header_row']}]
                if detect_basis_suggestion(col['header'],metric)[1] else []),
            'axis_reviews':{},'source_observations':{'formula_rows':[r for r,c in zip(mapping['included_rows'],cells) if c['is_formula'] is True],
                'constant_rows':[r for r,c in zip(mapping['included_rows'],cells) if c['is_formula'] is False and c['raw_text'].strip()],
                'unknown_rows':[r for r,c in zip(mapping['included_rows'],cells) if c['is_formula'] is None]},
            'source_capabilities':{'formulas_available':snapshot['formulas_available']}}
        if index in old:
            d['unit_selection']=old[index]['unit_selection']
            d['source_nature_selection']=old[index]['source_nature_selection']
            d['reporting_basis_selection']=old[index].get('reporting_basis_selection')
            d['reporting_basis_override_reason']=old[index].get(
                'reporting_basis_override_reason')
            d['axis_reviews']=copy.deepcopy(old[index]['axis_reviews'])
            d['supersedes_declaration_id']=old[index]['declaration_id']
            if metric!=old[index]['metric_selection']:
                d['axis_reviews'].pop('metric',None)
                d['axis_reviews'].pop('unit',None)
                d['axis_reviews'].pop('reporting_basis',None)
                d['reporting_basis_selection']=None
                # 改指标后旧冲突理由失效，不得沿用到新指标。
                d['reporting_basis_override_reason']=None
        result.append(d)
    return result

def axis_target(declaration,axis):
    result={k:declaration[k] for k in ('source_file_sha256','sheet','column_index','row_scope','parse_fingerprint')}
    result['axis']=axis
    if axis in ('unit','reporting_basis'):
        result['metric_selection']=declaration['metric_selection']
    return result

def axis_value(d,axis):
    # .get: 旧项目声明缺少新轴字段时返回 None（未解析），不假装已声明。
    return d.get({'metric':'metric_selection','unit':'unit_selection',
        'source_nature':'source_nature_selection',
        'reporting_basis':'reporting_basis_selection'}[axis])

def effective_axis(d,axis,reviews):
    record=next((r for r in reviews if r['review_id']==d['axis_reviews'].get(axis)),None)
    if (formal(record) and record['target_ref']==axis_target(d,axis)
            and record['decision']==axis_value(d,axis)):
        return record['decision']
    return None

def semantic_declarations(declarations):
    # Object IDs are not semantic input. Each Review has independent dependencies.
    return [{k:v for k,v in d.items() if k not in ('declaration_id','supersedes_declaration_id','axis_reviews')}
            for d in declarations]

def structure_target(snapshot,mapping,parse):
    return {'axis':'structure','source_file_sha256':snapshot['file_sha256'],'sheet':snapshot['sheet'],
            'parse_fingerprint':parse,'mapping':{k:v for k,v in mapping.items() if k not in ('warnings','blockers')}}

def source_index(table):
    result=[]
    keys=sorted({(t.sample_id,t.ion) for t in table.records})
    unresolved={(d.sample_id,d.ion) for d in table.unresolved_duplicates}
    for sample,ion in keys:
        if (sample,ion) in unresolved:
            result.append({'sample_id':sample,'ion':ion,'selected_trace_id':None,'state':'awaiting_confirmation'})
        else:
            selected=table.query(sample,ion)
            result.append({'sample_id':sample,'ion':ion,'selected_trace_id':selected.trace_id if selected else None,
                           'state':'selected' if selected else 'explicitly_excluded'})
    return result
