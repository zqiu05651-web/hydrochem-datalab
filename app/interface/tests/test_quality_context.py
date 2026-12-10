"""Frozen algorithms consume actual preparation outputs, including partial inputs."""
import copy
import math
import pytest
from test_quality_service import runtime, template, ready, prepared, qc, command
from quality_service import QualityService
from quality_codecs import load_quality, pack_quality
from application.preparation_codecs import unpack
from application.storage import file_sha256
from application.errors import ValidationError


def artifact(svc,bid,oid):
    return svc.get_project_view().state['batches'][bid]['quality']['artifacts'][oid]


def profile(svc,bid,*,references=None,water=None,state='user_confirmed'):
    return svc.save_quality_profile(bid,{'water_types':water or {},'references':references or {},
        'review_state':state,'reason':'独立测试中明确核对本次QC配置和适用范围'},
        command_id=command(),expected_revision=svc.get_project_view().revision_id)


def test_I02_no_cbe_allows_other_qc_and_MAD_not_assessable(ready):
    svc,bid,_=ready
    events=svc.query_audit();r=qc(svc,bid)
    a=artifact(svc,bid,r.object_id);report=load_quality(a['value'])
    context=unpack(a['context'],'qc_input_context')
    assert context['cbe_object_id'] is None
    assert context['mad_notice']=='不可评估：缺少已确认的水体类型。'
    assert any(f.rule_id=='cbe_status' and f.status=='not_assessable' for f in report.findings)
    assert any(f.rule_id=='ec_cation_ratio' and f.status=='not_assessable' for f in report.findings)
    assert not any(e['event_type']=='cbe_computation_started' for e in svc.query_audit()[len(events):])
    assert context['external_input_notice'] and context['external_input_authorizations']


def test_I01_existing_cbe_is_consumed_without_recalculation(ready):
    svc,bid,_=ready
    c=svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=svc.get_project_view().revision_id)
    state=copy.deepcopy(svc.get_project_view().state['batches'][bid]['analysis'])
    r=qc(svc,bid);a=artifact(svc,bid,r.object_id)
    assert unpack(a['context'],'qc_input_context')['cbe_object_id']==c.object_id
    assert svc.get_project_view().state['batches'][bid]['analysis']==state
    from application.calculation_codecs import load_verified
    cbe=load_verified(state['artifacts'][c.object_id]['value'])
    assert cbe.cbe.loc['A','cbe_pct']==pytest.approx(-1.1786,abs=.0001)


def test_U04_non_ions_are_available_but_TEMP_reference_only(ready):
    svc,bid,_=ready;view=svc.get_project_view()
    ctx,_=svc._context(view,bid,{'branch':'raw'})
    assert {'pH','EC','TDS'}<=set(ctx.data.columns)
    assert 'TEMP' not in ctx.data.columns
    assert ctx.data.loc['A','pH']==7.2 and ctx.units['pH']=='无量纲'
    assert len(ctx.metadata['references'])==8
    assert all(r['metric'] in ['TDS','pH','EC','TEMP'] for r in ctx.metadata['references'])
    assert len(ctx.metadata['ions'])==18
    assert all(r['metric'] not in ['pH','EC','TDS','TEMP'] for r in ctx.metadata['ions'])


def test_N00_exclusion_restore_invalidates_without_changing_raw(ready):
    svc,bid,raw=ready;before=file_sha256(raw);r=qc(svc,bid)
    refs=svc.get_quality_preflight(bid,expected_revision=r.revision_id)['context']['references']
    target=next(x for x in refs if x['metric']=='TDS' and x['sample_id']=='A')
    settings={'A|TDS':{'reference_id':target['reference_id'],'role':'nonindependent_derived','participates':False,
                       'reason':'明确该参考值来自本批离子计算，不作独立比较','evidence_refs':[]}}
    profile(svc,bid,references=settings)
    assert artifact(svc,bid,r.object_id)['status']=='invalidated'
    ctx,_=svc._context(svc.get_project_view(),bid,{'branch':'raw'})
    assert math.isnan(ctx.data.loc['A','TDS']) and ctx.metadata['rule_input_exclusions']
    assert next(x for x in ctx.metadata['references'] if x['reference_id']==target['reference_id'])['value']==700
    settings['A|TDS'].update(role='unknown',participates=True,reason='撤销排除并恢复为独立性未知的数值筛查')
    profile(svc,bid,references=settings)
    current=svc.get_project_view();ctx,_=svc._context(current,bid,{'branch':'raw'})
    assert ctx.data.loc['A','TDS']==700
    assert artifact(svc,bid,r.object_id)['status']=='invalidated'
    assert qc(svc,bid).object_id!=r.object_id
    assert file_sha256(raw)==before


def test_U03_partial_and_provisional_water_types(ready):
    svc,bid,_=ready
    profile(svc,bid,water={'A':'地下水'},state='provisional')
    ctx,_=svc._context(svc.get_project_view(),bid,{'branch':'raw'})
    assert ctx.metadata['water_types']=={}
    profile(svc,bid,water={'A':'地下水'})
    ctx,_=svc._context(svc.get_project_view(),bid,{'branch':'raw'})
    assert ctx.metadata['water_types']=={'A':'地下水'}
    assert ctx.metadata['mad_notice']


@pytest.mark.parametrize('token',['ND','<0.05','<检出限','—','',0])
def test_I04_BDL_does_not_change_original_policy(runtime,token):
    svc,bid,raw=prepared(runtime,token=token)
    before=file_sha256(raw)
    upstream=copy.deepcopy(svc.get_project_view().state['batches'][bid]['preparation'])
    r=qc(svc,bid);ctx=unpack(artifact(svc,bid,r.object_id)['context'],'qc_input_context')
    item=next(x for x in ctx['ions'] if x['sample_id']=='B' and x['metric']=='Na')
    if token == 0:
        assert item['analysis_value']==0 and item['eligibility']=='eligible'
    elif token == '<0.05':
        assert item['analysis_value']==pytest.approx(.025) and item['eligibility']=='eligible'
        assert item['is_bdl_replacement'] and item['value_type']=='BDL_replacement'
    else:
        assert item['analysis_value'] is None and item['eligibility']!='eligible'
    assert svc.get_project_view().state['batches'][bid]['preparation']==upstream
    assert file_sha256(raw)==before


@pytest.mark.parametrize('config',[{'ph_warning_low':14},{'mad_min_samples':0},{'mad_z_threshold':float('nan')}])
def test_U02_invalid_config_fails_before_any_audit(ready,config):
    svc,bid,_=ready;before=svc.query_audit()
    with pytest.raises((ValidationError,ValueError)):
        qc(svc,bid,config=config)
    assert svc.query_audit()==before


def test_U01_codec_rejects_missing_fields_even_with_valid_digest(ready):
    from application.preparation_codecs import envelope
    svc,bid,_=ready;r=qc(svc,bid);report=load_quality(artifact(svc,bid,r.object_id)['value'])
    assert load_quality(pack_quality(report)).to_dict()==report.to_dict()
    data=report.to_dict();del data['known_limitations']
    with pytest.raises(ValidationError):load_quality(envelope('quality_report',data))
