"""Bulk declarations must use real saved objects and the existing audit chain."""
import copy
from pathlib import Path

import pytest
from openpyxl import Workbook

from application.bulk_preparation import (bulk_review, declaration_rows, mapping_body,
    meq_rows, prepare_numeric_inputs, structure_review)
from application.calculation_reference_view import ReferenceCalculationService
from application.errors import StaleRevisionError, ValidationError
from application.storage import file_sha256
from tests.test_stage4_calculation_inputs import GOLD, IONS, command, review
from tests.test_stage4_foundations import runtime
from tests.test_stage4_non_ion_references import make_reference_project


def unknown_project(runtime, *, rows=None):
    raw=runtime/'批量 中文原始.xlsx'; book=Workbook(); sheet=book.active; sheet.title='地下水'
    fields=[*IONS,'TDS','pH','EC','TEMP']
    sheet.append(['样品编号',*fields])
    for row in rows or [['A',*GOLD,700,7.2,920,18],['B',*GOLD,710,7.3,930,19]]:
        sheet.append(row)
    book.save(raw)
    svc=ReferenceCalculationService.create_project(runtime/'批量 独立项目',actor='独立测试者',command_id=command())
    svc.register_source(raw,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid,'地下水',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':sheet.max_row,'sample_column':1,'unit_row':None},
          'column_fields':{'1':None,**{str(c):metric for c,metric in enumerate(fields,2)}},'conflict_selections':{},
          'extra_excluded_rows':[],'exclusions_acknowledged':True}
    svc.save_mapping_review(bid,structure_review(svc.preview_preparation(bid,body)),command_id=command(),expected_revision=svc.get_project_view().revision_id)
    return svc,bid,raw


def payload(svc, bid, unit='mg/L', nature='measured', columns=None):
    prep = svc.get_preparation_view(bid)['preparation']
    declarations = [d for d in prep['input_declarations'] if d['column_role'] == 'input']
    columns = columns if columns is not None else [d['column_index'] for d in declarations]
    refs = {'TDS': 'mg/L', 'EC': 'µS/cm', 'pH': '无量纲', 'TEMP': '°C'}
    units = {d['column_index']: refs.get(d['metric_selection'], unit)
             for d in declarations if d['column_index'] in columns}
    return bulk_review(prep, columns, units, nature)


def submit(svc, bid, body):
    return svc.save_mapping_review(bid, body, command_id=command(), expected_revision=svc.get_project_view().revision_id)


def test_bulk_all_axes_one_commit_preserves_reference_units_and_audit(runtime):
    svc, bid, raw = unknown_project(runtime)
    original = file_sha256(raw)
    before = svc.query_audit()
    result = submit(svc, bid, payload(svc, bid))
    data = svc.get_preparation_view(bid)
    inputs = [d for d in data['preparation']['input_declarations'] if d['column_role'] == 'input']
    assert len(inputs) == 13
    assert all(d['effective']['source_nature'] == 'measured' for d in inputs)
    assert [d['effective']['unit'] for d in inputs[-4:]] == ['mg/L', '无量纲', 'µS/cm', '°C']
    new_reviews = data['preparation']['review_records'][-26:]
    assert len({r['review_id'] for r in new_reviews}) == 26
    assert all(r['review_state'] == 'user_confirmed' and r['basis_type'] == 'user_formal_review' for r in new_reviews)
    new_events = svc.query_audit()[len(before):]
    assert [e['event_type'] for e in new_events] == ['manual_confirmation_started', 'manual_confirmation_recorded']
    assert result.revision_id == data['revision_id'] and file_sha256(raw) == original


