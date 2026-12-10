"""End-to-end repairs on disposable synthetic projects; no user project APIs."""
import copy
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import threading
from uuid import uuid4

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / 'app' / 'interface'
BACKEND = ROOT / 'app' / 'hydrochem_datalab'
sys.path[:0] = [str(UI), str(BACKEND)]
from application import storage
from application.errors import ValidationError
from application.repository import software_identity
from quality_service import QualityService
from batch5.export_service import ExportService
from batch5.verify_bundle import verify_bundle
from workspace_runtime import (VerifiedViewCache, selected_cbe, preparation, save_structure,
    declare_inputs, prepare_inputs, create_demo_file, file_tree_identity, save_export_to_folder)


def uid(): return str(uuid4())


@pytest.fixture(scope='session')
def runtime():
    p = Path(tempfile.gettempdir()) / 'hcrepair' / uuid4().hex[:8]
    p.mkdir(parents=True)
    return p


def add_batch(svc, raw, *, calculate=True):
    bid = uid()
    v = svc.get_project_view()
    svc.register_source(raw, batch_id=bid, command_id=uid(), expected_revision=v.revision_id)
    svc.parse_source(bid, 'water', command_id=uid(), expected_revision=svc.get_project_view().revision_id)
    v = svc.get_project_view()
    fields = ['Na', 'K', 'Ca', 'Mg', 'HCO3', 'Cl', 'SO4', 'NO3', 'F', 'TDS', 'pH', 'EC', 'TEMP']
    body = {'settings': {'header_row': 1, 'data_start_row': 2, 'data_end_row': 3, 'sample_column': 1, 'unit_row': None},
        'column_fields': {'1': None, **{str(c): m for c, m in enumerate(fields, 2)}},
        'conflict_selections': {}, 'extra_excluded_rows': [], 'exclusions_acknowledged': True}
    save_structure(svc, bid, body, expected_revision=v.revision_id)
    v = svc.get_project_view()
    units = {c: ('无量纲' if c == 12 else 'µS/cm' if c == 13 else '°C' if c == 14 else 'mg/L') for c in range(2, 15)}
    declare_inputs(svc, v, bid, units=units, mode='synthetic', provider='自动化测试模拟数据',
                   reason='独立合成输入，仅验证软件行为，非实测', acknowledged=True)
    if calculate:
        v = svc.get_project_view()
        revision, preview = prepare_inputs(svc, v, bid)
        assert preview['ready'], preview['reasons']
        svc.run_cbe_verified(bid, {'branch': 'raw'}, command_id=uid(), expected_revision=revision)
    return bid


@pytest.fixture(scope='session')
def mixed(runtime):
    p = runtime / 'mixed'
    a = create_demo_file(runtime / 'a.xlsx')
    b = create_demo_file(runtime / 'b.xlsx', variant=True)
    svc = QualityService.create_project(p, actor='隔离自动化测试', command_id=uid())
    one = add_batch(svc, a)
    two = add_batch(svc, b)
    return p, one, two


def test_registered_backend_identity_unchanged():
    # 基线身份于 2026-12-08 变更：用户亲口解除后端锁定（仅 Batch6 范围，
    # 实现人工数值更正与撤销确认/撤销覆盖），旧身份 a72ed693… 就此作废，
    # 本断言改钉完整版新基线；此后任何后端改动仍会使本测试失败，以防静默漂移。
    assert software_identity() == '01a5c8c536f89babbade4f2f30e7b48ee9e705b3ac5e3aa4cccf6a14df3a546f'


def test_filetree_sees_empty_directories_and_long_paths(runtime):
    root = runtime / 'long_paths'
    root.mkdir()
    before = file_tree_identity(root)
    (root / 'new_revision').mkdir()
    assert file_tree_identity(root) != before
    nested = root / ('a'*80) / ('b'*80) / ('c'*80)
    extended = Path('\\\\?\\' + str(nested)) if os.name == 'nt' else nested
    extended.mkdir(parents=True)
    (extended / 'data.txt').write_text('content', encoding='utf-8')
    first = file_tree_identity(root)
    (extended / 'data.txt').write_text('changed', encoding='utf-8')
    assert file_tree_identity(root) != first


