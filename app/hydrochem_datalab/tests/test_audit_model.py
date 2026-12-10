from dataclasses import FrozenInstanceError
from uuid import uuid4
import pytest

from audit_trail.model import AuditEvent, AuditValidationError, canonical

TOO_DEEP = 1
for _ in range(10):
    TOO_DEEP = {'nested': TOO_DEEP}


def event(**kw):
    return AuditEvent(**(dict(audit_run_id=str(uuid4()), actor='operator-01', action='import',
                             event_type='file_imported', status='success') | kw))


def test_model_roundtrip_and_defensive_immutability():
    data = {'count': [1, 2], 'unicode': '地下水'}
    e = event(details=data, sample_ids=['B', 'A', 'B'], input_hashes={'workbook': 'A'*64})
    data['count'].append(3)
    assert e.details['count'] == (1, 2)
    assert e.sample_ids == ('A', 'B')
    assert e.input_hashes['workbook'] == 'a'*64
    assert AuditEvent.from_dict(e.to_dict()) == e
    assert '地下水' in canonical(e.to_dict())
    with pytest.raises(TypeError): e.details['count'] = []
    with pytest.raises(FrozenInstanceError): e.actor = 'other'


@pytest.mark.parametrize('kw', [
    {'event_type': 'invented'}, {'actor': ''}, {'actor': None}, {'action': ''},
    {'event_id': 'bad'}, {'audit_run_id': 'bad'}, {'timestamp': '2026-11-25T00:00:00'},
    {'timestamp': '2026-11-25T00:00:00+08:00'}, {'timestamp': '2026-13-01T00:00:00Z'},
    {'input_hashes': {'file': 'ab'}}, {'details': {'value': float('nan')}},
    {'details': {'value': float('inf')}}, {'details': {'value': object()}},
    {'details': {'x': 'a'*4097}}, {'details': {'x': ['a'*4000]*17}},
    {'error': {'x': ['a'*4000]*3}}, {'details': TOO_DEEP},
    {'details': {'api_key': 'anything'}}, {'details': {'nested': [{'Authorization': 'none'}]}},
    {'details': {'note': 'Bearer abcdef'}}, {'actor': 'sk-'+'a'*25},
    {'event_type': 'run_completed', 'status': 'started'}, {'event_type': 'file_import_started'},
    {'status': 'failed'}, {'sample_ids': 'not-a-list'},
])
def test_model_invalid(kw):
    with pytest.raises(AuditValidationError): event(**kw)


@pytest.mark.parametrize('name', ['sequence', 'event_hash', 'previous_event_hash'])
def test_forged_storage_fields_refused(name):
    payload = event().to_dict(); payload[name] = 'forged'
    with pytest.raises(AuditValidationError): AuditEvent.from_dict(payload)
    with pytest.raises(TypeError): event(**{name: 'forged'})


def test_timestamp_normalization_and_json_key_order():
    e = event(timestamp='2026-11-25T00:00:00+00:00')
    assert e.timestamp == '2026-11-25T00:00:00.000000Z'
    assert canonical({'b': 2, 'a': 1}) == '{"a":1,"b":2}'
