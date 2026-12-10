"""Pure review validation. Textual 'provisional' never grants formal status."""
import copy
from uuid import uuid4
from .errors import ValidationError
from .preparation_models import BASES, REVIEW_STATES, ReviewRecord, now
from . import storage

def fingerprint(value):
    return storage.digest_bytes(storage.canonical_bytes(value))

def validate_review(data, *, target, decision, actor, prior=None):
    if not isinstance(data, dict) or set(data) - {'review_state','basis_type','reason','evidence_refs'}:
        raise ValidationError('核对记录含未知字段')
    state, basis, reason = data.get('review_state'), data.get('basis_type'), data.get('reason','')
    if state not in REVIEW_STATES[1:] or basis not in BASES:
        raise ValidationError('请明确选择草稿或正式确认以及依据类型')
    if not isinstance(reason,str) or len(reason.strip()) < 5:
        raise ValidationError('原因至少5字')
    if state == 'user_confirmed' and basis == 'temporary_inference':
        raise ValidationError('临时推断不能作为正式用户确认')
    refs = data.get('evidence_refs', [])
    if not isinstance(refs,list) or any(not isinstance(r,dict) for r in refs):
        raise ValidationError('依据引用必须为结构化列表')
    semantic = {'target':target, 'decision':decision, 'state':state, 'basis':basis,
                'reason':reason.strip(), 'evidence_refs':refs}
    return ReviewRecord(str(uuid4()),copy.deepcopy(target),state,basis,actor,now(),reason.strip(),
        tuple(copy.deepcopy(refs)),copy.deepcopy(decision),fingerprint(semantic),prior)

def formal(review):
    return bool(review and review['review_state'] == 'user_confirmed'
                and review['basis_type'] != 'temporary_inference')

def check_evidence(refs, records, *, source_sha, sheet, columns, rows):
    found=[]
    required={(r,c) for r in rows for c in columns}
    covered=set()
    for ref in refs:
        evidence = next((e for e in records if e['evidence_id'] == ref.get('evidence_id')),None)
        if evidence is None or ref.get('source_sha256') != evidence['source_sha256']:
            raise ValidationError('证据不存在或SHA不匹配')
        scope=evidence['applies_to']
        if scope['source_sha256'] != source_sha or scope['sheet'] != sheet:
            raise ValidationError('证据适用范围不覆盖当前目标')
        covered.update(required & {(r,c) for r in scope.get('rows',rows) for c in scope['columns']})
        if ref.get('source_locator') != evidence['source_locator']:
            raise ValidationError('证据定位不匹配')
        found.append(evidence)
    if refs and not required<=covered:
        raise ValidationError('证据适用范围不覆盖当前目标')
    return found
