import copy
from dataclasses import replace
import pytest
from openpyxl import Workbook
from formula_pairing import PairingReport,PairingIssue
from application.calculation_workflow import link_pairing,check_links
from application.calculation_codecs import pack_pairing,load_pairing
from application.preparation_codecs import pack_report,load_report
from application.calculation_service import CalculationService
from application.errors import ValidationError
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import make_project,body_for,command,review,GOLD,IONS,calculate,current


def link_fixture():
    sha='a'*64
    report=PairingReport((),(),(),(
        PairingIssue('one','FORMULA_MISMATCH','第一个问题',sheet='修正后地下水',sample_id='A',ion='Ca',
            cells=('B2','B2'),trace_ids=(sha[:12]+':地下水!B2',sha[:12]+':修正后地下水!B2')),
        PairingIssue('two','FORMULA_MISMATCH','第二个同key问题',sheet='修正后地下水',sample_id='A',ion='Ca')))
    context=dict(project_id='p',batch_id='b',source_sha=sha,generation_id='g',input_fp='i')
    links,detect=link_pairing(report,**context)
    artifact={'value':pack_pairing(report),'links':links,'link_context':context}
    return report,detect,artifact


def test_same_legacy_key_distinct_events_and_cross_sheet_coordinates_roundtrip():
    report,detect,artifact=link_fixture()
    assert len(detect.items)==2 and detect.items[0].key()==detect.items[1].key()
    assert detect.items[0].event_id!=detect.items[1].event_id
    assert {x['sheet'] for x in artifact['links'][0]['qualified_cells']}=={'地下水','修正后地下水'}
    assert check_links(artifact,load_report(pack_report(detect))).issues==report.issues
    assert load_pairing(pack_pairing(report)).to_dict()==report.to_dict()


@pytest.mark.parametrize('damage',['missing','double','anonymous','wrong_source','wrong_state'])
def test_missing_multiple_or_anonymous_links_block_without_clearing_other_issues(damage):
    report,detect,artifact=link_fixture()
    if damage=='missing': detect.items.pop()
    elif damage=='double': detect.items.append(detect.items[0])
    elif damage=='anonymous': detect.items[0]=replace(detect.items[0],event_id=None)
    elif damage=='wrong_source': artifact['links'][0]['key']['source_sha256']='b'*64
    else: detect.items[0]=replace(detect.items[0],resolved=True)
    before=copy.deepcopy(detect)
    with pytest.raises(ValidationError): check_links(artifact,detect)
    assert detect==before


def test_single_pair_confirmation_does_not_clear_second_same_key():
    report,detect,artifact=link_fixture()
    item=detect.items[0]
    report.confirm('one',confirmed_by='人工测试者',rationale='逐项核对真实依据')
    assert detect.mark_resolved(sheet=item.sheet,sample_id=item.sample_id,ion=item.ion,
        error_type=item.error_type,event_id=item.event_id,confirmed_by='人工测试者',note='逐项核对真实依据')
    artifact['value']=pack_pairing(report)
    assert check_links(artifact,detect).unresolved_issues[0].issue_id=='two'
    assert not detect.items[1].resolved


def paired_project(runtime, formula=False):
    path=runtime/'配对 原件.xlsx'; book=Workbook();book.remove(book.active)
    for name in ['地下水','修正后地下水']:
        s=book.create_sheet(name);s.append(['样品编号',*[i+' (mg/L)' for i in IONS]])
        s.append(['A',*GOLD])
        if formula and name == '修正后地下水':
            s.cell(2, 2, "='地下水'!B2*1")
    book.save(path)
    if formula:
        # Supply an explicit synthetic cache; no formula engine and no user file.
        from tests.test_formula_pairing import _set_formula_cache
        _set_formula_cache(path, '修正后地下水', 'B2', 100)
    svc=CalculationService.create_project(runtime/'双表 配对项目',actor='独立测试者',command_id=command())
    bids=[]
    for name in book.sheetnames:
        bid=command(); svc.register_source(path,batch_id=bid,command_id=command(),expected_revision=svc.get_project_view().revision_id)
        svc.parse_source(bid,name,command_id=command(),expected_revision=svc.get_project_view().revision_id)
        body = body_for(svc, bid)
        if formula:
            evidence = {'evidence_id': command(), 'evidence_kind': 'laboratory_statement',
                **svc.get_evidence_source_info(bid, 'batch_source'),
                'applies_to': {'source_sha256': svc.get_import_view(bid)['snapshot']['file_sha256'],
                              'sheet': name, 'columns': list(range(2, 11)), 'rows': [2]},
                'original_excerpt': '独立合成公式与缓存来源核对，不代表用户实表确认',
                'source_locator': {'description': name+'!B2:J2'}}
            body['evidence_records'] = [evidence]
            if name == '修正后地下水':
                body['declarations']['2']['source_nature_selection'] = 'formula_derived'
                for rr in body['reviews']:
                    if rr['target'] == {'axis': 'source_nature', 'column': 2}:
                        rr['evidence_refs'] = [{k: evidence[k] for k in ('evidence_id', 'source_sha256', 'source_locator')}]
        svc.save_mapping_review(bid,body,command_id=command(),expected_revision=svc.get_project_view().revision_id)
        svc.build_trace_artifact(bid,command_id=command(),expected_revision=svc.get_project_view().revision_id)
        svc.run_cleaning(bid,{'method':1},command_id=command(),expected_revision=svc.get_project_view().revision_id)
        bids.append(bid)
    return svc,bids


