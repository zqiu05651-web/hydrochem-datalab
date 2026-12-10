"""Read-only global audit projection; filter before pagination, pin revision/head."""
from application.audit_facade import checked_store
from application import storage
from .export_models import require,digest,NATIVE_FILTERS
from .export_repository import ExportRepository


class AuditQueryService:
    def __init__(self,path,*,actor):self.repository=ExportRepository(path,actor)

    def query(self,filters,*,expected_revision,cursor=None,page_size=50):
        require(type(filters) is dict and not set(filters)-NATIVE_FILTERS-{'object_id','status','object_type'},'未知查询字段')
        require(type(page_size) is int and 1<=page_size<=500,'页面大小必须在1到500之间')
        view=self.repository.require_writable();require(view.revision_id==expected_revision,'查询版本已变化')
        require(filters.get('project_id',view.project_id)==view.project_id,'查询不可跨项目')
        store=checked_store(self.repository.database_path)
        summary=store.get_audit_summary();anchor={'revision_id':view.revision_id,'sequence':summary['database_event_count'],
            'head_hash':summary['head_hash'],'query_fingerprint':digest(filters)}
        offset=0
        if cursor:
            require(type(cursor) is dict and set(cursor)==set(anchor)|{'next_offset'} and all(cursor[k]==v for k,v in anchor.items()),'审计截面已变化，请重新查询')
            offset=cursor['next_offset'];require(type(offset) is int and offset>=0,'非法分页游标')
        events=store.query_events(**{k:v for k,v in filters.items()if k in NATIVE_FILTERS})
        matched=[e.to_dict()for e in events if all(getattr(e,k)==v for k,v in filters.items()if k not in NATIVE_FILTERS)]
        page=matched[offset:offset+page_size]
        # Detect concurrent external audit writes as well as application revisions.
        end=store.get_audit_summary();pointer=storage.read_json(self.repository.root/'current.json')
        require(end['head_hash']==anchor['head_hash'] and pointer['revision_id']==view.revision_id,'查询期间项目或审计已变化')
        next_cursor={**anchor,'next_offset':offset+page_size}if offset+page_size<len(matched)else None
        return {'project_id':view.project_id,'anchor':anchor,'matched_total':len(matched),'events':page,'next_cursor':next_cursor}

    def get_status(self,*,checkpoint_path=None,full_export_path=None):
        view=self.repository.inspect()
        require(view.state is not None,'项目证据不可核验：'+'；'.join(view.blockers))
        store=checked_store(self.repository.database_path);summary=store.get_audit_summary()
        checkpoint=None;checkpoint_error=None;checkpoint_status='not_supplied';export_status='not_supplied'
        if checkpoint_path:
            from pathlib import Path
            if not Path(checkpoint_path).is_file():checkpoint_status='missing'
            else:
                try:
                    checkpoint=store.verify_checkpoint(checkpoint_path,full_export_path=full_export_path)
                    checkpoint_status=checkpoint.status;export_status=checkpoint.export_status
                except Exception as exc:
                    checkpoint_status='unverifiable';checkpoint_error=type(exc).__name__+': '+str(exc)
        return {'project_id':view.project_id,'revision_id':view.revision_id,'summary':summary,'writes_allowed':view.writes_allowed,
                'blockers':list(view.blockers),'checkpoint_status':checkpoint_status,
                'checkpoint_export_status':export_status,'checkpoint_error':checkpoint_error}

    def get_object_audit(self,ref,*,expected_revision):
        view=self.repository.require_writable();require(view.revision_id==expected_revision and view.project_id==ref['project_id'],'版本或项目不符')
        store=checked_store(self.repository.database_path);events=store.query_events()
        ids={ref['start_event_id'],ref['terminal_event_id'],*ref['required_event_ids']}
        return {'direct':[e.to_dict()for e in events if e.object_id==ref['object_id']],
                'relation_context':[e.to_dict()for e in events if e.event_id in ids and e.object_id!=ref['object_id']],
                'notice':'仅显示实际已记录事件，不补造历史细粒度事件。'}
