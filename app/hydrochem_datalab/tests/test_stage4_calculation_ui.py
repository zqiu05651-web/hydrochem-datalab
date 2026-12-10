from pathlib import Path
from streamlit.testing.v1 import AppTest
from application.calculation_service import CalculationService
from tests.test_stage4_foundations import runtime
from tests.test_stage4_calculation_inputs import make_project,calculate

ROOT=Path(__file__).resolve().parents[1]


def opened(svc):
    app=AppTest.from_file(ROOT/'app_stage4_batch3.py',default_timeout=90).run()
    app.text_input(key='b3_actor').set_value('独立UI核对者')
    app.text_input(key='b3_path').set_value(str(svc.repository.root))
    app.button(key='b3_open').click().run()
    return app


def test_empty_ui_does_not_create_project_or_confirm():
    app=AppTest.from_file(ROOT/'app_stage4_batch3.py',default_timeout=90).run()
    assert not app.exception and 'b3_active' not in app.session_state
    assert any('先新建' in i.value for i in app.info)


def test_reopen_formal_result_ui_explanation_and_rerun_no_new_audit(runtime):
    svc,bid,_,_=make_project(runtime);calculate(svc,bid);before=svc.query_audit()
    app=opened(svc)
    assert not app.exception and app.dataframe
    assert any('trace_attached' in j.value for j in app.json)
    prefix='b3:'+bid+':'+svc.get_project_view().revision_id+':'
    assert app.selectbox(key=prefix+'sample').value==1
    assert app.selectbox(key=prefix+'unitrow').value is None
    app.selectbox(key=prefix+'explain').select('B').run()
    assert not app.exception
    app.run()
    assert svc.query_audit()==before


def test_provisional_ui_disables_formal_calculation(runtime):
    svc,bid,_,_=make_project(runtime,state='provisional');before=svc.query_audit()
    app=opened(svc)
    assert not app.exception and app.button(key='b3_compute').disabled
    assert svc.query_audit()==before


def test_invalidated_result_visible_and_not_presented_as_current_success(runtime):
    from tests.test_stage4_calculation_inputs import command,review
    svc,bid,_,_=make_project(runtime);calculate(svc,bid)
    svc.confirm_unit(bid,{'column':2,'unit':'meq/L'},review(),command_id=command(),expected_revision=svc.get_project_view().revision_id)
    app=opened(svc)
    assert not app.exception and any('已失效' in w.value for w in app.warning)
    assert not app.dataframe and app.button(key='b3_compute').disabled
