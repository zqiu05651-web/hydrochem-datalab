"""Separate content identity from revision location and audit cutoff freshness."""
from pathlib import Path
from application import storage
from .export_models import digest, require, VERSION

ROOT=Path(__file__).resolve().parents[2]
SEMANTIC_FILES=tuple('interface/batch5/'+n+'.py' for n in (
    'audit_views','export_models','export_codecs','export_dependencies','export_repository','export_service','export_package','verify_bundle'))


def semantic_identity():
    registry=storage.read_json(ROOT/'BATCH5_EXTENSION_REGISTRY.json')
    require(set(r['path'] for r in registry['files'])==set(SEMANTIC_FILES),'导出语义注册集合不符')
    actual=[]
    for row in registry['files']:
        p=ROOT/row['path']
        observed={'path':row['path'],'bytes':p.stat().st_size,'sha256':storage.file_sha256(p)}
        require(row==observed,'导出代码与注册身份不符：'+row['path']);actual.append(observed)
    return {'version':VERSION,'extension_identity':digest({'schema':1,'files':sorted(actual,key=lambda r:r['path']),
        'backend_identity':registry['backend_identity'],'qc_extension_identity':registry['qc_extension_identity']}),
        'backend_identity':registry['backend_identity'],'qc_extension_identity':registry['qc_extension_identity']}


def content_dependencies(state, batch_ids, request, refs):
    # Conservatively include all batches: QC/paired inputs may depend on peers.
    upstream={bid:{'source':b['source'],'parse':b.get('import_parse'),
        'preparation':b.get('preparation',{}),'analysis':b.get('analysis',{}),'quality':b.get('quality',{})}
        for bid,b in state['batches'].items()}
    return {'project_inputs_sha256':digest(upstream),'batch_ids':list(batch_ids),
            'object_refs_sha256':digest(refs),'request_sha256':digest(request),
            'format':{'package_schema':'1.0.0','csv_profile':'utf8-bom-crlf-g15-v1',
                      'precise_schema':'hydrochem-precise-values/1.0.0','sensitive_schema':'1.0.0'}}


def content_status(record,state,identity):
    if record['identity']!=identity:return 'historical',['导出语义身份已变化']
    current=content_dependencies(state,record['batch_ids'],record['request'],record['object_refs'])
    if current!=record['dependencies']:return 'invalidated',['上游输入、结果、确认或范围已变化；原包按历史保留']
    return 'current',[]
