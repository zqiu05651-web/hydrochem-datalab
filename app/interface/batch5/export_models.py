"""Versioned contracts; publication, content and audit freshness are independent."""
from dataclasses import dataclass, asdict, fields
from datetime import datetime, timezone
from pathlib import PurePosixPath
import re
from application import storage
from application.errors import ValidationError

VERSION = 'stage4-batch5-export-0.2.0'
PACKAGE_SCHEMA = '1.0.0'
PRECISE_SCHEMA = 'hydrochem-precise-values/1.0.0'
NATIVE_FILTERS = frozenset(('project_id','batch_id','sample_id','event_type','start_time','end_time','audit_run_id','actor'))
MODES = ('minimal_results','audit_full','audit_excerpt')
NOTICE = '外部处理结果获准采用；修正依据未独立核实。采用批准不等于修正科学性核实。'


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def exact(value, keys, label):
    require(type(value) is dict and set(value) == set(keys), '字段不符：' + label)


def digest(value):
    return storage.digest_bytes(storage.canonical_bytes(value))


def json_document(value):
    """Reject duplicate keys and nonstandard JSON nonfinite literals."""
    import json
    def unique(pairs):
        result={}
        for k,v in pairs:
            require(k not in result,'JSON含重复字段');result[k]=v
        return result
    def invalid(text):raise ValidationError('非法JSON常量：'+text)
    return json.loads(value,object_pairs_hook=unique,parse_constant=invalid)


def sha_text(value):
    require(isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None,'非法SHA256')


def relative(value):
    require(isinstance(value,str) and value and '\\' not in value and ':' not in value,'非法相对路径')
    p=PurePosixPath(value)
    require(not p.is_absolute() and '..' not in p.parts and p.as_posix()==value and not value.endswith('/'),'路径不规范')
    return value


def timestamp(value):
    require(isinstance(value,str),'时间必须是ISO8601文本')
    d=datetime.fromisoformat(value)
    require(d.tzinfo is not None,'时间缺少时区')


def now():
    return datetime.now(timezone.utc).isoformat()


def normalize_authorizations(value):
    """Explicit per-batch disclosure authorizations for true cross-batch
    dependencies. Absent/empty stays absent so pre-B1 stored requests keep
    normalizing to themselves (historical records remain loadable)."""
    require(type(value) is list,'disclosure_authorizations必须是列表')
    result=[]
    for item in value:
        exact(item,('batch_id','reason','acknowledged'),'disclosure_authorization')
        storage.uuid_text(item['batch_id'])
        require(isinstance(item['reason'],str) and len(item['reason'].strip())>=5,
                '跨批披露授权须写明至少5字理由')
        require(item['acknowledged'] is True,'跨批披露授权须显式确认acknowledged=true')
        result.append({'batch_id':item['batch_id'],'reason':item['reason'].strip(),'acknowledged':True})
    require(len({x['batch_id'] for x in result})==len(result),'跨批披露授权批次重复')
    return sorted(result,key=lambda x:x['batch_id'])


def normalize_request(request):
    require(type(request) is dict and not set(request)-{'mode','batch_id','object_ids','allow_partial','filters','disclosure_authorizations'},'导出请求含未知字段')
    r={'mode':'minimal_results','batch_id':None,'object_ids':[],'allow_partial':False,'filters':{},**request}
    authorizations=normalize_authorizations(r.pop('disclosure_authorizations',[]))
    if authorizations:r['disclosure_authorizations']=authorizations
    require(r['mode'] in MODES,'未知导出模式')
    if r['batch_id'] is not None: storage.uuid_text(r['batch_id'])
    require(type(r['object_ids']) is list and all(isinstance(x,str) for x in r['object_ids'])
            and len(r['object_ids'])==len(set(r['object_ids'])),'对象选择重复或非法')
    r['object_ids']=sorted(r['object_ids'])
    require(type(r['allow_partial']) is bool,'allow_partial必须显式布尔值')
    require(type(r['filters']) is dict and not set(r['filters'])-NATIVE_FILTERS,'审计摘录仅支持Stage3C已有filters；不支持object_id/status/limit')
    require(all(isinstance(v,str) and v for v in r['filters'].values()),'审计filters必须是非空文本')
    require(r['mode']=='audit_excerpt' or not r['filters'],'只有摘录允许筛选')
    require(r['mode']=='minimal_results' or not r['object_ids'],'审计模式不接受结果对象选择')
    require(r['mode']!='audit_full' or r['batch_id'] is None,'完整审计必须是整个项目；批次审计请选择摘录')
    if r['batch_id'] is not None and r['mode']=='audit_excerpt':
        require(r['filters'].get('batch_id',r['batch_id'])==r['batch_id'],'批次筛选冲突')
        r['filters']={**r['filters'],'batch_id':r['batch_id']}
    return r


def replay_message(result):
    return ('该命令此前已完成，结果见版本 '+result.revision_id+'。' if result.reused
            else '本次结果已保存至版本 '+result.revision_id+'。')