def test_two_distinct_batches_never_show_other_samples(mixed):
    root, one, two = mixed
    v = QualityService(root, actor='隔离自动化测试').get_project_view()
    a, b = selected_cbe(v, one), selected_cbe(v, two)
    assert set(a['result'].cbe.index) == {'DEMO-A1', 'DEMO-A2'}
    assert set(b['result'].cbe.index) == {'DEMO-B1', 'DEMO-B2'}
    assert a['object_id'] != b['object_id']
    for value in a['result'].cbe['cbe_pct']: assert value == pytest.approx(-1.1785821292342753, abs=1e-12)
    for value in b['result'].cbe['cbe_pct']: assert value == pytest.approx(31.23885892115957, abs=1e-12)
    assert selected_cbe(v, uid()) is None
    altered = copy.deepcopy(v.state['batches'][two])
    altered['analysis']['current'].pop('cbe')
    detached = copy.deepcopy(v)
    detached.state['batches'][two] = altered
    assert selected_cbe(detached, two) is None


def test_save_fresh_process_reopen_preserves_both_batches(mixed):
    root, one, two = mixed
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': os.pathsep.join([str(UI), str(BACKEND)])}
    code = ('from quality_service import QualityService;from workspace_runtime import selected_cbe;import sys,json;'
            'v=QualityService(sys.argv[1],actor="新进程重开").get_project_view();assert v.writes_allowed,v.blockers;'
            'print(json.dumps({b:list(selected_cbe(v,b)["result"].cbe.index) for b in v.state["batches"]}))')
    out = subprocess.check_output([sys.executable, '-X', 'utf8', '-B', '-c', code, str(root)], env=env, text=True, encoding='utf-8')
    data = json.loads(out)
    assert data == {one: ['DEMO-A1', 'DEMO-A2'], two: ['DEMO-B1', 'DEMO-B2']}


def test_cache_reuse_checks_bytes_and_refuses_tampered_manifest(mixed, runtime):
    source, _, _ = mixed
    root = runtime / ('cache_' + uuid4().hex[:5])
    shutil.copytree(source, root)
    svc = QualityService(root, actor='缓存核查')
    cache = VerifiedViewCache()
    for _ in range(3):
        v, reused = cache.read(svc)
    assert reused and v.writes_allowed
    before = file_tree_identity(root)
    manifest = root / 'revisions' / v.revision_id / 'manifest.json'
    data = manifest.read_bytes()
    manifest.write_bytes(data.replace(b'Na', b'Zn', 1))
    assert file_tree_identity(root) != before
    v, reused = cache.read(svc)
    assert not reused and not v.writes_allowed and v.state is None
    manifest.write_bytes(data)
    (root / 'unexpected.txt').write_text('added')
    v, reused = cache.read(svc)
    assert not reused
    assert v.writes_allowed


@pytest.mark.parametrize('phase', ['before', 'after'])
def test_unstable_cache_probe_uses_full_gate_and_never_stale_cache(mixed, runtime, monkeypatch, phase):
    import workspace_runtime
    source, _, _ = mixed
    root = runtime / ('probe_' + phase)
    shutil.copytree(source, root)
    svc = QualityService(root, actor='缓存变化回归')
    cache = VerifiedViewCache()
    cache.read(svc)
    original = workspace_runtime.file_tree_identity
    calls = []
    full_reads = []
    inspect = svc.get_project_view

    def changed(p):
        calls.append(p)
        if phase == 'before' or len(calls) == 2:
            raise workspace_runtime.ProjectTreeChanged('模拟临时文件变化')
        return original(p)

    def full():
        full_reads.append(1)
        return inspect()

    monkeypatch.setattr(workspace_runtime, 'file_tree_identity', changed)
    monkeypatch.setattr(svc, 'get_project_view', full)
    v, reused = cache.read(svc, force=True)
    assert v.writes_allowed and not reused
    assert len(full_reads) == 1
    assert cache.view is None and cache.key is None
    # Even if a stale successful view exists, a failing fingerprint must go
    # through the original gate and reveal actual manifest corruption.
    manifest = root / 'revisions' / v.revision_id / 'manifest.json'
    manifest.write_bytes(manifest.read_bytes().replace(b'Na', b'Zn', 1))
    calls.clear()
    bad, reused = cache.read(svc, force=True)
    assert not reused and not bad.writes_allowed and bad.state is None


