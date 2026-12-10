"""Content identities and conservative application-level report invalidation."""
import copy
from pathlib import Path
from application import storage
from application.confirmation_policy import fingerprint
from application.calculation_workflow import preparation_fingerprint
from application.errors import ValidationError
from quality_models import POLICY_VERSION, SEMANTIC_PATHS, POLICY_PATHS

RELEASE_ROOT = Path(__file__).resolve().parent.parent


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
    identity = identity or semantic_identity()
    if artifact['status'] != 'completed' or artifact['identity'] != identity:
        return False
    if artifact['dependencies'] != input_dependencies(state, batch_id):
        return False
    if artifact['kind'] == 'diagnostics':
        source = state['batches'][batch_id]['quality']['artifacts'].get(artifact['source_quality_object_id'])
        return bool(source and source['kind'] == 'quality' and
                    source['value']['sha256'] == artifact['source_quality_payload_sha'] and
                    artifact_current(state, batch_id, source, identity))
    return True


def invalidate_quality(state):
    identity = semantic_identity()
    for bid, batch in state['batches'].items():
        for artifact in batch.get('quality', {}).get('artifacts', {}).values():
            if artifact['status'] == 'completed' and not artifact_current(state, bid, artifact, identity):
                artifact['status'] = 'invalidated'
                artifact['invalidation_reason'] = '上游输入、配置或语义身份变化；历史保留，请明确重新执行'
    return state


def projected(state):
    return invalidate_quality(copy.deepcopy(state))
