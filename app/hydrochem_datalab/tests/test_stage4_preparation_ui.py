from pathlib import Path
from streamlit.testing.v1 import AppTest
from application.preparation_service import PreparationService
import pandas as pd
import pyarrow as pa
from tests.test_stage4_foundations import runtime
from tests.test_stage4_preparation_integration import make_service,body_for,save,build,clean
from application.storage import file_sha256

ROOT=Path(__file__).resolve().parents[1]

def test_independent_ui_empty_no_automatic_project():
    app=AppTest.from_file(ROOT/'app_stage4_batch2.py',default_timeout=60).run()
    assert not app.exception
    assert any('先新建' in i.value for i in app.info)
    assert 'b2_active' not in app.session_state

def test_disk_reopen_restores_pending_units_and_no_audit_on_rerun(runtime):
    svc,batch,_=make_service(runtime)
    save(svc,batch,body_for(svc,batch,state='provisional'))
    before=svc.query_audit()
    app=AppTest.from_file(ROOT/'app_stage4_batch2.py',default_timeout=60).run()
    app.text_input(key='b2_actor').set_value('界面核查者')
    app.text_input(key='b2_project').set_value(str(svc.repository.root))
    app.button(key='b2_open').click().run()
    assert not app.exception
    prefix='b2:'+batch+':'+svc.get_project_view().revision_id+':'
    assert app.selectbox(key=prefix+'sample').value==1
    assert app.selectbox(key=prefix+'unit_row').value is None
    assert app.selectbox(key=prefix+'unit2').value is None
    app.checkbox(key=prefix+'marks').check().run()
    assert any('用户报告' in caption.value for caption in app.caption)
    app.run()
    assert not app.exception and svc.query_audit()==before

def test_cleaning_view_and_trace_fallback_keep_original_coordinates(runtime):
    svc,batch,_=make_service(runtime)
    save(svc,batch,body_for(svc,batch,units=True));build(svc,batch);clean(svc,batch)
    before=svc.query_audit()
    app=AppTest.from_file(ROOT/'app_stage4_batch2.py',default_timeout=60).run()
    app.text_input(key='b2_actor').set_value('界面核查者')
    app.text_input(key='b2_project').set_value(str(svc.repository.root))
    app.button(key='b2_open').click().run()
    assert not app.exception
    prefix='b2:'+batch+':'+svc.get_project_view().revision_id+':'
    app.selectbox(key=prefix+'detailrow').select(1).run()
    assert not app.exception
    assert any('C2' in i.value for i in app.json)
    assert svc.query_audit()==before

def test_excluded_rows_with_numbers_blank_and_whitespace_render(runtime):
    svc,batch,raw=make_service(runtime,rows=[['S1',23,35.5,200],[' ',250,' ',None]])
    source_sha=file_sha256(raw)
    before=svc.query_audit()
    app=AppTest.from_file(ROOT/'app_stage4_batch2.py',default_timeout=60).run()
    app.text_input(key='b2_actor').set_value('界面核查者')
    app.text_input(key='b2_project').set_value(str(svc.repository.root))
    app.button(key='b2_open').click().run()
    assert not app.exception
    prefix='b2:'+batch+':'+svc.get_project_view().revision_id+':'
    app.selectbox(key=prefix+'sample').set_value(1).run()
    proposal=svc.preview_mapping(batch,{'header_row':1,'data_start_row':2,'data_end_row':3,
        'sample_column':1,'unit_row':None})
    excluded=next(r for r in proposal['excluded_rows'] if r['row']==3)
    assert excluded['values'][0]==' '
    assert excluded['values'][1]==250
    assert excluded['values'][2]==' '
    assert app.dataframe
    displayed=app.dataframe[0].value
    assert displayed.iloc[0]['原始单元格内容']=='[" ", 250, " ", null]'
    pa.Table.from_pandas(pd.DataFrame(displayed))
    assert not app.exception
    assert file_sha256(raw)==source_sha
    assert svc.query_audit()==before
