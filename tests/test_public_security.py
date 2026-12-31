import copy
import pytest
from test_local_files_secrets_send_b11 import FakeSession
import deepseek_service as ds


@pytest.mark.parametrize('change',['address_only','key','source','endpoint','question','missing_authorization','none'])
def test_confirm_all_dimensions(change,tmp_path,monkeypatch):
    monkeypatch.setenv('HYDROCHEM_DATA_HOME',str(tmp_path))
    monkeypatch.delenv(ds.ENV_KEY,raising=False)
    monkeypatch.delenv(ds.ENV_BASE,raising=False)
    url='https://proxy.example.invalid'
    original={'DEEPSEEK_API_KEY':'fixture-one'}
    confirmation={'base_url':url,'endpoint_confirmed_for':url,
        'endpoint_confirmed_source':'secrets',
        'endpoint_confirmed_version':ds.credential_version('fixture-one','secrets')}
    config=ds.resolve_config(original,overrides=confirmation)
    assert config['endpoint_confirmed']
    preview=ds.chat_preview('test','q',config=config)
    if change=='address_only':
        del confirmation['endpoint_confirmed_version']
        del confirmation['endpoint_confirmed_source']
    if change=='key':original['DEEPSEEK_API_KEY']='fixture-two'
    if change=='source':confirmation['api_key']='fixture-one'
    if change=='endpoint':confirmation['base_url']='https://second.example.invalid'
    live=ds.resolve_config(original,overrides=confirmation)
    initial=copy.deepcopy((live,preview))
    session=FakeSession()
    result=ds.chat('q2' if change=='question' else 'q',config=live,session=session,
                   require_authorization=True,preview=preview,
                   authorization=None if change=='missing_authorization' else preview['digest'])
    if change=='none':
        assert result.ok and len(session.calls)==1
        assert session.calls[0]['url']==url+'/chat/completions'
    else:
        assert not result.ok and session.calls==[]
        if change not in ('question','missing_authorization'):
            assert not live['endpoint_confirmed']

    assert initial==(live,preview)
    assert not list(tmp_path.rglob("*"))