def test_cache_does_not_hide_link_or_other_hard_validation_failure(mixed, monkeypatch):
    import workspace_runtime
    root, _, _ = mixed
    cache = VerifiedViewCache()
    svc = QualityService(root, actor='链接阻断回归')

    def hard_failure(_):
        raise ValidationError('项目含链接，不能复用已核验状态')

    monkeypatch.setattr(workspace_runtime, 'file_tree_identity', hard_failure)
    with pytest.raises(ValidationError, match='项目含链接'):
        cache.read(svc)


def test_ui_keeps_saved_results_during_concurrent_audit_reads(mixed, runtime, monkeypatch):
    import workspace_ui
    root, bid, _ = mixed
    v = QualityService(root, actor='并发读取界面回归').get_project_view()
    prefs = runtime / 'volatile_preferences.json'
    saved = {'project_id': v.project_id, 'project_path': str(root), 'actor': '并发读取界面回归',
             'batch_id': bid, 'workspace_tab': workspace_ui.TABS[3]}
    prefs.write_text(json.dumps({'last': saved, 'workspaces': {v.project_id: saved}}), encoding='utf-8')
    monkeypatch.setattr(workspace_ui, 'PREFERENCES', prefs)
    stop = threading.Event()
    errors = []

    def read_audit():
        try:
            while not stop.is_set():
                conn = sqlite3.connect(root / 'audit' / 'audit.sqlite', timeout=2)
                try:
                    conn.execute('SELECT name FROM sqlite_master').fetchall()
                    time.sleep(.003)
                finally:
                    conn.close()
                time.sleep(.003)
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=read_audit)
    worker.start()
    try:
        app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
        for _ in range(4):
            assert_clean(app)
            assert app.metric[0].value == '2'
            assert app.metric[1].value == '2'
            assert app.session_state['hydro_guided_context']['batch_id'] == bid
            app.run()
        assert not errors
    finally:
        stop.set()
        worker.join(timeout=5)
    assert not worker.is_alive()


def test_export_scope_receipt_bytes_and_idempotence(mixed, runtime):
    source, one, two = mixed
    root = runtime / 'exports'
    shutil.copytree(source, root)
    svc = ExportService(root, actor='导出核查')
    v = svc.get_project_view()
    request = {'mode': 'minimal_results', 'batch_id': one}
    cmd = uid()
    result = svc.submit(request, command_id=cmd, expected_revision=v.revision_id)
    v = svc.get_project_view()
    record = v.state['exports']['objects'][result.object_id]
    receipt = svc.get_publication_receipt(result.object_id, expected_revision=v.revision_id)
    check = verify_bundle(root / record['package']['path'], expected_package_sha=record['package']['sha256'],
        expected_manifest_sha=record['manifest']['sha256'], receipt=receipt)
    assert check['numeric_payloads'] == 'verified'
    assert record['batch_ids'] == [one] and two not in record['batch_ids']
    protected_before_save = file_tree_identity(root)
    local = save_export_to_folder(svc, result.object_id, expected_revision=v.revision_id,
                                 destination=runtime / 'saved_exports')
    assert Path(local['package_path']).read_bytes() == (root / record['package']['path']).read_bytes()
    saved_receipt = json.loads(Path(local['receipt_path']).read_text(encoding='utf-8'))
    assert verify_bundle(Path(local['package_path']), expected_package_sha=local['sha256'], receipt=saved_receipt)['files'] == 'verified'
    assert file_tree_identity(root) == protected_before_save
    again = save_export_to_folder(svc, result.object_id, expected_revision=v.revision_id,
                                 destination=runtime / 'saved_exports')
    assert again['reused'] and again['directory'] == local['directory']
    with pytest.raises(ValidationError, match='项目及程序文件夹之外'):
        save_export_to_folder(svc, result.object_id, expected_revision=v.revision_id, destination=root / 'exports')
    Path(local['package_path']).write_bytes(b'conflicting local file')
    with pytest.raises(ValidationError, match='未覆盖'):
        save_export_to_folder(svc, result.object_id, expected_revision=v.revision_id,
                              destination=runtime / 'saved_exports')
    assert Path(local['package_path']).read_bytes() == b'conflicting local file'
    before = file_tree_identity(root)
    first = svc.read_download(result.object_id, expected_revision=v.revision_id)
    second = svc.read_download(result.object_id, expected_revision=v.revision_id)
    assert first['data'] == second['data']
    replay = svc.submit(request, command_id=cmd, expected_revision=result.revision_id)
    assert replay.reused and replay.object_id == result.object_id
    assert file_tree_identity(root) == before


