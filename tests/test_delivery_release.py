"""Candidate launch/UI integration checks; no credentials or real projects."""
import importlib.util
from pathlib import Path
import socket
import subprocess
import os
import sys
import pytest
from streamlit.testing.v1 import AppTest
APP=Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0,str(APP/'interface'))
spec=importlib.util.spec_from_file_location('hcd04_launch',APP/'launch.py')
launch=importlib.util.module_from_spec(spec);spec.loader.exec_module(launch)

def test_launch_matches_reviewed_python_environment():
    launch.check_environment()
    assert set(launch.DEPENDENCIES)=={'streamlit','requests','openpyxl','pandas','numpy','xlrd'}

def test_explicit_occupied_port_is_rejected():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));s.listen()
        with pytest.raises(RuntimeError,match='占用'):
            launch.select_port(s.getsockname()[1])

def test_launcher_check_does_not_create_working_data(monkeypatch,tmp_path):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    env={**os.environ,'LOCALAPPDATA':str(tmp_path)}
    result=subprocess.run([sys.executable,'-X','utf8','-B',str(APP/'launch.py'),'--check'],cwd=APP,env=env,text=True,capture_output=True,timeout=60)
    assert result.returncode==0, result.stdout+result.stderr
    assert not (tmp_path/'HydroChem').exists()

def test_AI_route_is_visible_and_no_key_stays_disabled(monkeypatch,tmp_path):
    monkeypatch.delenv('DEEPSEEK_API_KEY',raising=False)
    import workspace_ui
    monkeypatch.setattr(workspace_ui,'PREFERENCES',tmp_path/'preferences.json')
    page=AppTest.from_file(APP/'interface/app_workspace.py',default_timeout=60).run()
    assert not page.exception and not page.error
    assert any('AI 辅助分析' in x.label for x in page.get('page_link'))
    page.switch_page('pages/9_DeepSeek_AI助手.py').run()
    assert not page.exception and not page.error
    assert page.chat_input[0].disabled
    assert next(b for b in page.button if '连接测试' in b.label).disabled
