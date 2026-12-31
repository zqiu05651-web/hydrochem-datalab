"""Separate content identity from revision location and audit cutoff freshness.

Batch 10: running identity, registered baseline and acceptance are distinct.
``semantic_identity`` computes the running export identity; acceptance
requires an explicit compatibility-table entry for the exact combination
(running software + backend baseline + QC extension + export extension).
Updating a registered hash alone never creates acceptance; superseded
registrations stay in the registry so old packages/receipts remain
interpretable under their original identity as history.
"""
from pathlib import Path
from application import storage
from .export_models import digest, require, VERSION
from quality_dependencies import approved_entry, acceptance_status as qc_acceptance


def _running_software_identity():
    from application.repository import software_identity
    return software_identity()

ROOT=Path(__file__).resolve().parents[2]
SEMANTIC_FILES=tuple('interface/batch5/'+n+'.py' for n in (
    'audit_views','export_models','export_codecs','export_dependencies','export_repository','export_service','export_package','verify_bundle'))


def semantic_identity():
    registry=storage.read_json(ROOT/'BATCH5_EXTENSION_REGISTRY.json')
    require(len(registry['files'])==len(SEMANTIC_FILES) and set(r['path'] for r in registry['files'])==set(SEMANTIC_FILES),'导出语义注册集合不符')
    actual=[]
    for row in registry['files']:
        p=ROOT/row['path']
        observed={'path':row['path'],'bytes':p.stat().st_size,'sha256':storage.file_sha256(p)}
        require(row==observed,'导出代码与注册身份不符：'+row['path']);actual.append(observed)
    # Bind the running QC implementation. The historical registry field remains
    # unchanged and cannot stand in for a different runtime combination.
    from quality_dependencies import semantic_identity as qc_identity
    qc = qc_identity()['extension_identity']
    return {'version':VERSION,'extension_identity':digest({'schema':1,'files':sorted(actual,key=lambda r:r['path']),
        'backend_identity':registry['backend_identity'],'qc_extension_identity':qc}),
        'backend_identity':registry['backend_identity'],'qc_extension_identity':qc}


def acceptance_status(identity=None):
    """Explicit compatibility verdict for an export identity combination."""
    live = semantic_identity()
    identity = live if identity is None else identity
    registry = storage.read_json(ROOT / 'BATCH5_EXTENSION_REGISTRY.json')
    compat = registry.get('compatibility') or {}
    running = _running_software_identity()
    result = {'status': 'unapproved', 'running_software_identity': running,
              'registered_backend_baseline': registry.get('backend_identity'),
              'identity': dict(identity), 'scope': None,
              'reason': '运行身份组合未在兼容表中核准，不得标已验收/当前；'
                        '代码变更须按范围重新验收并保留旧登记后才可登记新组合'}
    entry = approved_entry(compat, dict(live, running_software_identity=running))
    if entry and identity == live and live['backend_identity'] == compat.get('registered_backend_baseline'):
        qc = qc_acceptance()
        if (qc['status'] == 'accepted' and qc['running_software_identity'] == running
                and qc['registered_backend_baseline'] == live['backend_identity']
                and qc['extension_identity'] == live['qc_extension_identity']):
            result.update(status='accepted', scope=entry['scope'], reason=entry['basis'])
            return result
    for entry in compat.get('superseded_registrations', []):
        if (entry.get('extension_identity') == identity.get('extension_identity')
                and entry.get('qc_extension_identity') == identity.get('qc_extension_identity')):
            result.update(status='superseded_historical', scope=entry.get('scope'),
                          reason='旧登记保留解释为历史，不得标当前已验收')
            return result
    return result