def failure_details(error):
    """Keep both business and failure-audit errors visible without changing records."""
    def describe(exc):return None if exc is None else {'type':type(exc).__name__,'message':str(exc)}
    return {'phase':getattr(error,'phase',None),'primary_error':describe(getattr(error,'original_error',error)),
            'business_error':describe(getattr(error,'business_error',None)),
            'failure_marker_error':describe(getattr(error,'lock_error',None))}


@dataclass(frozen=True)
class ExportRecord:
    schema:int
    export_id:str
    project_id:str
    batch_id:object
    batch_ids:list
    created_at:str
    created_by:str
    build_status:str
    request:dict
    scope:dict
    object_refs:list
    read_revision_id:str
    read_manifest_sha256:str
    dependencies:dict
    dependencies_sha256:str
    audit_anchor:dict
    identity:dict
    files:list
    package:dict
    manifest:dict
    publication:dict
    limitations:list

    def to_dict(self): return asdict(self)

    @classmethod
    def load(cls,r):
        exact(r,[f.name for f in fields(cls)],'ExportRecord')
        require(type(r['schema']) is int and r['schema']==1,'未知ExportRecord schema')
        for k in ('export_id','project_id','read_revision_id'): storage.uuid_text(r[k])
        timestamp(r['created_at'])
        require(isinstance(r['created_by'],str) and bool(r['created_by'].strip()) and r['build_status']=='built','非法构建状态')
        require(normalize_request(r['request'])==r['request'],'非规范请求')
        require(r['batch_ids']==sorted(set(r['batch_ids'])),'重复批次')
        for bid in r['batch_ids']: storage.uuid_text(bid)
        require(r['batch_id']==r['request']['batch_id'],'范围批次不一致')
        exact(r['scope'],('kind','batch_ids','coverage','missing'),'scope')
        require(r['scope']['batch_ids']==r['batch_ids'] and r['scope']['kind'] in ('project','batch')
                and r['scope']['coverage'] in ('complete','partial'),'非法范围')
        for k in ('read_manifest_sha256','dependencies_sha256'): sha_text(r[k])
        require(r['dependencies_sha256']==digest(r['dependencies']),'依赖摘要不符')
        exact(r['identity'],('version','extension_identity','backend_identity','qc_extension_identity'),'identity')
        for k in ('extension_identity','backend_identity','qc_extension_identity'): sha_text(r['identity'][k])
        exact(r['audit_anchor'],('database_id','sequence','event_count','head_hash'),'audit_anchor')
        storage.uuid_text(r['audit_anchor']['database_id']);sha_text(r['audit_anchor']['head_hash'])
        require(type(r['audit_anchor']['sequence']) is int and r['audit_anchor']['sequence']==r['audit_anchor']['event_count'],'审计截面不符')
        require(type(r['object_refs']) is list,'对象引用必须是列表')
        for ref in r['object_refs']:
            exact(ref,('project_id','producer_revision_id','producer_manifest_sha256','read_revision_id','batch_ids',
                'namespace','kind','object_id','payload_sha256','context_sha256','dependencies','current_status','reasons',
                'audit_run_id','start_event_id','terminal_event_id','required_event_ids','source_refs'),'ObjectRef')
            require(ref['project_id']==r['project_id'] and set(ref['batch_ids'])<=set(r['batch_ids']),'跨项目/批次对象')
            for k in ('producer_manifest_sha256','payload_sha256','context_sha256'):sha_text(ref[k])
            for k in ('producer_revision_id','read_revision_id','audit_run_id','start_event_id','terminal_event_id'):storage.uuid_text(ref[k])
        exact(r['publication'],('producer_revision_id','command_id','fingerprint','start_event_id','terminal_event_id',
                                'started_type','terminal_type','audit_run_id'),'publication')
        for k in ('producer_revision_id','command_id','start_event_id','terminal_event_id','audit_run_id'):storage.uuid_text(r['publication'][k])
        sha_text(r['publication']['fingerprint'])
        require(r['publication']['started_type']=='report_export_started'
                and r['publication']['terminal_type']==('report_exported' if r['request']['mode']=='minimal_results' else 'audit_exported'),'导出审计类型不符')
        require(type(r['files']) is list and r['files'],'缺少文件清单')
        paths=[]
        for row in r['files']:
            exact(row,('path','purpose','format','format_schema','media_type','bytes','sha256'),'file')
            relative(row['path']);sha_text(row['sha256'])
            require(type(row['bytes']) is int and row['bytes']>=0,'非法文件大小');paths.append(row['path'])
        require(len(paths)==len(set(x.casefold() for x in paths)),'重复文件路径')
        for key in ('package','manifest'):
            exact(r[key],('path','bytes','sha256'),key);relative(r[key]['path']);sha_text(r[key]['sha256'])
            require(type(r[key]['bytes']) is int and r[key]['bytes']>0,'缺少包或manifest字节')
        require(type(r['limitations']) is list,'缺少限制说明')
        return cls(**r)
