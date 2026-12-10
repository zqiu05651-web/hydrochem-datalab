"""Independent projects only; verify actual commands and bidirectional rollback."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent / 'hydrochem_datalab'
OLD = HERE.parents[1] / 'stage4_batch3_bulk' / 'hydrochem_datalab'
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(HERE))

from streamlit.testing.v1 import AppTest
from tests.test_stage4_foundations import runtime
from tests.test_stage4_bulk_preparation import unknown_project, payload, submit
from tests.test_stage4_calculation_inputs import GOLD, command
from tests.test_stage4_non_ion_references import make_reference_project
from tests.test_stage4_guided_guards import service_calls
from tests.test_stage4_bulk_ui import field
from application.calculation_reference_view import ReferenceCalculationService
from ui_r3_components import STEPS, declaration_blockers


def opened(svc, bid):
    app = AppTest.from_file(HERE / 'app_stage4_batch3_r3.py', default_timeout=90).run()
    app.text_input(key='guided_actor_input').set_value('独立测试者')
    app.text_input(key='guided_path_input').set_value(str(svc.repository.root))
    app.button(key='guided_open_project').click().run()
    app.selectbox(key='guided_batch_selection').select(bid)
    app.button(key='guided_adopt_batch').click().run()
    assert not app.exception, [e.message for e in app.exception]
    return app


def step(app, number):
    control = next(r for r in app.radio if r.key.startswith('r3_step_nav_'))
    control.set_value(STEPS[number - 1]).run()
    assert not app.exception, [e.message for e in app.exception]
    return app


def save_group(app):
    field(app, 'selectbox', 'ion_unit').select('mg/L')
    for metric, unit in {'TDS': 'mg/L', 'pH': '无量纲', 'EC': 'µS/cm', 'TEMP': '°C'}.items():
        field(app, 'selectbox', metric + '_unit').select(unit)
    field(app, 'selectbox', 'nature').select('measured')
    field(app, 'checkbox', 'bulk_ack').check()
    next(b for b in app.button if b.label == '统一确认并保存所选列').click().run()
    assert not app.exception, [e.message for e in app.exception]


def test_entry_is_real_interface_and_future_modules_disabled():
    app = AppTest.from_file(HERE / 'app_stage4_batch3_r3.py').run()
    assert not app.exception
    assert app.session_state['hydro_guided_context']['project_path'] is None
    future = [b for b in app.button if b.key and b.key.startswith('r3_future_')]
    assert len(future) == 3 and all(b.disabled for b in future)


def test_batch_selection_and_adoption_are_one_form_submission(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = AppTest.from_file(HERE / 'app_stage4_batch3_r3.py', default_timeout=90).run()
    app.text_input(key='guided_actor_input').set_value('独立测试者')
    app.text_input(key='guided_path_input').set_value(str(svc.repository.root))
    app.button(key='guided_open_project').click().run()
    rev, events = svc.get_project_view().revision_id, svc.query_audit()
    assert not app.button(key='guided_adopt_batch').disabled
    # Placeholder submissions must not adopt an arbitrary batch.
    app.button(key='guided_adopt_batch').click().run()
    assert app.session_state['hydro_guided_context']['batch_id'] is None
    # Pending selectbox state travels with the single form submission.
    app.selectbox(key='guided_batch_selection').select(bid)
    app.button(key='guided_adopt_batch').click().run()
    assert not app.exception
    assert app.session_state['hydro_guided_context']['batch_id'] == bid
    assert app.selectbox(key='guided_batch_selection').value == bid
    assert any('当前已采用批次：' + bid in c.value for c in app.caption)
    app.run()
    assert app.session_state['hydro_guided_context']['batch_id'] == bid
    assert svc.get_project_view().revision_id == rev and svc.query_audit() == events


def test_switching_project_cannot_adopt_previous_project_batch(runtime):
    a = runtime / 'a'; a.mkdir()
    b = runtime / 'b'; b.mkdir()
    first, first_bid, _ = unknown_project(a)
    second, second_bid, _ = unknown_project(b)
    app = opened(first, first_bid)
    rev, events = second.get_project_view().revision_id, second.query_audit()
    app.text_input(key='guided_path_input').set_value(str(second.repository.root))
    app.button(key='guided_open_project').click().run()
    assert app.session_state['hydro_guided_context']['batch_id'] is None
    assert first_bid not in app.selectbox(key='guided_batch_selection').options
    app.selectbox(key='guided_batch_selection').select(second_bid)
    app.button(key='guided_adopt_batch').click().run()
    assert not app.exception
    assert app.session_state['hydro_guided_context']['project_id'] == second.get_project_view().project_id
    assert app.session_state['hydro_guided_context']['batch_id'] == second_bid
    assert second.get_project_view().revision_id == rev and second.query_audit() == events


def test_navigation_and_raw_details_are_read_only_and_keep_zero_value(runtime):
    svc, bid, _ = unknown_project(runtime)
    rev, events = svc.get_project_view().revision_id, svc.query_audit()
    app = step(opened(svc, bid), 3)
    assert field(app, 'selectbox', 'ion_unit').value is None
    assert field(app, 'selectbox', 'nature').value is None
    for n in (4, 2, 3):
        step(app, n)
    assert svc.get_project_view().revision_id == rev and svc.query_audit() == events
    assert app.session_state['hydro_guided_context']['batch_id'] == bid


def test_full_group_save_next_meq_reopen_and_calculation_link(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = step(opened(svc, bid), 3)
    save_group(app)
    prep = svc.get_preparation_view(bid)['preparation']
    assert not declaration_blockers(prep)
    assert all(d['effective']['unit'] for d in prep['input_declarations'] if d['column_role'] == 'input')
    # Use a fresh Streamlit test session after the preparation form has been
    # committed; real Streamlit removes the now-inapplicable form widgets.
    app = step(opened(svc, bid), 5)
    field(app, 'button', 'prepare').click().run()
    assert not app.exception, [e.message for e in app.exception]
    assert any('统一单位meq/L' in s.value for s in app.success)
    preview = svc.preview_calculation_inputs(bid, 'raw', expected_revision=svc.get_project_view().revision_id)
    assert preview['ready'] and not {'TDS', 'EC', 'pH', 'TEMP'} & set(preview['meq']['columns'])
    rev, events = svc.get_project_view().revision_id, svc.query_audit()
    app.switch_page('pages/5_配对与CBE_分步衔接.py').run()
    app.switch_page('pages/6_R3_输入准备.py').run()
    assert not app.exception, [e.message for e in app.exception]
    assert app.session_state['hydro_guided_context']['batch_id'] == bid
    fresh = step(opened(svc, bid), 3)
    assert not fresh.exception and not declaration_blockers(svc.get_preparation_view(bid)['preparation'])
    assert svc.get_project_view().revision_id == rev and svc.query_audit() == events


def test_deselecting_problem_columns_does_not_bypass_gate(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = step(opened(svc, bid), 3)
    field(app, 'multiselect', 'columns').set_value([]).run()
    assert any(b.label == '进入清洗与交接' and b.disabled for b in app.button)
    assert declaration_blockers(svc.get_preparation_view(bid)['preparation'])


def test_old_form_revision_cannot_overwrite_new_confirmation(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = step(opened(svc, bid), 3)
    field(app, 'selectbox', 'ion_unit').select('mg/L')
    field(app, 'checkbox', 'bulk_ack').check()
    submit(svc, bid, payload(svc, bid, 'mmol/L'))
    rev, events = svc.get_project_view().revision_id, svc.query_audit()
    next(b for b in app.button if b.label == '统一确认并保存所选列').click().run()
    assert not app.exception
    assert svc.get_project_view().revision_id == rev and svc.query_audit() == events


def test_actor_change_clears_group_ack(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = step(opened(svc, bid), 3)
    field(app, 'checkbox', 'bulk_ack').check().run()
    app.text_input(key='guided_actor_input').set_value('另一操作者').run()
    app.button(key='guided_adopt_actor').click().run()
    assert not app.exception and not field(app, 'checkbox', 'bulk_ack').value


def test_same_backend_identity_and_old_entry_can_read_new_saved_project(runtime):
    svc, bid, _ = unknown_project(runtime)
    app = step(opened(svc, bid), 3)
    save_group(app)
    rev = svc.get_project_view().revision_id
    code = ('import json,sys; from application.calculation_reference_view import ReferenceCalculationService as S; '
            's=S.open_project(sys.argv[1],actor="回退验证者"); v=s.get_project_view(); '
            'print(json.dumps({"writes_allowed":v.writes_allowed,"revision":v.revision_id,'
            '"prep":s.get_preparation_view(sys.argv[2])["preparation"]},ensure_ascii=False))')
    # Original backend, original identity validation, no project.json rewriting.
    result = subprocess.run([sys.executable, '-B', '-c', code, str(svc.repository.root), bid],
                            cwd=OLD, check=True, capture_output=True, encoding='utf-8',
                            env={**__import__('os').environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1'})
    data = json.loads(result.stdout)
    assert data['writes_allowed'] and data['revision'] == rev
    assert not declaration_blockers(data['prep'])


def test_calculation_page_keeps_exact_service_call_arguments():
    old = service_calls((OLD / 'pages/5_配对与CBE_分步衔接.py').read_text(encoding='utf-8'))
    new = service_calls((HERE / 'pages/5_配对与CBE_分步衔接.py').read_text(encoding='utf-8'))
    assert old == new


def test_legacy_pages_and_all_backend_files_remain_unchanged():
    for src in OLD.rglob('*'):
        relative = src.relative_to(OLD)
        if any(p in ('_tmp_pytest', '__pycache__', '.pytest_cache') for p in relative.parts) or not src.is_file():
            continue
        assert (BACKEND / relative).read_bytes() == src.read_bytes(), str(relative)


def test_unknown_nd_keeps_inherited_blocker_in_exception_page(runtime):
    svc, bid, _ = make_reference_project(runtime, rows=[['A', 'ND', *GOLD[1:], 700, 7.2, 900, 18]], clean=False)
    app = opened(svc, bid)
    app.switch_page('pages/4_分步输入准备.py').run()
    app.radio(key='guided_step').set_value('清洗').run()
    field(app, 'selectbox', 'method').select(1).run()
    field(app, 'checkbox', 'ack:policy').check().run()
    assert not app.exception and field(app, 'button', 'clean').disabled
    assert 'cleaning' not in svc.get_preparation_view(bid)['preparation']['artifacts']
