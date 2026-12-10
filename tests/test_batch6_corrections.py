"""Batch6 / N06 契约测试：人工数值更正与撤销确认/撤销覆盖。

覆盖（用户 2026-12-08 解除后端锁定后新增的命令）：
- 更正以新 revision 落盘、审计事件留痕、旧 revision 与原件一字不变；
- 更正使清洗失效，按更正值重新清洗后下游 CBE 对象随依赖指纹失效；
- 同一单元格重复更正走 supersede 链，只有最新一条 active；
- 撤销单位确认（confirm_unit）/结构确认后效果回滚、审计记明被撤销的 command_id；
- 撤销重复确认（confirm_duplicates）后重复组恢复阻断；
- 理由为空/过短拒绝、expected_revision 冲突报 StaleRevisionError、重复撤销拒绝。

全部在临时目录的合成项目上完成，不触碰真实项目。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "app" / "interface"
BACKEND = ROOT / "app" / "hydrochem_datalab"
sys.path[:0] = [str(UI), str(BACKEND)]

from application.calculation_service import CalculationService  # noqa: E402
from application.calculation_workflow import artifact_current  # noqa: E402
from application.errors import StaleRevisionError, ValidationError  # noqa: E402
from application.preparation_codecs import load_report, load_traces  # noqa: E402
from application.preparation_service import PreparationService  # noqa: E402
from application.storage import file_sha256, read_json  # noqa: E402
from audit_trail.store import AuditStore  # noqa: E402
from core.duplicate_utils import duplicate_event_id  # noqa: E402
from trace import DuplicateSampleError  # noqa: E402


def command():
    return str(uuid4())


def review():
    return {'review_state': 'user_confirmed', 'basis_type': 'user_formal_review',
            'reason': '合成测试逐项核对', 'evidence_refs': []}


def _settings(snap):
    return {'header_row': 1, 'data_start_row': 2, 'data_end_row': snap['max_row'],
            'sample_column': 1, 'unit_row': None}


def make_prep_service(tmp_path, rows):
    raw = tmp_path / '原始.xlsx'
    book = Workbook(); sheet = book.active; sheet.title = '地下水'
    sheet.append(['名称', 'Na+', 'Cl-', 'TDS'])
    for row in rows:
        sheet.append(row)
    book.save(raw)
    svc = PreparationService.create_project(tmp_path / '项目', actor='测试操作者',
                                            command_id=command())
    svc.register_source(raw, command_id=command(),
                        expected_revision=svc.get_project_view().revision_id)
    batch = next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(batch, '地下水', command_id=command(),
                     expected_revision=svc.get_project_view().revision_id)
    snap = svc.get_import_view(batch)['snapshot']
    body = {'settings': _settings(snap), 'conflict_selections': {},
            'extra_excluded_rows': [], 'exclusions_acknowledged': True,
            'declarations': {}, 'reviews': [{'target': {'axis': 'structure'}, **review()}]}
    for col, metric in [(2, 'Na'), (3, 'Cl'), (4, 'TDS')]:
        for axis in ('metric', 'unit'):
            body['reviews'].append({'target': {'axis': axis, 'column': col}, **review()})
        body['declarations'][str(col)] = {'unit_selection': 'mg/L',
                                          'source_nature_selection': 'unverified'}
    svc.save_mapping_review(batch, body, command_id=command(),
                            expected_revision=svc.get_project_view().revision_id)
    svc.build_trace_artifact(batch, command_id=command(),
                             expected_revision=svc.get_project_view().revision_id)
    svc.run_cleaning(batch, {'method': 1}, command_id=command(),
                     expected_revision=svc.get_project_view().revision_id)
    return svc, batch, raw


def _record(svc, batch, sample, ion):
    view = svc.get_preparation_view(batch)
    return next(r for r in view['records']
                if r['sample_id'] == sample and r['ion'] == ion)


def _revision(svc):
    return svc.get_project_view().revision_id


# ---------------------------------------------------------------- correction

def test_correction_persists_audits_and_keeps_history(tmp_path):
    svc, batch, raw = make_prep_service(tmp_path, [['S1', 23, 35.5, 200],
                                                   ['S2', 24, 36, 210]])
    sha_before = file_sha256(raw)
    rec = _record(svc, batch, 'S1', 'Na')
    assert rec['analysis_value'] == 23.0
    old_revision = _revision(svc)
    old_manifest = read_json(svc.repository.root / 'revisions' / old_revision / 'manifest.json')
    audit_before = len(svc.query_audit(batch_id=batch))

    result = svc.correct_value(batch, {'trace_id': rec['trace_id'], 'new_value': 25.5,
                                       'reason': '实验室复测更正钠值'},
                               command_id=command(), expected_revision=old_revision)
    assert result.revision_id != old_revision
    view = svc.get_preparation_view(batch)
    prep = view['preparation']
    (corr,) = prep['corrections']
    assert corr['active'] and corr['corrected_value'] == 25.5
    assert corr['original_raw_text'] == '23' and corr['original_parsed_value'] == 23.0
    assert corr['sample_id'] == 'S1' and corr['ion'] == 'Na' and corr['reason']
    # 下游失效：清洗失效、追溯保持完成
    assert prep['artifacts']['cleaning']['status'] == 'invalidated'
    assert prep['artifacts']['traces']['status'] == 'completed'
    # 旧 revision 与原件一字不变
    assert read_json(svc.repository.root / 'revisions' / old_revision / 'manifest.json') == old_manifest
    assert not old_manifest['state']['batches'][batch]['preparation'].get('corrections')
    assert file_sha256(raw) == sha_before
    # 审计留痕且链完整
    events = svc.query_audit(batch_id=batch)
    assert len(events) > audit_before
    terminal = [e for e in events if e['details'].get('scope') == 'value_correction']
    assert terminal and terminal[-1]['details']['corrected_value'] == 25.5
    assert AuditStore(svc.repository.database_path).verify_audit_chain().valid
    # 重新清洗后更正值进入分析值
    svc.run_cleaning(batch, {'method': 1}, command_id=command(),
                     expected_revision=_revision(svc))
    assert _record(svc, batch, 'S1', 'Na')['analysis_value'] == 25.5


def test_correction_rejects_empty_reason_and_bad_value_without_writes(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    rec = _record(svc, batch, 'S1', 'Na')
    revision, audit = _revision(svc), svc.query_audit()
    for payload in ({'trace_id': rec['trace_id'], 'new_value': 1.0, 'reason': ''},
                    {'trace_id': rec['trace_id'], 'new_value': 1.0, 'reason': '短'},
                    {'trace_id': rec['trace_id'], 'new_value': -1.0, 'reason': '负值不允许提交'},
                    {'trace_id': rec['trace_id'], 'new_value': float('nan'), 'reason': '非有限值不允许'},
                    {'trace_id': 'missing', 'new_value': 1.0, 'reason': '目标单元格不存在'}):
        with pytest.raises(ValidationError):
            svc.correct_value(batch, payload, command_id=command(),
                              expected_revision=revision)
    assert _revision(svc) == revision and svc.query_audit() == audit


def test_correction_stale_revision_rejected(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    rec = _record(svc, batch, 'S1', 'Na')
    with pytest.raises(StaleRevisionError):
        svc.correct_value(batch, {'trace_id': rec['trace_id'], 'new_value': 1.0,
                                  'reason': '版本冲突应被拒绝'},
                          command_id=command(),
                          expected_revision='00000000-0000-0000-0000-000000000000')


def test_correction_supersede_chain(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    rec = _record(svc, batch, 'S1', 'Na')
    svc.correct_value(batch, {'trace_id': rec['trace_id'], 'new_value': 25.5,
                              'reason': '第一次复测更正'},
                      command_id=command(), expected_revision=_revision(svc))
    svc.run_cleaning(batch, {'method': 1}, command_id=command(),
                     expected_revision=_revision(svc))
    svc.correct_value(batch, {'trace_id': rec['trace_id'], 'new_value': 26.5,
                              'reason': '第二次复测再更正'},
                      command_id=command(), expected_revision=_revision(svc))
    prep = svc.get_preparation_view(batch)['preparation']
    first, second = prep['corrections']
    assert not first['active'] and first['superseded_by'] == second['correction_id']
    assert second['active'] and second['supersedes'] == first['correction_id']
    assert second['original_parsed_value'] == 23.0  # 原值永远来自追溯原件，不是上次更正值
    svc.run_cleaning(batch, {'method': 1}, command_id=command(),
                     expected_revision=_revision(svc))
    assert _record(svc, batch, 'S1', 'Na')['analysis_value'] == 26.5


def test_correction_invalidates_downstream_cbe(tmp_path):
    ions = ['Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F']
    gold = [100, 5, 60, 20, 300, 90, 80, 10, 1]
    raw = tmp_path / 'cbe.xlsx'
    book = Workbook(); sheet = book.active; sheet.title = '地下水'
    sheet.append(['样品编号', *ions])
    for row in [['A', *gold], ['B', 300, *gold[1:]]]:
        sheet.append(row)
    book.save(raw)
    svc = CalculationService.create_project(tmp_path / '计算项目', actor='测试操作者',
                                            command_id=command())
    svc.register_source(raw, command_id=command(), expected_revision=_revision(svc))
    bid = next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid, '地下水', command_id=command(), expected_revision=_revision(svc))
    snap = svc.get_import_view(bid)['snapshot']
    body = {'settings': {'header_row': 1, 'unit_row': None, 'data_start_row': 2,
                         'data_end_row': snap['max_row'], 'sample_column': 1},
            'column_fields': {'1': None, **{str(i + 2): ion for i, ion in enumerate(ions)}},
            'conflict_selections': {}, 'extra_excluded_rows': [],
            'exclusions_acknowledged': True, 'declarations': {},
            'reviews': [{'target': {'axis': 'structure'}, **review()}]}
    for column in range(2, len(ions) + 2):
        body['declarations'][str(column)] = {'unit_selection': 'mg/L',
                                             'source_nature_selection': 'measured'}
        for axis in ('metric', 'unit', 'source_nature'):
            body['reviews'].append({'target': {'axis': axis, 'column': column}, **review()})
    svc.save_mapping_review(bid, body, command_id=command(), expected_revision=_revision(svc))
    svc.build_trace_artifact(bid, command_id=command(), expected_revision=_revision(svc))
    svc.run_cleaning(bid, {'method': 1}, command_id=command(), expected_revision=_revision(svc))
    result = svc.run_cbe_verified(bid, {'branch': 'raw'}, command_id=command(),
                                  expected_revision=_revision(svc))
    state = svc.get_project_view().state
    artifact = state['batches'][bid]['analysis']['artifacts'][result.object_id]
    assert artifact['status'] == 'completed' and artifact_current(state, artifact)

    rec = _record(svc, bid, 'A', 'Na')
    svc.correct_value(bid, {'trace_id': rec['trace_id'], 'new_value': 101.0,
                            'reason': '复测更正钠值'},
                      command_id=command(), expected_revision=_revision(svc))
    state = svc.get_project_view().state
    artifact = state['batches'][bid]['analysis']['artifacts'][result.object_id]
    assert not artifact_current(state, artifact)  # 依赖指纹变化，旧结果不再是当前结果
    with pytest.raises(ValidationError, match='失效'):
        svc.get_cbe_explanation(bid, result.object_id, 'A', revision_id=_revision(svc))


# ---------------------------------------------------------------- revocation

def test_revoke_unit_confirmation_rolls_back_effect(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    view = svc.get_preparation_view(batch)
    svc.confirm_unit(batch, {'column': 2, 'unit': 'mmol/L'},
                     {'review_state': 'user_confirmed', 'basis_type': 'user_formal_review',
                      'reason': '仅核对钠列单位', 'evidence_refs': []},
                     command_id=command(), expected_revision=view['revision_id'])
    prep = svc.get_preparation_view(batch)['preparation']
    decl = next(d for d in prep['input_declarations'] if d['column_index'] == 2)
    assert decl['effective']['unit'] == 'mmol/L'
    review_id = decl['axis_reviews']['unit']

    svc.revoke_confirmation(batch, {'review_id': review_id, 'reason': '单位确认依据不足撤销'},
                            command_id=command(), expected_revision=_revision(svc))
    prep = svc.get_preparation_view(batch)['preparation']
    decl = next(d for d in prep['input_declarations'] if d['column_index'] == 2)
    assert decl['effective']['unit'] is None
    assert 'unit' not in decl['axis_reviews']
    (entry,) = prep['revocations']
    assert entry['kind'] == 'axis' and entry['review_id'] == review_id
    assert entry['revoked_command_id']  # 审计反查到原确认命令
    assert prep['artifacts']['cleaning']['status'] == 'invalidated'
    # 原确认记录仍在历史中
    assert any(r['review_id'] == review_id for r in prep['review_records'])
    events = svc.query_audit(batch_id=batch)
    assert any(e['details'].get('scope') == 'confirmation_revocation' for e in events)
    # 重复撤销与空理由都拒绝
    with pytest.raises(ValidationError):
        svc.revoke_confirmation(batch, {'review_id': review_id, 'reason': '再次撤销同一确认'},
                                command_id=command(), expected_revision=_revision(svc))
    with pytest.raises(ValidationError):
        svc.revoke_confirmation(batch, {'review_id': review_id, 'reason': ''},
                                command_id=command(), expected_revision=_revision(svc))


def test_revoke_structure_confirmation_blocks_trace_rebuild(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    prep = svc.get_preparation_view(batch)['preparation']
    svc.revoke_confirmation(batch, {'review_id': prep['structure_review_id'],
                                    'reason': '结构确认范围有误撤销'},
                            command_id=command(), expected_revision=_revision(svc))
    prep = svc.get_preparation_view(batch)['preparation']
    assert prep.get('structure_review_id') is None
    assert prep['artifacts']['traces']['status'] == 'invalidated'
    with pytest.raises(ValidationError, match='结构'):
        svc.build_trace_artifact(batch, command_id=command(),
                                 expected_revision=_revision(svc))


def test_revoke_superseded_confirmation_rejected(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200]])
    prep = svc.get_preparation_view(batch)['preparation']
    decl = next(d for d in prep['input_declarations'] if d['column_index'] == 2)
    old_review_id = decl['axis_reviews']['unit']
    view = svc.get_preparation_view(batch)
    svc.confirm_unit(batch, {'column': 2, 'unit': 'mmol/L'},
                     {'review_state': 'user_confirmed', 'basis_type': 'user_formal_review',
                      'reason': '重新核对钠列单位', 'evidence_refs': []},
                     command_id=command(), expected_revision=view['revision_id'])
    # 旧单位确认已被新确认取代，未生效者不可撤销
    with pytest.raises(ValidationError, match='未生效'):
        svc.revoke_confirmation(batch, {'review_id': old_review_id,
                                        'reason': '撤销已被取代的确认'},
                                command_id=command(), expected_revision=_revision(svc))


def test_revoke_duplicate_resolution_restores_blocking(tmp_path):
    svc, batch, _ = make_prep_service(tmp_path, [['S1', 23, 35.5, 200],
                                                  ['S1', 24, 36, 201]])
    prep = svc.get_preparation_view(batch)['preparation']
    table = load_traces(prep['artifacts']['traces']['value'])
    dup = next(d for d in table.duplicates if d.ion == 'Na')
    event_id = duplicate_event_id(dup.sheet, dup.sample_id, dup.ion,
                                   dup.conflicting_trace_ids)
    chosen = dup.conflicting_trace_ids[0]
    svc.confirm_duplicates(batch, [{'event_id': event_id, 'selected_trace_id': chosen,
                                    'review': {'review_state': 'user_confirmed',
                                               'basis_type': 'user_formal_review',
                                               'reason': '采用第一行来源', 'evidence_refs': []}}],
                           command_id=command(), expected_revision=_revision(svc))
    prep = svc.get_preparation_view(batch)['preparation']
    assert load_traces(prep['artifacts']['traces']['value']).query('S1', 'Na').trace_id == chosen

    with pytest.raises(StaleRevisionError):
        svc.revoke_duplicate_resolution(batch, {'event_id': event_id,
                                                'reason': '来源选择有误需要撤销'},
                                        command_id=command(),
                                        expected_revision='00000000-0000-0000-0000-000000000000')
    svc.revoke_duplicate_resolution(batch, {'event_id': event_id,
                                            'reason': '来源选择有误需要撤销'},
                                    command_id=command(), expected_revision=_revision(svc))
    prep = svc.get_preparation_view(batch)['preparation']
    assert prep['duplicate_decisions'] == []
    table = load_traces(prep['artifacts']['traces']['value'])
    with pytest.raises(DuplicateSampleError):
        table.query('S1', 'Na')  # 重复组恢复未确认阻断
    report = load_report(prep['artifacts']['traces']['report'])
    assert not any(i.resolved for i in report.items if i.event_id == event_id)
    assert prep['artifacts']['cleaning']['status'] == 'invalidated'
    (entry,) = [r for r in prep['revocations'] if r['kind'] == 'duplicate_resolution']
    assert entry['revoked_selected_trace_id'] == chosen and entry['revoked_command_id']
    events = svc.query_audit(batch_id=batch)
    assert any(e['details'].get('scope') == 'duplicate_revocation' for e in events)
    with pytest.raises(ValidationError):
        svc.revoke_duplicate_resolution(batch, {'event_id': event_id,
                                                'reason': '再次撤销同一事件'},
                                        command_id=command(), expected_revision=_revision(svc))