def identity_acceptance_for_package(identity, claim=None):
    """Verdict for a packaged identity, independent of the running code.

    Old packages keep their original identity: accepted only if that exact
    combination is in the table, superseded if retained as an old
    registration, otherwise unapproved/legacy -- never silently upgraded.
    """
    if not isinstance(identity, dict) or not identity:
        return {'status': 'legacy_no_identity_block', 'identity': identity,
                'scope': None,
                'reason': '旧包未携带身份块，只能按原生产版本解释为历史，'
                          '不得标当前已验收'}
    registry = storage.read_json(ROOT / 'BATCH5_EXTENSION_REGISTRY.json')
    compat = registry.get('compatibility') or {}
    # No implicit upgrade of pre-approval packages, even with an identical extension.
    if (isinstance(claim, dict) and claim.get('identity') == identity
            and claim.get('status') == 'accepted'
            and claim.get('non_release_dev', False) is False
            and set(identity) == {'version','extension_identity','backend_identity','qc_extension_identity'}
            and claim.get('registered_backend_baseline') == identity.get('backend_identity')
            == registry.get('backend_identity') == compat.get('registered_backend_baseline')):
        entry = approved_entry(compat, dict(identity, running_software_identity=claim.get('running_software_identity')))
        if entry:
            return {'status': 'accepted', 'identity': dict(identity),
                    'scope': entry['scope'], 'reason': entry['basis']}
    for entry in compat.get('superseded_registrations', []):
        if (entry.get('extension_identity') == identity.get('extension_identity')
                and entry.get('qc_extension_identity')
                == identity.get('qc_extension_identity')):
            return {'status': 'superseded_historical', 'identity': dict(identity),
                    'scope': entry.get('scope'),
                    'reason': '旧登记保留解释为历史，不得标当前已验收'}
    return {'status': 'unapproved', 'identity': dict(identity), 'scope': None,
            'reason': '包内身份组合未在兼容表中核准，不得标已验收'}


def content_dependencies(state, batch_ids, request, refs):
    # Conservatively include all batches in the invalidation hash: QC/paired
    # inputs may depend on peers. This is a hash only; no peer content is
    # disclosed by it. Actual package disclosure is scoped in export_service.
    upstream={bid:{'source':b['source'],'parse':b.get('import_parse'),
        'preparation':b.get('preparation',{}),'analysis':b.get('analysis',{}),'quality':b.get('quality',{})}
        for bid,b in state['batches'].items()}
    authorizations=request.get('disclosure_authorizations',[])
    return {'project_inputs_sha256':digest(upstream),'batch_ids':list(batch_ids),
            'object_refs_sha256':digest(refs),'request_sha256':digest(request),
            'disclosure':{'scope_batch_ids':list(batch_ids),
                'authorized_batch_ids':sorted(set(batch_ids)|{a['batch_id'] for a in authorizations}),
                'authorizations':authorizations},
            'format':{'package_schema':'1.0.0','csv_profile':'utf8-bom-crlf-g15-v1',
                      'precise_schema':'hydrochem-precise-values/1.0.0','sensitive_schema':'1.0.0'}}


def content_status(record,state,identity):
    if record['identity']!=identity:return 'historical',['导出语义身份已变化']
    acceptance=acceptance_status(identity)
    reasons=[]
    if acceptance['status']!='accepted':
        reasons.append('身份组合未核准（'+acceptance['status']+'）：'+acceptance['reason'])
    current=content_dependencies(state,record['batch_ids'],record['request'],record['object_refs'])
    recorded=dict(record['dependencies'])
    producer=recorded.pop('producer_approval', None)
    # A later approval must not silently upgrade a pre-approval package.
    expected={k:acceptance[k] for k in ('running_software_identity','status')}
    # declaration_sha256 binds the exact in-package disclosure declaration
    # (files/samples/reasons) for receipt cross-checks; it is not recomputable
    # from current state, so freshness compares everything else exactly.
    if isinstance(recorded.get('disclosure'),dict) and 'declaration_sha256' in recorded['disclosure']:
        recorded={**recorded,'disclosure':{k:v for k,v in recorded['disclosure'].items()
                                            if k!='declaration_sha256'}}
    if current != recorded:
        # An incomplete old record cannot prove a change, nor authorize release.
        if reasons and not recorded.get('project_inputs_sha256'):
            return 'unapproved_identity', reasons
        return 'invalidated', ['上游输入、结果、确认或范围已变化；原包按历史保留', *reasons]
    if reasons:
        return 'unapproved_identity', reasons
    if producer != expected:
        return 'historical',['缺少相符的生产时核准依据，仅可按历史查看']
    return 'current',[]