@pytest.mark.parametrize('unit,ca', [('mg/L', 60 / 40.078 * 2), ('mmol/L', 120), ('meq/L', 60)])
def test_real_conversion_reopen_and_repeated_next_is_read_only(runtime, unit, ca):
    svc, bid, raw = unknown_project(runtime)
    submit(svc, bid, payload(svc, bid, unit))
    revision, preview = prepare_numeric_inputs(svc, bid, expected_revision=svc.get_project_view().revision_id)
    assert preview['ready']
    rows = meq_rows(preview)
    assert set(rows[0]) == {'样品编号', *IONS}
    assert rows[0]['Ca'] == pytest.approx(ca)
    # The frozen Ion table specifies Na=22.990; preserve that contract.
    assert rows[0]['Na'] == pytest.approx(100 / 22.990 if unit == 'mg/L' else 100)
    assert preview['source']['data'][0] == GOLD
    assert all(p['file_sha256'] == file_sha256(raw) and p['cell'] for p in preview['provenance'])
    audit = svc.query_audit()
    reopened = ReferenceCalculationService.open_project(svc.repository.root, actor='重开核对者')
    again_revision, again = prepare_numeric_inputs(reopened, bid, expected_revision=revision)
    assert again_revision == revision and again['meq'] == preview['meq']
    assert reopened.query_audit() == audit


def test_unknowns_no_defaults_or_false_formal_upgrade(runtime):
    svc, bid, _ = unknown_project(runtime)
    prep = svc.get_preparation_view(bid)['preparation']; rev = svc.get_project_view().revision_id
    audit = svc.query_audit()
    with pytest.raises(ValidationError, match='尚未明确'):
        bulk_review(prep, [2], {2: None})
    with pytest.raises(ValidationError, match='正式确认全部'):
        prepare_numeric_inputs(svc, bid, expected_revision=rev)
    assert svc.query_audit() == audit and svc.get_project_view().revision_id == rev


def test_selected_scope_only_and_partial_unit_declaration_does_not_confirm_source(runtime):
    svc, bid, _ = unknown_project(runtime)
    prep = svc.get_preparation_view(bid)['preparation']
    # Change a single candidate, leaving the other columns' unknown units intact.
    submit(svc, bid, bulk_review(prep, [2], {2: 'mg/L'}))
    now = svc.get_preparation_view(bid)['preparation']['input_declarations']
    selected = next(d for d in now if d['column_index'] == 2)
    assert selected['effective']['unit'] == 'mg/L'
    assert all(d['effective']['unit'] is None for d in now if d['column_role'] == 'input' and d['column_index'] != 2)


@pytest.mark.parametrize('metric,unit', [('TDS','meq/L'),('pH','mg/L'),('EC','meq/L'),('TEMP','mmol/L')])
def test_non_ion_never_uses_ion_unit(runtime, metric, unit):
    svc, bid, _ = unknown_project(runtime)
    prep=svc.get_preparation_view(bid)['preparation']
    col=next(d['column_index'] for d in prep['input_declarations'] if d['metric_selection']==metric)
    with pytest.raises(ValidationError, match='单位不适用'):
        bulk_review(prep, [col], {col: unit})