def test_missing_unit_or_acknowledgement_never_confirms(mixed):
    root, one, _ = mixed
    svc = QualityService(root, actor='负例核查')
    v = svc.get_project_view()
    before = file_tree_identity(root)
    with pytest.raises(ValidationError):
        declare_inputs(svc, v, one, units={}, mode='synthetic', provider='测试', reason='测试依据', acknowledged=True)
    with pytest.raises(ValidationError):
        declare_inputs(svc, v, one, units={}, mode='synthetic', provider='测试', reason='测试依据', acknowledged=False)
    assert file_tree_identity(root) == before


def test_unknown_identity_refused_before_any_project_side_effect(mixed, runtime):
    source, _, _ = mixed
    root = runtime / 'unknown_identity'
    shutil.copytree(source, root)
    project = json.loads((root/'project.json').read_text(encoding='utf-8'))
    project['software_identity'] = '0'*64
    (root/'project.json').write_text(json.dumps(project), encoding='utf-8')
    before = file_tree_identity(root)
    v, reused = VerifiedViewCache().read(QualityService(root, actor='拒绝核查'))
    assert not reused and not v.writes_allowed and v.state is None
    assert file_tree_identity(root) == before


def button(app, label):
    return next(b for b in app.button if b.label == label)


def select_suffix(app, suffix, value):
    next(s for s in app.selectbox if str(s.key).startswith('declare:') and str(s.key).endswith(suffix)).select(value)


def assert_clean(app):
    assert not app.exception, [e.message for e in app.exception]
    assert not app.error, [e.value for e in app.error]


def test_ui_full_import_to_download_and_refresh(runtime, monkeypatch):
    import workspace_ui
    local = runtime / 'ui'
    local.mkdir()
    monkeypatch.setattr(workspace_ui, 'PROJECTS', local / 'projects')
    monkeypatch.setattr(workspace_ui, 'PREFERENCES', local / 'preferences.json')
    monkeypatch.setattr(workspace_ui, 'APP_HOME', local)
    monkeypatch.setattr(workspace_ui, 'EXPORTS', local / 'exports')
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    button(app, '新建模拟体验项目').click().run()
    assert_clean(app)
    button(app, '读取工作表并预览').click().run()
    assert_clean(app)
    button(app, '预览字段映射').click().run()
    assert_clean(app)
    next(c for c in app.checkbox if '范围、字段' in c.label).check()
    button(app, '确认范围与字段').click().run()
    assert_clean(app)
    for suffix, value in [('ion','mg/L'), ('TDS','mg/L'), ('pH','无量纲'), ('EC','µS/cm'), ('TEMP','°C')]:
        select_suffix(app, suffix, value)
    select_suffix(app, 'nature', '模拟 / 测试数据（非实测）')
    next(t for t in app.text_input if str(t.key).endswith('provider')).set_value('软件模拟数据')
    next(t for t in app.text_area if str(t.key).endswith('reason')).set_value('仅用于端到端流程测试，不是实测')
    next(c for c in app.checkbox if '本批全部输入列' in c.label).check()
    button(app, '保存单位与来源').click().run()
    assert_clean(app)
    # AppTest retains removed selectbox deltas across rerun-driven navigation.
    # Use a fresh session for the saved phase; continuous navigation is covered
    # separately by the real Chrome pointer/keyboard test.
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    button(app, '准备输入并检查计算条件').click().run()
    assert_clean(app)
    next(c for c in app.checkbox if '执行正式 CBE' in c.label).check()
    button(app, '计算并保存 CBE').click().run()
    assert_clean(app)
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    assert app.metric[0].value == '2' and app.metric[1].value == '2'
    assert any('模拟 / 测试数据' in i.value for i in app.info)
    next(c for c in app.checkbox if '有权导出' in c.label).check()
    button(app, '生成本批结果包').click().run()
    assert_clean(app)
    button(app, '保存结果包到本机文件夹').click().run()
    assert_clean(app)
    local_saved = app.session_state['workspace_local_export']
    assert Path(local_saved['package_path']).is_file()
    assert Path(local_saved['receipt_path']).is_file()
    button(app, '核验并准备下载').click().run()
    assert_clean(app)
    button(app, '运行本批 QC 检查').click().run()
    assert_clean(app)
    button(app, '生成本批诊断线索').click().run()
    assert_clean(app)
    ctx = app.session_state['hydro_guided_context']
    root, bid = ctx['project_path'], ctx['batch_id']
    persisted = QualityService(root, actor='QC诊断保存核查').get_project_view()
    quality = persisted.state['batches'][bid]['quality']
    assert set(quality['current']) == {'quality', 'diagnostics'}
    assert all(quality['artifacts'][oid]['status'] == 'completed' for oid in quality['current'].values())
    fresh = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(fresh)
    assert fresh.session_state['hydro_guided_context']['batch_id'] == bid
    assert fresh.metric[0].value == '2'
    saved = QualityService(root, actor='新进程检查').get_project_view()
    assert selected_cbe(saved, bid) is not None
    (local / 'completed.json').write_text(json.dumps({'project_path': root, 'batch_id': bid}), encoding='utf-8')


