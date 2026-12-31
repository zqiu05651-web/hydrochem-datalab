"""Content identities and conservative application-level report invalidation.

Batch 10: running identity, registered baseline and acceptance are three
different things.  ``semantic_identity`` only computes the running QC
identity; a combination is *accepted* (已验收/当前) only when the registry
compatibility table explicitly approves the exact running software identity
together with the exact QC extension/policy identities.  Re-registering a
file hash alone never creates acceptance, and superseded registrations are
retained in the registry so old artifacts stay interpretable as history.
"""
import copy
from pathlib import Path
from application import storage
from application.confirmation_policy import fingerprint
from application.calculation_workflow import preparation_fingerprint
from application.errors import ValidationError
from quality_models import POLICY_VERSION, SEMANTIC_PATHS, POLICY_PATHS

RELEASE_ROOT = Path(__file__).resolve().parent.parent


def _running_software_identity():
    from application.repository import software_identity
    return software_identity()


def semantic_identity():
    registry = storage.read_json(RELEASE_ROOT / 'QC_EXTENSION_REGISTRY.json')
    files = registry['files']
    if len(files) != 11 or {row['path'] for row in files} != set(SEMANTIC_PATHS):
        raise ValidationError('QC语义注册集合不完整')
    actual = []
    for row in files:
        relative = Path(row['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ValidationError('QC注册路径非法')
        path = RELEASE_ROOT / relative
        observed = {'path': row['path'], 'bytes': path.stat().st_size,
                    'sha256': storage.file_sha256(path)}
        if observed != row:
            raise ValidationError('QC注册摘要不符：' + row['path'])
        actual.append(observed)
    body = {'algorithm_id': registry['algorithm_id'], 'schema': 1,
            'backend_identity': registry['backend_identity'],
            'policy_version': POLICY_VERSION, 'files': sorted(actual, key=lambda x: x['path'])}
    policy_paths = registry['verification_policy_fingerprint_inputs']
    if len(policy_paths) != 8 or set(policy_paths) != set(POLICY_PATHS):
        raise ValidationError('核实政策注册集合不完整')
    policy = {**body, 'files': [r for r in body['files'] if r['path'] in policy_paths]}
    if len(policy['files']) != 8:
        raise ValidationError('核实政策存在未注册依赖')
    return {'extension_identity': fingerprint(body), 'policy_fingerprint': fingerprint(policy)}


def approved_entry(compat, expected):
    """Require one documented decision and no conflicting exact registration."""
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def matches(row):
        return isinstance(row, dict) and all(row.get(k) == v for k, v in expected.items())

    if not expected or not all(text(v) for v in expected.values()):
        return None
    for key, value in expected.items():
        if key != 'version' and (len(value) != 64 or any(c not in '0123456789abcdef' for c in value)):
            return None
    for key in ('pending_combinations', 'superseded_registrations', 'accepted_combinations'):
        rows = compat.get(key, [])
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            return None
        found = [row for row in rows if matches(row)]
        if key != 'accepted_combinations' and found:
            return None
    if len(found) != 1:
        return None
    entry = found[0]
    record = entry.get('approval_record')
    if (not isinstance(record, dict) or record.get('status') not in ('accepted', 'approved')
            or not text(record.get('approver')) or not text(record.get('approval_basis'))
            or not text(entry.get('scope')) or not text(entry.get('basis'))):
        return None
    return entry


def acceptance_status(identity=None):
    """Explicit compatibility verdict; never inferred from hash equality."""
    live = semantic_identity()
    identity = live if identity is None else identity
    registry = storage.read_json(RELEASE_ROOT / 'QC_EXTENSION_REGISTRY.json')
    compat = registry.get('compatibility') or {}
    running = _running_software_identity()
    result = {'status': 'unapproved', 'running_software_identity': running,
              'registered_backend_baseline': registry.get('backend_identity'),
              'extension_identity': identity.get('extension_identity'),
              'policy_fingerprint': identity.get('policy_fingerprint'),
              'scope': None,
              'reason': '运行身份组合未在兼容表中核准，不得标已验收/当前；'
                        '代码变更须按范围重新验收并保留旧登记后才可登记新组合'}
    key = dict(live, running_software_identity=running)
    entry = approved_entry(compat, key)
    if (entry and identity == live and registry.get('backend_identity')
            == compat.get('registered_backend_baseline')):
        result.update(status='accepted', scope=entry['scope'], reason=entry['basis'])
        return result
    for entry in compat.get('superseded_registrations', []):
        if entry.get('extension_identity') == identity.get('extension_identity'):
            result.update(status='superseded_historical', scope=entry.get('scope'),
                          reason='旧登记保留解释为历史，不得标当前已验收')
            return result
    return result


def input_dependencies(state, batch_id):
    batch = state['batches'][batch_id]
    q = batch.get('quality', {})
    profile = q.get('profiles', {}).get(q.get('profile_id'))
    # Include all real participating batches: pairing/peer edits cannot escape.
    upstream = {bid: {'preparation': preparation_fingerprint(b),
                     'analysis': b.get('analysis', {})}
                for bid, b in state['batches'].items()}
    return fingerprint({'project_inputs': upstream, 'batch_id': batch_id,
                        'profile': profile, 'verifications': q.get('evidence_verifications', {})})


def artifact_current(state, batch_id, artifact, identity=None):
    """Only an approved combination may supply a current scientific result."""
    identity = identity or semantic_identity()
    return (acceptance_status(identity)['status'] == 'accepted'
            and artifact_matches_inputs(state, batch_id, artifact, identity))


def artifact_matches_inputs(state, batch_id, artifact, identity=None):
    """Approval is a separate live gate; its absence is not an upstream edit."""
    identity = identity or semantic_identity()
    if artifact['status'] != 'completed' or artifact['identity'] != identity:
        return False
    if artifact['dependencies'] != input_dependencies(state, batch_id):
        return False
    if artifact['kind'] == 'diagnostics':
        quality = state['batches'][batch_id]['quality']
        source = quality['artifacts'].get(artifact['source_quality_object_id'])
        # 批 07：诊断只在与当前 QC 指针成对时才算当前结果。依赖摘要不含
        # 分支，raw 诊断在 corrected QC 成为当前后仍可能依赖未变——
        # 旧诊断不得与新 QC 并列为当前（B20 类错配）。
        if quality.get('current', {}).get('quality') != artifact['source_quality_object_id']:
            return False
        binding = artifact.get('binding') or {}
        if binding and (binding.get('source_quality_object_id') != artifact['source_quality_object_id']
                        or binding.get('dependencies') != artifact['dependencies']
                        or binding.get('branch') != (source or {}).get('request', {}).get('branch')):
            return False
        return bool(source and source['kind'] == 'quality' and
                    source['value']['sha256'] == artifact['source_quality_payload_sha'] and
                    artifact_matches_inputs(state, batch_id, source, identity))
    return True


def invalidate_quality(state):
    identity = semantic_identity()
    for bid, batch in state['batches'].items():
        for artifact in batch.get('quality', {}).get('artifacts', {}).values():
            if artifact['status'] == 'completed' and not artifact_matches_inputs(state, bid, artifact, identity):
                artifact['status'] = 'invalidated'
                artifact['invalidation_reason'] = '上游输入、配置或语义身份变化；历史保留，请明确重新执行'
    return state


def projected(state):
    return invalidate_quality(copy.deepcopy(state))
