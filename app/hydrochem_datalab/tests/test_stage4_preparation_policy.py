"""Application policy regression against the real frozen parsing/cleaning core."""
from dataclasses import replace
import pytest
from trace import CellTrace, TraceTable
from application.cleaning_policy import apply_cleaning_policy, validate_cleaning_policy
from application.errors import ValidationError

def traces(raws):
    records=[]
    for row,raw in enumerate(raws,2):
        try:
            value=float(raw)
            status='numeric'
        except (TypeError,ValueError):
            value=None
            status='empty' if raw is None or not str(raw).strip() else 'non_numeric'
        records.append(CellTrace('a'*12+f':Sheet1!B{row}',f'S{row}','Na','Sheet1',row,2,'B',f'B{row}',
            '' if raw is None else str(raw),value,status,None,'Na','manual',None,None))
    return TraceTable(tuple(records),file_sha256='a'*64)

@pytest.mark.parametrize('raw',[None,'','   ','—','–','−','-','--','---','/','／','－'])
@pytest.mark.parametrize('method',[0,1,2])
def test_missing_and_undefined_dash_never_become_numbers(raw,method):
    artifact=apply_cleaning_policy(traces([raw]),{'method':method},batch_id='b')
    r=artifact.result.records[0]
    assert r.analysis_value is None and not r.is_bdl and not r.is_bdl_replacement
    assert r.parsed_value is None
    assert artifact.detection_states[0]['detection_state']==('missing' if raw is None or not raw.strip() else 'marker_unresolved')
    assert artifact.policy_decisions[0]['branch']==('missing' if raw is None or not raw.strip() else 'dash_unresolved')

@pytest.mark.parametrize('raw',['ND','nd','N.D.','N.D','N/D','not detected','non-detect','non detect','未检出','未测出','低于检出限','低于检测限'])
def test_nd_zero_rejected_even_direct_entry(raw):
    with pytest.raises(ValidationError,match='ND禁止'):
        apply_cleaning_policy(traces([raw]),{'method':0},batch_id='b')

@pytest.mark.parametrize('method',[1,2])
def test_nd_no_limit_stays_empty_and_numeric_bdl_uses_selected_method(method):
    a=apply_cleaning_policy(traces(['ND','<0.05','<检出限','0']),{'method':method},batch_id='b')
    assert [r.analysis_value for r in a.result.records]==[None,0.025 if method==1 else 0.05,None,0]
    assert a.detection_states[1]['detection_state']=='marker_unresolved'

@pytest.mark.parametrize('raw',['ND.','未测','<DL','<LOD'])
def test_unknown_tokens_not_silently_nd(raw):
    a=apply_cleaning_policy(traces([raw]),{'method':0},batch_id='b')
    assert not a.result.records[0].is_bdl
    assert a.result.records[0].analysis_value is None
    assert any(i.issue_type=='NON_NUMERIC_VALUE' for i in a.result.issues)

@pytest.mark.parametrize('meaning,state,bdl',[('missing','missing',False),('not_applicable','not_applicable',False),('nd','nondetect_limit_unknown',True)])
def test_formal_dash_interpretation_separate_from_raw(meaning,state,bdl):
    t=traces(['—']);original=t.records[0]
    a=apply_cleaning_policy(t,{'method':1},batch_id='b',interpretations={original.trace_id:{'meaning':meaning}})
    assert a.result.records[0].is_bdl is bdl
    assert a.detection_states[0]['detection_state']==state
    assert t.records[0] is original and original.raw_text=='—'
    assert any(i.issue_type=='UNIT_MISSING' for i in a.result.issues)
    if not bdl:
        assert not any(i.issue_type=='UNPARSEABLE_BDL' for i in a.result.issues)

def test_formal_dash_nd_blocks_method_zero():
    t=traces(['—'])
    with pytest.raises(ValidationError):
        validate_cleaning_policy(t,{'method':0},{t.records[0].trace_id:{'meaning':'nd'}})

@pytest.mark.parametrize('method,expected',[(1,0.1),(2,0.2)])
def test_nd_formal_limit_matches_unit_and_actual_method(method,expected):
    t=traces(['ND']);tid=t.records[0].trace_id
    limit={'value':0.2,'unit':'mg/L','limit_type':'LOD','review_state':'user_confirmed',
           'basis_type':'laboratory_statement','evidence_refs':[{'evidence_id':'test'}]}
    a=apply_cleaning_policy(t,{'method':method,'limits':{tid:limit}},batch_id='b',unit_values={'Na':'mg/L'})
    assert a.result.records[0].analysis_value==expected
    assert a.detection_states[0]['detection_state']=='nondetect_limit_known'
    limit['unit']='meq/L'
    a=apply_cleaning_policy(t,{'method':method,'limits':{tid:limit}},batch_id='b',unit_values={'Na':'mg/L'})
    assert a.result.records[0].analysis_value is None

def test_formula_priority_does_not_turn_formula_text_nd_into_missing():
    t=traces(['—'])
    t=replace(t,records=(replace(t.records[0],formula='="—"'),))
    a=apply_cleaning_policy(t,{'method':0},batch_id='b')
    assert a.result.records[0].value_type=='formula_derived'
    assert any(i.issue_type=='FORMULA_DERIVED' for i in a.result.issues)

def test_final_validation_rejects_method_drift():
    from application.cleaning_policy import validate_final
    a=apply_cleaning_policy(traces(['<0.05']),{'method':1},batch_id='b')
    bad=replace(a.result,records=(replace(a.result.records[0],bdl_method=2),))
    with pytest.raises(ValidationError,match='方法不一致'):
        validate_final(bad,a.policy_decisions)

def test_nonfinite_numeric_limit_rejected_before_scan():
    with pytest.raises(ValidationError,match='非有限'):
        apply_cleaning_policy(traces(['<1e9999']),{'method':0},batch_id='b')
