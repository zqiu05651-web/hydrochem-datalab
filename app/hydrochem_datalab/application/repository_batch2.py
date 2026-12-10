"""Additive batch 2 publisher: unchanged four-step protocol, candidate audit hook.

Batch 1's publisher and registered hashes remain untouched. There is no recovery
engine, audit repair or cross-file transaction claim.
"""
import copy
from uuid import uuid4
from .repository import ProjectRepository
from . import storage
from .audit_facade import adapter_for, checked_store
from .errors import ProjectBlockedError, StaleRevisionError, ValidationError
from .models import CommandResult, ProjectView, SCHEMA_VERSION
from .preparation_codecs import load_traces, load_cleaning, load_report

class Batch2Repository(ProjectRepository):
    def inspect(self):
        view=super().inspect()
        if view.state is None:
            return view
        try:
            events={e.event_id:e for e in checked_store(self.database_path).query_events()}
            cursor=view.revision_id
            while cursor:
                manifest=storage.read_json(self.root/'revisions'/cursor/'manifest.json')
                end=events[manifest['terminal_event_id']]
                for event_id in end.details.get('required_event_ids',()):
                    event=events[event_id]
                    if (event.project_id!=manifest['project_id'] or event.batch_id!=manifest['batch_id']
                            or not end.sequence>event.sequence):
                        raise ValidationError('必要审计的业务上下文或顺序不匹配')
                for batch in manifest['state']['batches'].values():
                    prep=batch.get('preparation',{})
                    if prep and prep.get('schema')!=1:
                        raise ValidationError('未知准备快照schema')
                    for artifact in prep.get('artifacts',{}).values():
                        if artifact['kind']=='traces':
                            load_traces(artifact['value'])
                            load_report(artifact['report'])
                        elif artifact['kind']=='cleaning':
                            load_cleaning(artifact['value'])
                            load_report(artifact['report'])
                        else:
                            raise ValidationError('未知准备对象类型')
                cursor=manifest['parent_revision_id']
            return view
        except Exception as exc:
            return ProjectView(view.path,view.project_id,view.revision_id,False,
                view.blockers+(f'准备对象/必要审计校验失败：{type(exc).__name__}：{exc}',),None)

    def publish(self, *, project, command_id, fingerprint, batch_id, object_id,
                started_type, terminal_type, build_state, expected_revision, initial=False,
                sample_ids=(), audit_details=None, object_type=None, audit_candidate=None):
        command_id=storage.uuid_text(command_id)
        if initial:
            previous,parent_hash,state=None,None,{'batches':{}}
        else:
            view=self.require_writable()
            old=self.root/'intents'/(command_id+'.json')
            if old.exists():
                intent=storage.read_json(old)
                if intent['fingerprint']!=fingerprint:
                    raise ValidationError('同一command_id不得用于不同输入')
                return CommandResult(intent['revision_id'],command_id,intent['object_id'],
                                     (intent['terminal_event_id'],),reused=True)
            if expected_revision!=view.revision_id:
                raise StaleRevisionError('页面版本已变化，请重新读取后提交')
            previous,state=view.revision_id,copy.deepcopy(view.state)
            parent_hash=storage.read_json(self.root/'current.json')['manifest_sha256']
        revision,terminal_id=str(uuid4()),str(uuid4())
        participants=sorted(set(sample_ids))
        context=dict(audit_details or {})
        kind=object_type or ('project' if initial else 'source_workbook')
        intent=dict(schema_version=SCHEMA_VERSION,command_id=command_id,project_id=project['project_id'],
            revision_id=revision,parent_revision_id=previous,fingerprint=fingerprint,
            terminal_event_id=terminal_id,batch_id=batch_id,object_id=object_id,
            sample_ids=participants,started_type=started_type,terminal_type=terminal_type)
        phase,business_error='intent',None
        try:
            storage.atomic_json(self.root/'intents'/(command_id+'.json'),intent)
            phase='audit_start'
            if initial:
                from audit_trail.store import AuditStore
                store=AuditStore(self.database_path)
            else:
                store=checked_store(self.database_path)
            adapter=adapter_for(store,project,self.actor,batch_id)
            start=adapter.record(started_type,status='started',object_type=kind,object_id=object_id,
                sample_ids=participants,details={**context,'command_id':command_id})
            phase='candidate'
            directory=self.root/'revisions'/revision
            directory.mkdir()
            old_parse={b:item.get('import_parse',{}).get('fingerprint') for b,item in state['batches'].items()}
            try:
                state=build_state(state,directory,batch_id)
                for b,item in state['batches'].items():
                    if b in old_parse and old_parse[b]!=item.get('import_parse',{}).get('fingerprint') and item.get('preparation'):
                        from .preparation_workflow import invalidate
                        invalidate(item['preparation'],'上游工作表/解析变更',traces=True)
                        item['preparation']['mapping_valid']=False
            except Exception as exc:
                business_error=exc
                phase='business_failure_audit'
                adapter.record('operation_failed',status='failed',parent_event_id=start.event_id,
                    object_type=kind,object_id=object_id,sample_ids=participants,
                    details={'command_id':command_id},error={'category':type(exc).__name__})
                raise
            manifest={**{k:intent[k] for k in ('schema_version','project_id','revision_id',
                'parent_revision_id','command_id','fingerprint','terminal_event_id','batch_id','object_id')},
                'parent_manifest_sha256':parent_hash,'state':state}
            storage.write_new_json(directory/'manifest.json',manifest)
            manifest_hash=storage.file_sha256(directory/'manifest.json')
            phase='candidate_audit'
            audit_result=audit_candidate(adapter,state,batch_id) if audit_candidate else ()
            if isinstance(audit_result,dict):
                required=tuple(audit_result['event_ids'])
                context.update(audit_result.get('details',{}))
            else:
                required=tuple(audit_result)
            phase='audit_completion'
            terminal=adapter.record(terminal_type,parent_event_id=start.event_id,event_id=terminal_id,
                object_type=kind,object_id=object_id,sample_ids=participants,
                details={**context,'command_id':command_id,'revision_id':revision,'fingerprint':fingerprint,
                         'manifest_sha256':manifest_hash,'required_event_ids':list(required)})
            phase='pointer'
            storage.atomic_json(self.root/'current.json',dict(schema_version=SCHEMA_VERSION,
                revision_id=revision,manifest_sha256=manifest_hash,terminal_event_id=terminal.event_id,
                terminal_event_hash=terminal.event_hash))
            return CommandResult(revision,command_id,object_id,(start.event_id,*required,terminal.event_id))
        except Exception as exc:
            raise self._block(phase,exc,business_error) from exc
