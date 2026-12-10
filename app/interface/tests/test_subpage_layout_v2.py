"""V2 subpage layout contracts: pages 4-8 use the shared card layout.

Static checks only (no Streamlit runtime): each detail page must render the
unified banner and bordered section cards instead of relying on the entry
app's stylesheet alone, and must not resurrect a bare st.title header.
"""
import ast
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PAGES = ('4_分步输入准备.py', '5_配对与CBE_分步衔接.py', '6_R3_输入准备.py',
         '7_QC与诊断.py', '8_审计与最小导出.py')


def _text(name):
    return (HERE / 'pages' / name).read_text(encoding='utf-8')


def test_all_subpages_use_shared_layout_helpers():
    for name in PAGES:
        text = _text(name)
        ast.parse(text)
        assert 'from subpage_layout import' in text, name
        assert 'page_banner(' in text, name
        assert 'section_card(' in text, name
        assert 'st.title(' not in text, name


def test_subpage_layout_module_is_frontend_only():
    text = (HERE / 'subpage_layout.py').read_text(encoding='utf-8')
    ast.parse(text)
    assert 'hydrochem_datalab' not in text
    assert 'service.' not in text
    assert 'st.session_state' not in text


def test_page5_keeps_no_preparation_writes_after_layout_change():
    text = _text('5_配对与CBE_分步衔接.py')
    for forbidden in ('service.run_cleaning(', 'service.save_mapping_review(',
                      'service.parse_source(', 'service.register_source('):
        assert forbidden not in text


def test_page8_replay_contract_strings_survive_layout_change():
    text = _text('8_审计与最小导出.py')
    assert 'replay_message(result)' in text
    assert 'current=service.get_project_view()' in text
    assert "section_card('③ 导出范围、预检与登记'" in text
    assert "section_card('④ 已登记的导出包'" in text