def test_known_formula_cannot_be_asserted_measured_and_units_can_save_separately(runtime):
    rows=[['A', '=1+2', *GOLD[1:], 700, 7.2, 920, 18]]
    # Build a formula source without formally marking the formula measured.
    raw=runtime/'公式 原始.xlsx'; book=Workbook(); s=book.active; s.title='地下水'
    s.append(['样品编号', *IONS]); s.append(rows[0][:10]); book.save(raw)
    svc=ReferenceCalculationService.create_project(runtime/'公式 独立项目',actor='公式核对者',command_id=command())
    svc.register_source(raw, command_id=command(), expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid,'地下水',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    settings={'header_row':1,'data_start_row':2,'data_end_row':2,'sample_column':1,'unit_row':None}
    body={'settings':settings,'column_fields':{'1':None,**{str(i):ion for i,ion in enumerate(IONS,2)}},
          'conflict_selections':{},'extra_excluded_rows':[],'exclusions_acknowledged':True}
    submit(svc,bid,structure_review(svc.preview_preparation(bid,body)))
    prep=svc.get_preparation_view(bid)['preparation']; before=svc.query_audit()
    with pytest.raises(ValidationError,match='含公式'):
        bulk_review(prep,[2],{2:'mg/L'},'measured')
    with pytest.raises(ValidationError,match='实际依据'):
        bulk_review(prep,[2],{2:'mg/L'},'formula_derived')
    assert svc.query_audit()==before
    submit(svc,bid,bulk_review(prep,[2],{2:'mg/L'}))
    declaration=next(d for d in svc.get_preparation_view(bid)['preparation']['input_declarations'] if d['column_index']==2)
    assert declaration['effective']=={'metric':'Na','unit':'mg/L','source_nature':None}


@pytest.mark.parametrize('token', ['ND','<检出限','<0.05','—','',None])
def test_fast_path_routes_all_detection_markers_without_cleaning_or_zero(runtime, token):
    svc,bid,_=unknown_project(runtime,rows=[['A',token,*GOLD[1:],700,7.2,920,18]])
    submit(svc,bid,payload(svc,bid))
    before=svc.get_preparation_view(bid)['preparation']['artifacts']
    with pytest.raises(ValidationError,match='快捷路径'):
        prepare_numeric_inputs(svc,bid,expected_revision=svc.get_project_view().revision_id)
    after=svc.get_preparation_view(bid)['preparation']['artifacts']
    assert 'cleaning' not in before and 'cleaning' not in after


def test_stale_revision_rejected_without_audit_or_overwrite(runtime):
    svc,bid,_=unknown_project(runtime); old=svc.get_project_view().revision_id
    stale=payload(svc,bid); submit(svc,bid,stale)
    revision=svc.get_project_view().revision_id; audit=svc.query_audit()
    with pytest.raises(StaleRevisionError):
        svc.save_mapping_review(bid,stale,command_id=command(),expected_revision=old)
    with pytest.raises(StaleRevisionError):
        prepare_numeric_inputs(svc,bid,expected_revision=old)
    assert svc.get_project_view().revision_id==revision and svc.query_audit()==audit


def test_identical_bulk_declarations_create_no_new_reviews(runtime):
    svc,bid,_=unknown_project(runtime); submit(svc,bid,payload(svc,bid))
    again=payload(svc,bid)
    assert again['reviews']==[] and again['declarations']=={}


def test_bulk_save_audit_failure_does_not_publish(runtime,monkeypatch):
    from audit_trail.adapter import AuditAdapter
    svc,bid,_=unknown_project(runtime); body=payload(svc,bid)
    before=(svc.repository.root/'current.json').read_bytes()
    def broken(*args,**kwargs): raise RuntimeError('independent injected audit failure')
    monkeypatch.setattr(AuditAdapter,'record',broken)
    with pytest.raises(Exception): submit(svc,bid,body)
    assert (svc.repository.root/'current.json').read_bytes()==before


def test_structure_payload_one_real_commit_and_reopen(runtime):
    raw=runtime/'中文 标准原始表.xlsx'; book=Workbook(); s=book.active; s.title='地下水'
    s.append(['样品编号',*IONS]);s.append(['A',*GOLD]);s.append([None,1,2]);book.save(raw)
    svc=ReferenceCalculationService.create_project(runtime/'标准 中文项目',actor='独立核对者',command_id=command())
    svc.register_source(raw,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid,'地下水',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':3,'sample_column':1,'unit_row':None},
          'column_fields':{'1':None,**{str(c):ion for c,ion in enumerate(IONS,2)}},'conflict_selections':{},
          'extra_excluded_rows':[],'exclusions_acknowledged':True}
    result=submit(svc,bid,structure_review(svc.preview_preparation(bid,body)))
    reopened=ReferenceCalculationService.open_project(svc.repository.root,actor='重开者')
    prep=reopened.get_preparation_view(bid)['preparation']
    assert len(prep['review_records'])==10 and prep['mapping']['included_rows']==[2]
    assert prep['mapping']['excluded_rows'][0]['row']==3
    assert all(d['effective']['unit'] is None for d in prep['input_declarations'])


def test_changed_unit_invalidates_prior_calculation_and_cannot_reuse_old_view(runtime):
    svc,bid,_=unknown_project(runtime);submit(svc,bid,payload(svc,bid))
    revision,preview=prepare_numeric_inputs(svc,bid,expected_revision=svc.get_project_view().revision_id)
    cbe=svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=revision)
    submit(svc,bid,payload(svc,bid,'mmol/L'))
    analysis=svc.get_analysis_view(bid)['analysis']
    assert analysis['artifacts'][cbe.object_id]['status']=='invalidated'
    with pytest.raises(StaleRevisionError):
        svc.preview_calculation_inputs(bid,expected_revision=revision)
