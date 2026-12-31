"""Append-only export namespace layered on the unchanged four-phase publisher."""
import copy
from application import storage
from application.audit_facade import checked_store
from application.errors import ProjectBlockedError
from application.models import ProjectView
from application.preparation_codecs import load_traces,unpack
from repository_quality import QualityRepository
from .export_models import ExportRecord, exact, require, digest, VERSION


class ExportRepository(QualityRepository):
    def _lineage(self,manifest):
        result={manifest['revision_id']:manifest};cursor=manifest
        while cursor['parent_revision_id'] is not None:
            cursor=self._read_manifest(cursor['parent_revision_id'],cursor['parent_manifest_sha256'])
            require(cursor['revision_id'] not in result,'版本父链出现环')
            result[cursor['revision_id']]=cursor
        return result

    @staticmethod
    def preserve(previous,state):
        old=(previous or {}).get('exports')
        if old is None:return
        require('exports' in state,'历史exports命名空间丢失')
        for c in ('objects','commands'):
            for key,value in old[c].items():
                require(key in state['exports'][c] and storage.canonical_bytes(value)==storage.canonical_bytes(state['exports'][c][key]),
                        '已审计导出记录被改写或删除：'+key)

    def validate_namespace(self,state,project_id):
        if 'exports' not in state:return
        ns=state['exports'];exact(ns,('schema','objects','commands'),'exports')
        require(type(ns['schema']) is int and ns['schema']==1,'未知exports schema')
        require(type(ns['objects']) is dict and type(ns['commands']) is dict and len(ns['objects'])==len(ns['commands']),'导出命令/对象基数不符')
        from .verify_bundle import _verify_bundle
        for eid,r in ns['objects'].items():
            ExportRecord.load(r)
            require(eid==r['export_id'] and r['project_id']==project_id,'导出对象项目/ID不符')
            p=r['publication'];command=ns['commands'].get(p['command_id'])
            require(command=={'fingerprint':p['fingerprint'],'export_id':eid,
                'producer_revision_id':p['producer_revision_id'],'terminal_event_id':p['terminal_event_id']},'命令关联不符')
            prefix='revisions/'+p['producer_revision_id']+'/results/'+eid+'/'
            for row in [*r['files'],r['package'],r['manifest']]:
                require(row['path'].startswith(prefix),'导出文件越过生产版本目录')
                f=storage.relative_file(self.root,row['path'])
                require(f.is_file() and f.stat().st_size==row['bytes'] and storage.file_sha256(f)==row['sha256'],'导出文件丢失或SHA不符')
            observed={f.relative_to(self.root).as_posix() for f in (self.root/prefix).rglob('*') if f.is_file()}
            require(observed=={r['package']['path']}|{f['path'] for f in r['files']},'导出目录存在未登记文件')
            # Historical (pre-B1) packages already pinned by this record's
            # hashes are validated for identity/integrity only, so an old
            # over-disclosing package cannot lock the whole project; strict
            # disclosure verification still gates download/external verify.
            legacy=r['identity']['version']!=VERSION
            verified=_verify_bundle(storage.relative_file(self.root,r['package']['path']),expected_package_sha=r['package']['sha256'],
                                   expected_manifest_sha=r['manifest']['sha256'],
                                   disclosure='legacy_record' if legacy else 'strict',
                                   repository_identity=None if legacy else r['identity'])
            manifest=verified['manifest']
            require(manifest['export_id']==eid and manifest['project_id']==project_id and manifest['exported_at']==r['created_at']
                    and manifest['mode']==r['request']['mode'] and manifest['scope']==r['scope']
                    and manifest['source_object_refs']==r['object_refs'] and manifest['audit_anchor']==r['audit_anchor']
                    and manifest['read_revision_id']==r['read_revision_id'] and manifest['batch_id']==r['batch_id']
                    and manifest['reserved_terminal_event_id']==p['terminal_event_id']
                    and manifest['created_by']==r['created_by'] and manifest['producer_version']==r['identity']['version'],'包身份/记录不符')
            expected_files=[{**f,'path':prefix+f['path']}for f in manifest['files']]
            expected_files.append({'path':r['manifest']['path'],'purpose':'export_manifest','format':'json',
                'format_schema':'1.0.0','media_type':'application/json','bytes':r['manifest']['bytes'],'sha256':r['manifest']['sha256']})
            require(sorted(expected_files,key=lambda f:f['path'])==sorted(r['files'],key=lambda f:f['path']),'包与记录文件清单不符')
            pointer=storage.read_json(self.root/'current.json')
            history=self._lineage(self._read_manifest(pointer['revision_id'],pointer['manifest_sha256']))
            events={e.event_id:e for e in checked_store(self.database_path).query_events()}
            for ref in r['object_refs']:
                require(ref['read_revision_id']==r['read_revision_id'],'对象读取截面不符')
                self.validate_ref(ref,history,events,project_id,legacy=legacy)
            # Read only the authority database's identity; never create another store.
            import sqlite3
            connection=sqlite3.connect(self.database_path.as_uri()+'?mode=ro',uri=True)
            try:database_id=connection.execute("SELECT value FROM metadata WHERE key='database_id'").fetchone()[0]
            finally:connection.close()
            require(database_id==r['audit_anchor']['database_id'],'导出锚点数据库身份不符')

    def _validate_state(self,manifest,events,end):
        super()._validate_state(manifest,events,end)
        history=self._lineage(manifest);parent=history.get(manifest['parent_revision_id'])
        self.preserve(parent['state'] if parent else None,manifest['state'])
        self.validate_namespace(manifest['state'],manifest['project_id'])
        for eid,r in manifest['state'].get('exports',{}).get('objects',{}).items():
            p=r['publication']
            require(p['producer_revision_id'] in history and r['read_revision_id'] in history,'导出生产/读取版本不可达')
            producer=history[p['producer_revision_id']]
            require(producer['state']['exports']['objects'][eid]==r and producer['object_id']==eid,'生产记录不符')
            for key in ('command_id','fingerprint','terminal_event_id'):require(producer[key]==p[key],'生产关联不符')
            require(storage.file_sha256(self.root/'revisions'/r['read_revision_id']/'manifest.json')==r['read_manifest_sha256'],'读取截面SHA不符')
            terminal=events[p['terminal_event_id']];start=events[p['start_event_id']]
            require(terminal.event_type==p['terminal_type'] and terminal.status=='success' and terminal.project_id==r['project_id']
                and terminal.object_id==eid and terminal.batch_id==r['batch_id'] and terminal.audit_run_id==p['audit_run_id']
                and terminal.parent_event_id==start.event_id and start.event_type=='report_export_started' and start.status=='started','发布审计不符')
            require(start.details.get('command_id')==p['command_id'],'开始事件命令不符')
            for key,value in {'export_id':eid,'package_sha256':r['package']['sha256'],'export_manifest_sha256':r['manifest']['sha256'],
                'audit_anchor':r['audit_anchor'],'scope_sha256':digest(r['scope'])}.items():
                require(terminal.details.get(key)==value,'终结事件未绑定实际输出：'+key)
            source_events=list(events.values())
            anchor=r['audit_anchor'];prefix=[e for e in source_events if e.sequence<=anchor['sequence']]
            require(prefix and len(prefix)==anchor['event_count'] and prefix[-1].event_hash==anchor['head_hash'],'审计锚点不属于实际链')
            for ref in r['object_refs']:
                self.validate_ref(ref,history,events,r['project_id'],legacy=r['identity']['version']!=VERSION)

    def validate_ref(self,ref,history,events,project_id,legacy=False):
        require(ref['producer_revision_id'] in history,'来源对象生产版本不可达')
        producer=history[ref['producer_revision_id']]
        require(storage.file_sha256(self.root/'revisions'/ref['producer_revision_id']/'manifest.json')==ref['producer_manifest_sha256'],'对象生产摘要不符')
        bid=ref['batch_ids'][0]
        artifact=producer['state']['batches'][bid][ref['namespace']]['artifacts'][ref['object_id']]
        require(artifact['kind']==ref['kind'] and (artifact.get('value') or {}).get('sha256',digest(artifact))==ref['payload_sha256'],'来源载荷不符')
        require(producer['object_id']==ref['object_id'] and producer['batch_id']==bid,'来源生产命令不符')
        require(ref['read_revision_id'] in history and ref['project_id']==project_id,'来源读取版本/项目不符')
        require(ref['context_sha256']==digest(artifact.get('context',artifact.get('source')))
            and ref['dependencies']==artifact.get('dependencies',{}),'来源上下文/依赖不符')
        require(ref['source_refs']==self.source_refs(producer,artifact,ref['namespace'],bid,legacy=legacy),'来源trace不符')
        event=events[ref['terminal_event_id']]
        require(event.object_id==ref['object_id'] and event.project_id==project_id and event.batch_id==bid
                and event.parent_event_id==ref['start_event_id'] and event.audit_run_id==ref['audit_run_id'],'来源审计关联不符')
        require(ref['required_event_ids']==list(event.details.get('required_event_ids',[])),'来源必要事件不符')

    @staticmethod
    def source_refs(manifest,artifact,namespace,batch_id=None,legacy=False):
        # Disclosure-scoped: only the object's own batch traces, plus traces
        # a CBE provenance explicitly cites (a cited peer trace is a true
        # cross-batch dependency handled by export authorization).
        # legacy=True reproduces the pre-B1 all-batch projection solely to
        # validate historical export records already stored in a project.
        sources=[]
        for source_bid,b in manifest['state']['batches'].items():
            traces=b.get('preparation',{}).get('artifacts',{}).get('traces')
            if not traces:continue
            for t in load_traces(traces['value']).records:
                if legacy:
                    used=namespace!='analysis' or artifact['kind']!='cbe' or any(p.get('trace_id')==t.trace_id for p in artifact.get('provenance',[]))
                elif namespace=='analysis' and artifact['kind']=='cbe':
                    used=any(p.get('trace_id')==t.trace_id for p in artifact.get('provenance',[]))
                else:
                    used=source_bid==batch_id
                if used:sources.append({'batch_id':source_bid,'source_sha256':b['source']['sha256'],'sheet':t.sheet,
                    'excel_row':t.excel_row,'excel_column':t.excel_column,'cell':t.cell_address,'trace_id':t.trace_id})
        if namespace=='quality':
            context=unpack(artifact['context'],'qc_input_context')
            for ref in context['references']:
                sources.append({'batch_id':context['batch_id'],'source_sha256':ref['source_sha256'],'sheet':ref['sheet'],
                    'excel_row':ref['physical_row'],'excel_column':ref['column'],'cell':ref['cell'],'reference_id':ref['reference_id']})
        return sources

    def publish(self,**kwargs):
        previous=None if kwargs.get('initial') else self.require_writable().state
        builder=kwargs['build_state'];audit=kwargs.get('audit_candidate')
        def build(state,directory,bid):
            result=builder(state,directory,bid);self.preserve(previous,result)
            self.validate_namespace(result,kwargs['project']['project_id']);return result
        def check(adapter,state,bid):
            self.preserve(previous,state);self.validate_namespace(state,kwargs['project']['project_id'])
            return audit(adapter,state,bid) if audit else ()
        return super().publish(**{**kwargs,'build_state':build,'audit_candidate':check})

    def read_verified_history(self,revision_id,*,expected_revision):
        view=self.require_writable();require(view.revision_id==expected_revision,'项目版本已变化')
        pointer=storage.read_json(self.root/'current.json')
        current=self._read_manifest(pointer['revision_id'],pointer['manifest_sha256'])
        history=self._lineage(current);require(revision_id in history,'请求版本不在可达历史中')
        return copy.deepcopy(history[revision_id])

    def object_ref(self,view,bid,namespace,oid):
        pointer=storage.read_json(self.root/'current.json')
        history=self._lineage(self._read_manifest(pointer['revision_id'],pointer['manifest_sha256']))
        candidates=[m for m in history.values() if m['object_id']==oid and m['batch_id']==bid
                    and oid in m['state']['batches'][bid].get(namespace,{}).get('artifacts',{})]
        require(len(candidates)==1,'对象生产命令缺失或多重匹配')
        m=candidates[0];a=m['state']['batches'][bid][namespace]['artifacts'][oid]
        terminal=checked_store(self.database_path).get_event(m['terminal_event_id'])
        sources=self.source_refs(m,a,namespace,bid)
        return {'project_id':view.project_id,'producer_revision_id':m['revision_id'],
            'producer_manifest_sha256':storage.file_sha256(self.root/'revisions'/m['revision_id']/'manifest.json'),
            'read_revision_id':view.revision_id,'batch_ids':[bid],'namespace':namespace,'kind':a['kind'],'object_id':oid,
            'payload_sha256':(a.get('value') or {}).get('sha256',digest(a)),
            'context_sha256':digest(a.get('context',a.get('source'))),'dependencies':a.get('dependencies',{}),
            'current_status':view.state['batches'][bid][namespace]['artifacts'][oid]['status'],'reasons':a.get('reasons',[]),
            'audit_run_id':terminal.audit_run_id,'start_event_id':terminal.parent_event_id,'terminal_event_id':terminal.event_id,
            'required_event_ids':list(terminal.details.get('required_event_ids',[])),'source_refs':sources}

    def get_publication_receipt(self,export_id,*,expected_revision):
        view=self.require_writable();require(view.revision_id==expected_revision,'读取版本已变化')
        r=view.state['exports']['objects'][export_id];p=r['publication']
        path=self.root/'revisions'/p['producer_revision_id']/'manifest.json'
        producer=storage.read_json(path)
        events=checked_store(self.database_path)
        # Scoped receipt (schema 2): the full producer manifest embeds every
        # batch's state, so it must never travel with a single-batch package.
        # Only identity fields plus this export's own record are projected;
        # producer_manifest_sha256 remains the anchor to the original file.
        projection={k:copy.deepcopy(producer.get(k)) for k in
                    ('revision_id','parent_revision_id','parent_manifest_sha256','project_id',
                     'object_id','batch_id','command_id','terminal_event_id')}
        projection['export_record']=copy.deepcopy(r)
        return {'schema':2,'project_id':view.project_id,'export_id':export_id,'publication_state':'committed',
            'producer_revision_id':p['producer_revision_id'],'producer_manifest_sha256':storage.file_sha256(path),
            'producer_manifest_projection':projection,
            'terminal_event':events.get_event(p['terminal_event_id']).to_dict(),
            'start_event':events.get_event(p['start_event_id']).to_dict(),'package':copy.deepcopy(r['package']),
            'export_manifest':copy.deepcopy(r['manifest']),
            'proof_level':'verified_against_project_database_and_reachable_manifests'}
