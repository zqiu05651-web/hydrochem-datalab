"""Batch3 publisher: unchanged four phases, explicit CBE blocked outcome.

The intent declares both permitted terminal types before candidate computation.
No history repair, cross-file atomicity claim or automatic recovery.
"""
import copy
from pathlib import Path
from uuid import uuid4
from .repository import ProjectRepository, software_identity
from . import storage
from .audit_facade import adapter_for, checked_store
from .errors import ProjectBlockedError, StaleRevisionError, ValidationError
from .models import CommandResult, ProjectView, SCHEMA_VERSION
from .calculation_models import VERSION
from .preparation_codecs import load_traces, load_cleaning, load_report, unpack
from .calculation_codecs import load_pairing, load_verified
from .calculation_workflow import invalidate_analysis, check_links


class CalculationRepository(ProjectRepository):
    @staticmethod
    def _terminal_valid(event, intent, manifest):
        blocked = intent.get('blocked_terminal_type')
        if blocked is not None:
            if (blocked != 'cbe_computation_blocked' or
                    intent['started_type'] != 'cbe_computation_started' or
                    intent['terminal_type'] != 'cbe_computation_completed' or
                    manifest.get('blocked_terminal_type') != blocked):
                return False
            a = manifest['state']['batches'][intent['batch_id']]['analysis']['artifacts'][intent['object_id']]
            if a['kind'] != 'cbe':
                return False
            if a['outcome'] == 'blocked':
                return event.event_type == blocked and event.status == 'blocked' and a['value'] is None and bool(a['reasons'])
        return event.status == 'success' and event.event_type == intent['terminal_type']

    def _intent_blocked(self, intent):
        events = checked_store(self.database_path).query_events()
        return next(e for e in events if e.event_id == intent['terminal_event_id']).status == 'blocked'

    @staticmethod
    def _validate_state(manifest, events, end):
        for eid in end.details.get('required_event_ids', ()):
            e = events[eid]
            if e.project_id != manifest['project_id'] or e.batch_id != manifest['batch_id'] or not end.sequence > e.sequence:
                raise ValidationError('必要审计上下文或顺序不符')
        for batch in manifest['state']['batches'].values():
            prep = batch.get('preparation', {})
            if prep and prep.get('schema') != 1:
                raise ValidationError('未知准备schema')
            for evidence in prep.get('evidence_records', []):
                if evidence['source_file'] != 'batch_source':
                    path = Path(evidence['source_file'])
                    if not path.is_file() or storage.file_sha256(path) != evidence['source_sha256']:
                        raise ValidationError('来源依据原件已变化或不可读取，不能沿用旧确认')
            for a in prep.get('artifacts', {}).values():
                if a['kind'] == 'traces':
                    load_traces(a['value'])
                elif a['kind'] == 'cleaning':
                    load_cleaning(a['value'])
                else:
                    raise ValidationError('未知准备对象')
                load_report(a['report'])
            analysis = batch.get('analysis', {})
            if analysis and analysis.get('schema') != 1:
                raise ValidationError('未知分析schema')
            for aid, a in analysis.get('artifacts', {}).items():
                if a['object_id'] != aid or a['status'] not in ('completed', 'blocked', 'awaiting_confirmation', 'invalidated'):
                    raise ValidationError('分析对象身份/状态不符')
                if a['kind'] == 'pairing':
                    check_links(a, load_report(a['report']))
                elif a['kind'] == 'cbe':
                    if a['outcome'] == 'completed':
                        load_verified(a['value'])
                        unpack(a['source'], 'calculation_source')
                        load_report(a['report'])
                    elif a['outcome'] != 'blocked' or a['value'] is not None or not a['reasons']:
                        raise ValidationError('阻断对象含伪结果或无原因')
                elif a['kind'] == 'source_confirmation':
                    load_report(a['report'])
                else:
                    raise ValidationError('未知分析对象')
            for aid in analysis.get('current', {}).values():
                if aid not in analysis['artifacts']:
                    raise ValidationError('当前分析指针不存在')

    def inspect(self):
        blockers, state, revision, project_id = [], None, None, None
        if self._fault:
            blockers.append(self._fault)
        try:
            if (self.root / ".write_blocked.json").exists():
                blockers.append("上次写入失败，需人工核查；不提供自动修复")
            if any(self.root.glob(".*.tmp")) or any((self.root / "intents").glob(".*.tmp")):
                blockers.append("发现未完成的临时记录，需人工核查")
            project = storage.read_json(self.root / "project.json")
            project_id = storage.uuid_text(project["project_id"])
            storage.uuid_text(project["audit_run_id"])
            if project.get("software_version") != VERSION:
                raise ProjectBlockedError("请使用匹配的独立旧版本打开旧项目；不自动迁移")
            if project["schema_version"] != SCHEMA_VERSION:
                raise ProjectBlockedError("未知项目 schema；禁止自动迁移")
            if project["software_identity"] != software_identity():
                raise ProjectBlockedError("项目所用代码身份已变化；只读核查，禁止静默重算")
            store = checked_store(self.database_path)
            events = {event.event_id: event for event in store.query_events()}
            if any(event.project_id != project_id or event.audit_run_id != project["audit_run_id"]
                   for event in events.values()):
                raise ProjectBlockedError("审计项目/运行身份不匹配")
            if any(event.event_type == "run_completed" for event in events.values()):
                blockers.append("审计运行已结束；批次1不提供重建运行功能")
            pointer = storage.read_json(self.root / "current.json")
            revision = pointer["revision_id"]
            if pointer["schema_version"] != SCHEMA_VERSION:
                raise ProjectBlockedError("未知指针 schema")
            cursor, expected = revision, pointer["manifest_sha256"]
            manifests, intent_ids = {}, set()
            while cursor is not None:
                if cursor in manifests:
                    raise ProjectBlockedError("快照父版本出现环")
                manifest = self._read_manifest(cursor, expected)
                manifests[cursor] = manifest
                if manifest["project_id"] != project_id:
                    raise ProjectBlockedError("快照项目身份不匹配")
                command = storage.uuid_text(manifest["command_id"])
                intent = storage.read_json(self.root / "intents" / (command + ".json"))
                for key in ("command_id", "project_id", "revision_id", "parent_revision_id",
                            "fingerprint", "terminal_event_id", "batch_id", "object_id"):
                    if manifest[key] != intent[key]:
                        raise ProjectBlockedError("意图与候选快照不一致：" + key)
                event = events[manifest["terminal_event_id"]]
                for key in ("command_id", "revision_id", "fingerprint"):
                    if event.details.get(key) != manifest[key]:
                        raise ProjectBlockedError("终结审计与快照不一致：" + key)
                if (event.details.get("manifest_sha256") != expected or not self._terminal_valid(event, intent, manifest) or
                        
                        event.batch_id != intent["batch_id"] or event.object_id != intent["object_id"] or
                        tuple(event.sample_ids) != tuple(intent["sample_ids"])):
                    raise ProjectBlockedError("终结审计与候选摘要/业务上下文不一致")
                start = events[event.parent_event_id]
                if (start.event_type != intent["started_type"] or
                        start.details.get("command_id") != command):
                    raise ProjectBlockedError("开始审计与意图不一致")
                if cursor == revision and (pointer["terminal_event_id"] != event.event_id or
                                            pointer["terminal_event_hash"] != event.event_hash):
                    raise ProjectBlockedError("当前指针与审计终结证据不一致")
                for source in manifest["state"]["batches"].values():
                    path = storage.relative_file(self.root, source["source"]["path"])
                    if (storage.file_sha256(path) != source["source"]["sha256"] or
                            path.stat().st_size != source["source"]["size"]):
                        raise ProjectBlockedError("原件副本 SHA256/大小已变化")
                self._validate_state(manifest, events, event)
                intent_ids.add(command)
                cursor, expected = manifest["parent_revision_id"], manifest["parent_manifest_sha256"]
            # Only validated current state becomes visible; unrelated orphan evidence blocks writes.
            state = invalidate_analysis(copy.deepcopy(manifests[revision]["state"]))
            disk_intents = {p.stem for p in (self.root / "intents").glob("*.json")}
            if disk_intents != intent_ids:
                blockers.append("存在未发布/未闭合意图，禁止所有写操作，请核查 intents 目录")
            revision_dirs = {p.name for p in (self.root / "revisions").iterdir() if p.is_dir()}
            if revision_dirs != set(manifests):
                blockers.append("存在未发布候选版本，禁止所有写操作")
        except Exception as exc:
            blockers.append(f"项目证据校验失败：{type(exc).__name__}：{exc}")
        return ProjectView(str(self.root), project_id, revision, not blockers,
                           tuple(blockers), state)

    def publish(self, *, project, command_id, fingerprint, batch_id, object_id,
                started_type, terminal_type, build_state, expected_revision, initial=False,
                sample_ids=(), audit_details=None, object_type=None, audit_candidate=None, allow_cbe_blocked=False):
        if allow_cbe_blocked and (started_type,terminal_type)!=("cbe_computation_started","cbe_computation_completed"):
            raise ValidationError("阻断终结仅限正式CBE命令")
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
                                     (intent['terminal_event_id'],),reused=True,outcome="blocked" if self._intent_blocked(intent) else "published")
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
        if allow_cbe_blocked:
            intent["blocked_terminal_type"]="cbe_computation_blocked"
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
            state=invalidate_analysis(state)
            terminal_status="success"
            if allow_cbe_blocked:
                artifact=state["batches"][batch_id]["analysis"]["artifacts"][object_id]
                if artifact["outcome"]=="blocked":
                    terminal_type,terminal_status="cbe_computation_blocked","blocked"
            manifest={**{k:intent[k] for k in ('schema_version','project_id','revision_id',
                'parent_revision_id','command_id','fingerprint','terminal_event_id','batch_id','object_id')},
                'parent_manifest_sha256':parent_hash,'state':state}
            if allow_cbe_blocked:
                manifest["blocked_terminal_type"]=intent["blocked_terminal_type"]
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
            terminal=adapter.record(terminal_type,status=terminal_status,parent_event_id=start.event_id,event_id=terminal_id,
                object_type=kind,object_id=object_id,sample_ids=participants,
                details={**context,'command_id':command_id,'revision_id':revision,'fingerprint':fingerprint,
                         'manifest_sha256':manifest_hash,'required_event_ids':list(required)})
            phase='pointer'
            storage.atomic_json(self.root/'current.json',dict(schema_version=SCHEMA_VERSION,
                revision_id=revision,manifest_sha256=manifest_hash,terminal_event_id=terminal.event_id,
                terminal_event_hash=terminal.event_hash))
            return CommandResult(revision,command_id,object_id,(start.event_id,*required,terminal.event_id),outcome="blocked" if terminal_status=="blocked" else "published")
        except Exception as exc:
            raise self._block(phase,exc,business_error) from exc
