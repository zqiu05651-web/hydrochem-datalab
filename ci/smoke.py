"""Exercise an unconfigured copy. No installed extensions, credentials or external services."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def server_check():
    from launch import check_environment, streamlit_command
    check_environment()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    server = subprocess.Popen(streamlit_command(port), cwd='app')
    try:
        for _ in range(150):
            if server.poll() is not None:
                raise RuntimeError('Streamlit exited before startup')
            try:
                with client.open(url + '/_stcore/health', timeout=1) as r:
                    if r.read().strip() == b'ok':
                        break
            except OSError:
                pass
            time.sleep(.2)
        else:
            raise TimeoutError('Streamlit health check')
        with client.open(url, timeout=5) as r:
            assert r.status == 200 and b'<html' in r.read().lower()
        print('Streamlit health ok, HTTP 200', flush=True)
    finally:
        server.terminate()
        server.wait(timeout=15)
    for _ in range(30):
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', port)) != 0:
                break
        time.sleep(.1)
    else:
        raise RuntimeError('Streamlit did not exit')


def isolated():
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'COMSPEC', 'PATHEXT',
        'PROGRAMFILES', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'LANG'}}
    with tempfile.TemporaryDirectory(prefix='h', dir=os.getenv('RUNNER_TEMP')) as directory:
        work = Path(directory).resolve()
        shutil.copytree(ROOT / 'app', work / 'app', ignore=shutil.ignore_patterns(
            '__pycache__', '.streamlit', 'tests', '_tmp_pytest', '*.sqlite', '*.toml', '*.log'))
        shutil.copyfile(ROOT / 'verify_export.py', work / 'verify_export.py')
        assert not (work / 'extensions').exists()
        for name in ['HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HYDROCHEM_DATA_HOME']:
            folder = work / ('d' if name == 'HYDROCHEM_DATA_HOME' else 'h')
            folder.mkdir(exist_ok=True)
            env[name] = str(folder)
        env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1',
                   STREAMLIT_BROWSER_GATHER_USAGE_STATS='false', OPENBLAS_NUM_THREADS='1',
                   NO_PROXY='localhost,127.0.0.1', HTTP_PROXY='http://127.0.0.1:1',
                   HTTPS_PROXY='http://127.0.0.1:1')
        subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--exercise'],
                       env=env, cwd=work, check=True, timeout=420)


def button(app, label):
    return next(b for b in app.button if b.label == label)


def select_suffix(app, suffix, value):
    next(s for s in app.selectbox if str(s.key).startswith('declare:') and str(s.key).endswith(suffix)).select(value)


def assert_clean(app):
    assert not app.exception, [e.message for e in app.exception]
    assert not app.error, [e.value for e in app.error]

def exercise():
    UI = Path.cwd() / 'app' / 'interface'
    assert (UI / 'app_workspace.py').is_file()
    assert 'DEEPSEEK_API_KEY' not in os.environ
    sys.path[:0] = [str(UI.parent / 'hydrochem_datalab'), str(UI), str(UI.parent)]
    server_check()
    from streamlit.testing.v1 import AppTest
    from audit_trail import AuditStore
    from batch5.verify_bundle import verify_bundle
    from quality_service import QualityService
    from workspace_runtime import selected_cbe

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
    # 报告基准逐列必选（HCO3/NO3 以离子计，演示数据口径）
    for s in app.selectbox:
        if str(s.key).startswith('declare:') and 'basis' in str(s.key):
            s.select('ion')
    select_suffix(app, 'nature', '模拟 / 测试数据（非实测）')
    next(t for t in app.text_input if str(t.key).endswith('provider')).set_value('软件模拟数据')
    next(t for t in app.text_area if str(t.key).endswith('reason')).set_value('仅用于端到端流程测试，不是实测')
    next(c for c in app.checkbox if '本批全部输入列' in c.label).check()
    button(app, '保存单位、报告基准与来源').click().run()
    assert_clean(app)
    # AppTest retains removed selectbox deltas across rerun-driven navigation.
    # Reload the saved project. Check continuous navigation
    # separately during desktop acceptance.
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    button(app, '准备输入并检查计算条件').click().run()
    assert_clean(app)
    next(c for c in app.checkbox if '执行正式 CBE' in c.label).check()
    button(app, '计算并保存 CBE').click().run()
    assert_clean(app)
    app = AppTest.from_file(UI / 'app_workspace.py', default_timeout=120).run()
    assert_clean(app)
    assert any('2 个样品' in m.value and '2 合格' in m.value for m in app.markdown)
    assert any('模拟 / 测试数据' in i.value for i in app.info)
    profiles = next(iter(app.session_state['workspace_profiles_cache'].values()))
    assert len(profiles) == 2
    assert all(row["pH_source"] == "synthetic" for row in profiles)
    assert any("固定使用浅色主题" in c.value for c in app.sidebar.caption)
    charts = [el.proto.srcdoc for el in app.get('iframe') if '<svg' in el.proto.srcdoc]
    print('chart bytes', [len(c.encode()) for c in charts], flush=True)
    assert len(charts) == 3
    for title in ('Piper', 'Gibbs', 'CBE %'):
        assert any(title in svg and '</svg>' in svg for svg in charts)
    # Independent arithmetic for the demo, in mg/L divided by mg/meq.
    from decimal import Decimal as D
    positive = 100 / D('22.990') + 5 / D('39.098') + 120 / D('40.078') + 40 / D('24.305')
    negative = (300 / D('61.017') + 90 / D('35.45') + 160 / D('96.06')
                + 10 / D('62.004') + 1 / D('18.998'))
    reference = 100 * (positive - negative) / (positive + negative)
    assert {row['sample_id'] for row in profiles} == {'DEMO-A1', 'DEMO-A2'}
    actual = [row['cbe_pct'] for row in profiles]
    for value in actual:
        assert abs(D(str(value)) - reference) < D('1e-10'), (value, reference)
    print('CBE', actual, 'reference', reference, flush=True)
    button(app, '运行本批 QC 检查（raw 分支）').click().run()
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
    assert any('2 个样品' in m.value for m in fresh.markdown)
    saved = QualityService(root, actor='新进程检查').get_project_view()
    assert selected_cbe(saved, bid) is not None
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
    svc = QualityService(root, actor='verification')
    audit = AuditStore(svc.repository.database_path)
    assert audit.verify_audit_chain().valid
    trace = Path.cwd() / 'audit.json'
    audit.export_full_audit(trace)
    receipt = json.loads(Path(local_saved['receipt_path']).read_text('utf-8'))
    proof = verify_bundle(Path(local_saved['package_path']), expected_package_sha=local_saved['sha256'],
                          receipt=receipt, full_audit_path=trace, require_approved=True)
    assert proof['files'] == proof['numeric_payloads'] == 'verified'
    assert proof['publication'] == 'receipt_verified_against_supplied_full_chain'
    assert proof['identity_acceptance']['status'] == 'accepted'
    assert proof['scientific_correctness'] == 'not_verified_by_hash_consistency'
    assert proof['manifest']['export_id'] == receipt['export_id']
    assert proof['manifest']['batch_ids'] == [bid]
    assert proof['manifest']['project_id'] == saved.project_id
    from application.errors import ValidationError
    checked = subprocess.run([sys.executable, '-B', 'verify_export.py', local_saved['package_path'],
                              local_saved['receipt_path'], '--sha256', local_saved['sha256'],
                              '--full-audit', str(trace)], capture_output=True, check=True, timeout=45)
    assert json.loads(checked.stdout)['publication'] == proof['publication']
    invalid = dict(receipt, export_id='incorrect')
    try:
        verify_bundle(Path(local_saved['package_path']), receipt=invalid, require_approved=True)
    except ValidationError as exc:
        assert '回执不匹配' in str(exc)
    else:
        raise AssertionError('Mismatched receipt accepted')
    print(json.dumps(dict(offline_cli='verified', cbe_pct=actual, decimal_reference=str(reference), wrong_receipt='rejected',
                          samples=len(profiles), charts=len(charts), qc=sorted(quality['current']),
                          trace='verified', sha256=proof['package_sha256'],
                          publication=proof['publication'], identity=proof['identity_acceptance']['status'],
                          numbers=proof['numeric_payloads'], reopened=True)), flush=True)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    if sys.argv[1:] == ['--exercise']:
        exercise()
    else:
        isolated()
