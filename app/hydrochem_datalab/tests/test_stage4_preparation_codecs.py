import copy
import math
import pytest
from application.preparation_codecs import (encode,decode,pack_traces,load_traces,pack_cleaning,load_cleaning,
    pack_report,load_report)
from application.cleaning_policy import apply_cleaning_policy
from application.storage import canonical_bytes
from application.errors import ValidationError
from tests.test_stage4_preparation_policy import traces

def test_nonfinite_preserved_strictly_and_never_zero():
    data={'a':float('nan'),'b':float('inf'),'c':float('-inf'),'d':None,'e':0}
    out=decode(encode(data))
    assert math.isnan(out['a']) and out['b']==float('inf') and out['c']==float('-inf')
    assert out['d'] is None and out['e']==0
    assert b'NaN' not in canonical_bytes(encode(data))

def test_frozen_object_roundtrip_preserves_full_schema_and_times():
    t=traces(['ND','—','0'])
    result=apply_cleaning_policy(t,{'method':1},batch_id='batch')
    assert pack_traces(load_traces(pack_traces(t)))==pack_traces(t)
    c=load_cleaning(pack_cleaning(result.result))
    assert pack_cleaning(c)==pack_cleaning(result.result)
    assert math.isnan(c.records[0].parsed_value)
    assert pack_report(load_report(pack_report(result.report)))==pack_report(result.report)

@pytest.mark.parametrize('change',['schema','kind','sha','extra','payload'])
def test_corrupt_envelope_is_rejected(change):
    value=pack_traces(traces(['1']))
    if change=='schema': value['schema']=99
    if change=='kind': value['kind']='evil'
    if change=='sha': value['sha256']='0'*64
    if change=='extra': value['unexpected']=True
    if change=='payload': value['payload']['records'][0]['parsed_value']=999
    with pytest.raises(ValidationError): load_traces(value)

@pytest.mark.parametrize('value',[{'$number':'nope'},{'$number':'nan','extra':1}])
def test_unknown_numeric_tag_rejected(value):
    with pytest.raises(ValidationError): decode(value)