def test_recent_project_resume_switch_and_refresh_keep_saved_result(mixed, runtime, monkeypatch):
    import workspace_ui
    root, bid, _ = mixed
    v = QualityService(root, actor='最近项目回归').get_project_view()
    oid = selected_cbe(v, bid)['object_id']
    prefs = runtime / 'recent_preferences.json'
    saved = {'project_id': v.project_id, 'project_path': str(root), 'actor': '最近项目回归',
             'workspace_title': '保留的水样项目', 'batch_id': bid, 'workspace_tab': workspace_ui.TABS[3]}
    prefs.write_text(json.dumps({'last': {}, 'workspaces': {v.project_id: saved}}), encoding='utf-8')
    monkeypatch.setattr(workspace_ui, 'PREFERENCES', prefs)
    before = file_tree_identity(root)
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    assert any('最近项目' in x.value for x in app.subheader)
    button(app, '继续处理').click().run()
    assert_clean(app)
    assert app.metric[0].value == '2'
    assert app.session_state['hydro_guided_context']['batch_id'] == bid
    select = next(s for s in app.selectbox if s.label == '当前数据批次')
    assert select.key == 'workspace_batch:' + v.project_id
    for _ in range(3):
        app.run()
        assert_clean(app)
        assert app.metric[0].value == '2'
        assert app.session_state['hydro_guided_context']['batch_id'] == bid
    button(app, '切换 / 新建项目').click().run()
    assert_clean(app)
    assert len(json.loads(prefs.read_text(encoding='utf-8'))['workspaces']) == 1
    fresh = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(fresh)
    button(fresh, '继续处理').click().run()
    assert_clean(fresh)
    assert fresh.metric[0].value == '2'
    selected = selected_cbe(QualityService(root, actor='最近项目回归').get_project_view(), bid)
    assert selected['object_id'] == oid
    assert file_tree_identity(root) == before


def test_single_batch_selection_never_reverts_to_empty(runtime, monkeypatch):
    import workspace_ui
    root = runtime / 'single_recent'
    raw = create_demo_file(runtime / 'single_recent.xlsx')
    svc = QualityService.create_project(root, actor='单批次回归', command_id=uid())
    bid = add_batch(svc, raw)
    v = svc.get_project_view()
    prefs = runtime / 'single_preferences.json'
    # Reproduce the user's saved navigation with batch_id null but a saved CBE.
    saved = {'project_id': v.project_id, 'project_path': str(root), 'actor': '单批次回归',
             'batch_id': None, 'workspace_tab': workspace_ui.TABS[3]}
    prefs.write_text(json.dumps({'last': saved, 'workspaces': {v.project_id: saved}}), encoding='utf-8')
    monkeypatch.setattr(workspace_ui, 'PREFERENCES', prefs)
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    for _ in range(4):
        assert_clean(app)
        assert app.session_state['hydro_guided_context']['batch_id'] == bid
        assert app.metric[0].value == '2'
        select = next(s for s in app.selectbox if s.label == '当前数据批次')
        assert len(select.options) == 1 and '请选择' not in select.options[0]
        app.run()
