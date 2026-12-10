"""Streamlit AppTest exercises widgets/service calls, not a claim of browser QA."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from application import ProjectService
from tests.test_stage4_foundations import runtime
from tests.test_stage4_import import HEADERS

ROOT = Path(__file__).resolve().parents[1]


def test_empty_ui_and_no_silent_project_creation():
    app = AppTest.from_file(ROOT / "app.py", default_timeout=60).run()
    assert not app.exception
    assert any("先新建" in item.value for item in app.info)
    assert "active_path" not in app.session_state


def test_full_import_page_confirmation_and_rerun_do_not_duplicate_events(runtime):
    from openpyxl import Workbook
    path = runtime / "中文 原始测试.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "地下水"
    sheet.append(["名称", "Na+", "钠", "TDS", "误差"])
    for index in range(4):
        sheet.append([f"S{index}", 22.99, 1.0, 200, -0.0123])
    sheet.append([None, 250, None, None, None])
    book.save(path)
    app = AppTest.from_file(ROOT / "app.py", default_timeout=60).run()
    app.text_input(key="actor").set_value("界面测试者")
    project_path = runtime / "中文 空格项目"
    app.text_input(key="project_path").set_value(str(project_path))
    app.button(key="create_project").click().run()
    assert not app.exception
    app.text_input(key="source_path").set_value(str(path))
    app.button(key="register_source").click().run()
    assert not app.exception
    app.button(key="parse").click().run()
    assert not app.exception
    service = ProjectService.open_project(project_path, actor="只读测试")
    view = service.get_project_view()
    batch = next(iter(view.state["batches"]))
    prefix = batch + ":" + view.revision_id + ":"
    app.checkbox(key=prefix+"coordinate_enabled").check().run()
    assert any(item.value == "S0" for item in app.code)
    assert any("Excel坐标：地下水!A2" in item.value for item in app.markdown)
    app.selectbox(key=prefix+"sample").select(1).run()
    assert not app.exception
    assert app.button(key=prefix+"confirm").disabled
    app.selectbox(key=prefix+"conflict_Na").select(2)
    app.selectbox(key=prefix+"bulk_unit").select("mg/L").run()
    assert not app.exception
    assert app.selectbox(key=prefix+"unit_2:mg/L:Na").value == "mg/L"
    assert app.selectbox(key=prefix+"unit_4:mg/L:TDS").value == "mg/L"
    app.checkbox(key=prefix+"mapping_ok").check()
    app.checkbox(key=prefix+"rows_ok").check()
    app.checkbox(key=prefix+"units_ok").check()
    app.selectbox(key=prefix+"basis").select("用户核对")
    app.text_input(key=prefix+"reason").set_value("界面测试逐项核对")
    app.run()
    assert not app.exception
    assert not app.button(key=prefix+"confirm").disabled
    app.selectbox(key=prefix+"bulk_unit").select("meq/L").run()
    assert app.selectbox(key=prefix+"unit_2:meq/L:Na").value == "meq/L"
    assert not app.checkbox(key=prefix+"units_ok").value
    assert app.button(key=prefix+"confirm").disabled
    app.selectbox(key=prefix+"bulk_unit").select("mg/L").run()
    app.checkbox(key=prefix+"mapping_ok").check()
    app.checkbox(key=prefix+"rows_ok").check()
    app.checkbox(key=prefix+"units_ok").check().run()
    app.button(key=prefix+"confirm").click().run()
    assert not app.exception
    view = service.get_project_view()
    saved_prefix=batch+":"+view.revision_id+":"
    assert not any("请手动指定样品列" in w.value for w in app.warning)
    assert app.selectbox(key=saved_prefix+"sample").value==1
    assert app.selectbox(key=saved_prefix+"unit_row").value is None
    assert app.selectbox(key=saved_prefix+"conflict_Na").value==2
    assert app.selectbox(key=saved_prefix+"unit_2:None:Na").value=="mg/L"
    assert not any("请手动指定样品列" in w.value for w in app.warning)
    assert view.state["batches"][batch]["steps"]["mapping"] == "completed"
    events = service.query_audit()
    app.run()
    assert not app.exception
    assert service.query_audit() == events
    assert any("清洗与计算尚未接入" in message.value for message in app.success)


def test_unit_row_and_sample_widgets_restored_on_reopen(runtime):
    from openpyxl import Workbook
    from tests.test_stage4_foundations import command
    path=runtime/"带单位行.xlsx"
    book=Workbook();s=book.active
    s.append(["名称","Na+"]);s.append([None,"mmol/L"]);s.append(["S1",1])
    book.save(path)
    project=runtime/"有单位 行项目"
    svc=ProjectService.create_project(project,actor="保存者",command_id=command())
    svc.register_source(path,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    batch=next(iter(svc.get_project_view().state["batches"]))
    svc.parse_source(batch,s.title,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    settings=dict(header_row=1,data_start_row=3,data_end_row=3,sample_column=1,unit_row=2)
    p=svc.preview_mapping(batch,settings)
    decisions=dict(proposal_id=p["proposal_id"],mapping_confirmed=True,exclusions_confirmed=True,
                   units_confirmed=True,reason="测试保存单位行",basis_type="用户核对",conflict_selections={},
                   units={"2":"mmol/L"},extra_excluded_rows=[])
    svc.confirm_mapping(batch,settings,p["column_fields"],decisions,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    app=AppTest.from_file(ROOT/"app.py",default_timeout=60).run()
    app.text_input(key="actor").set_value("重开者");app.text_input(key="project_path").set_value(str(project))
    app.button(key="open_project").click().run()
    prefix=batch+":"+svc.get_project_view().revision_id+":"
    assert not app.exception
    assert app.selectbox(key=prefix+"unit_row").value==2
    assert app.selectbox(key=prefix+"sample").value==1
    assert app.selectbox(key=prefix+"unit_2:None:Na").value=="mmol/L"
    app.selectbox(key=prefix+"bulk_unit").select("mg/L").run()
    assert app.selectbox(key=prefix+"unit_2:mg/L:Na").value=="mmol/L"
    assert any("未被批量" in caption.value for caption in app.caption)


def test_ui_error_does_not_show_success(runtime):
    app = AppTest.from_file(ROOT / "app.py", default_timeout=60).run()
    app.text_input(key="actor").set_value("操作者")
    app.text_input(key="project_path").set_value(str(runtime / "不存在的项目"))
    app.button(key="open_project").click().run()
    assert not app.exception and app.error
    assert not app.success
