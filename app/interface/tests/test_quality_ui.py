"""UI routes and labels remain projection-only; visual browser testing is separate."""
import ast
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]


def test_pages_4_and_5_do_not_classify_evidence_metadata():
    for name in ('4_分步输入准备.py','5_配对与CBE_分步衔接.py'):
        text=(HERE/'pages'/name).read_text(encoding='utf-8')
        assert 'external_metadata' not in text and 'authorization_metadata' not in text
        ast.parse(text)


def test_page_4_label_no_longer_claims_ordinary_candidate_verified():
    text=(HERE/'pages/4_分步输入准备.py').read_text(encoding='utf-8')
    assert '引用已核实依据' not in text
    assert '普通候选不等于已核实' in text


def test_page_7_uses_service_and_fixed_not_assessable_notice():
    text=(HERE/'pages/7_QC与诊断.py').read_text(encoding='utf-8')
    model_text=(HERE/'quality_models.py').read_text(encoding='utf-8')
    assert "MAD_NOTICE = '不可评估：缺少已确认的水体类型。'" in model_text
    assert 'from quality_models import MAD_NOTICE' in text
    assert 'st.info(MAD_NOTICE)' in text
    model_text=(HERE/'quality_models.py').read_text(encoding='utf-8')
    assert "DIAGNOSTIC_NOTICE = '排查线索，非原因结论。'" in model_text
    assert 'st.info(DIAGNOSTIC_NOTICE)' in text
    assert 'run_quality_checks(' in text and 'run_diagnostics(' in text
    assert 'from core.quality_control import' not in text


def test_batch4_entry_keeps_existing_pages_and_adds_qc_page():
    text=(HERE/'app_stage4_batch4.py').read_text(encoding='utf-8')
    assert 'pages/7_QC与诊断.py' in text
    assert all(x in text for x in ('pages/6_R3_输入准备.py','pages/4_分步输入准备.py','pages/5_配对与CBE_分步衔接.py'))


def test_batch4_launcher_disables_first_run_email_prompt():
    text=(HERE.parent/'run_stage4_batch4.bat').read_text(encoding='utf-8')
    assert 'STREAMLIT_SERVER_SHOW_EMAIL_PROMPT=false' in text
    assert 'streamlit run interface\\app_stage4_batch4.py' in text