def test_service_single_pair_confirmation_keeps_source_issues_and_is_idempotent(runtime):
    svc, bids = paired_project(runtime, formula=True); bid = bids[1]
    svc.run_pairing(bid, {'peer_batch_ids': [bids[0]], 'tolerance': .01}, command_id=command(),
                    expected_revision=svc.get_project_view().revision_id)
    pair = current(svc, bid, 'pairing')
    assert pair['status'] == 'awaiting_confirmation' and len(pair['links']) == 1
    link = pair['links'][0]
    rr = {**review(), 'evidence_refs': svc.get_analysis_view(bid)['evidence_options']}
    ref = {'generation_id': pair['link_context']['generation_id'], 'event_id': link['event_id']}
    saved = svc.confirm_pairing_issue(bid, ref, rr, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert current(svc, bid, 'pairing')['status'] == 'completed'
    source_items = svc.get_analysis_view(bid)['source_issues']
    assert {'FORMULA_DERIVED', 'FORMULA_SOURCE_PENDING'} <= {x['error_type'] for x in source_items if not x['resolved']}
    assert calculate(svc, bid, {'branch': 'corrected'}).outcome == 'blocked'
    before = svc.query_audit()
    assert svc.confirm_pairing_issue(bid, ref, rr, command_id=command(), expected_revision=svc.get_project_view().revision_id).reused
    assert before == svc.query_audit()
    assert svc.get_project_view().writes_allowed
    end = next(e for e in before if e['object_id'] == saved.object_id and e['event_type'] == 'manual_confirmation_recorded')
    assert end['sample_ids'] == ['A'] and end['batch_id'] == bid


def test_source_summary_confirmations_require_full_evidence_and_remain_individual(runtime):
    svc, bids = paired_project(runtime, formula=True); bid = bids[1]
    items = [i for i in svc.get_analysis_view(bid)['source_issues'] if not i['resolved']]
    assert len(items) == 2
    rr = {**review(), 'evidence_refs': [r for r in svc.get_analysis_view(bid)['evidence_options']
        if r['source_locator']['description'].startswith('修正后')]}
    before = svc.query_audit()
    with pytest.raises(ValidationError, match='真实正式依据'):
        svc.confirm_analysis_issue(bid, items[0]['event_id'], review(), command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert before == svc.query_audit()
    svc.confirm_analysis_issue(bid, items[0]['event_id'], rr, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert sum(not i['resolved'] for i in svc.get_analysis_view(bid)['source_issues']) == 1
    assert calculate(svc, bid).outcome == 'blocked'
    svc.confirm_analysis_issue(bid, items[1]['event_id'], rr, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    assert calculate(svc, bid).outcome == 'published'
    from application.calculation_codecs import load_verified
    assert load_verified(current(svc, bid)['value']).cbe.loc['A','cbe_pct'] == pytest.approx(-1.1786, abs=.0001)
    before = svc.query_audit()
    assert svc.confirm_analysis_issue(bid, items[0]['event_id'], rr, command_id=command(), expected_revision=svc.get_project_view().revision_id).reused
    assert before == svc.query_audit()
    assert CalculationService.open_project(svc.repository.root, actor='独立复查').get_project_view().writes_allowed


def test_real_pairing_compatible_corrected_calculation_and_peer_invalidation(runtime):
    svc,bids=paired_project(runtime);bid=bids[1]
    result=svc.run_pairing(bid,{'peer_batch_ids':[bids[0]],'tolerance':.01},command_id=command(),expected_revision=svc.get_project_view().revision_id)
    assert current(svc,bid,'pairing')['status']=='completed'
    assert calculate(svc,bid,{'branch':'corrected'}).outcome=='published'
    svc.confirm_unit(bids[0],{'column':2,'unit':'mmol/L'},review(),command_id=command(),expected_revision=svc.get_project_view().revision_id)
    assert current(svc,bid,'pairing')['status']=='invalidated'
    assert current(svc,bid)['status']=='invalidated'


def test_mismatched_scope_blocked_before_intent(runtime):
    svc,bids=paired_project(runtime);bid=bids[1]
    body=body_for(svc,bid);body['column_fields']['2']='Cl';body['column_fields']['7']='Na'
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    svc.build_trace_artifact(bid,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    before=svc.query_audit()
    with pytest.raises(ValidationError,match='不一致'):
        svc.run_pairing(bid,{'peer_batch_ids':[bids[0]],'tolerance':.01},command_id=command(),expected_revision=svc.get_project_view().revision_id)
    assert svc.query_audit()==before
