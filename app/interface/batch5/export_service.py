"""Compose exact old service and separate export repository; no scientific writes."""
import copy
from uuid import uuid4
from application import storage
from application.errors import StaleRevisionError, ValidationError
from application.calculation_workflow import artifact_current as cbe_current
from application.calculation_codecs import load_verified
from application.audit_facade import checked_store
from quality_service import QualityService
from repository_quality import QualityRepository
from quality_dependencies import artifact_current as qc_current
from quality_codecs import load_quality,load_diagnostics
from .export_models import ExportRecord,normalize_request,require,digest,now,NOTICE
from .export_repository import ExportRepository
from .export_dependencies import semantic_identity,content_dependencies,content_status
from .export_package import build_package,file_info


class ExportService:
    def __init__(self,path,*,actor):
        self.quality=QualityService.open_project(path,actor=actor)
        self.repository=ExportRepository(path,actor)

    def get_project_view(self):
        require(type(self.quality.repository) is QualityRepository and type(self.repository) is ExportRepository,'服务必须持有各自精确仓储')
        return self.repository.inspect()

    def _view(self,expected_revision):
        view=self.get_project_view()
        require(view.writes_allowed and view.state is not None,'项目证据不可核验：'+'；'.join(view.blockers))
        if view.revision_id!=expected_revision:raise StaleRevisionError('项目版本已变化，请刷新后操作')
        return view

    def _index(self,view,bids,include_history=True):
        result=[]
        for bid in bids:
            batch=view.state['batches'][bid]
            for ns in ('analysis','quality'):
                section=batch.get(ns,{})
                for oid,a in section.get('artifacts',{}).items():
                    if a['kind'] not in ('cbe','quality','diagnostics'):continue
                    selected=section.get('current',{}).get(a['kind'])==oid
                    valid=a['status']=='completed' and (cbe_current(view.state,a) if ns=='analysis' else qc_current(view.state,bid,a))
                    current=selected and valid
                    if not include_history and not current:continue
                    ref=self.repository.object_ref(view,bid,ns,oid)
                    run=None
                    if ns=='quality':run=(load_quality(a['value']) if a['kind']=='quality' else load_diagnostics(a['value'])).run_id
                    result.append({'batch_id':bid,'object_id':oid,'kind':a['kind'],'stored_status':a['status'],
                        'current_status':'current' if current else 'blocked' if a['status']=='blocked' else 'historical',
                        'operation_state':a.get('outcome','completed'),'reasons':a.get('reasons',[]),
                        'report_run_id':run,'ref':ref})
        return result

    def list_results(self,scope=None,*,expected_revision,include_history=False):
        view=self._view(expected_revision);bid=(scope or {}).get('batch_id')
        require(bid is None or bid in view.state['batches'],'批次不属于项目')
        return self._index(view,[bid] if bid else sorted(view.state['batches']),include_history)

    def get_result_details(self,ref,*,expected_revision):
        view=self._view(expected_revision)
        require(ref['project_id']==view.project_id,'对象跨项目')
        manifest=self.repository.read_verified_history(ref['producer_revision_id'],expected_revision=expected_revision)
        a=manifest['state']['batches'][ref['batch_ids'][0]][ref['namespace']]['artifacts'][ref['object_id']]
        current=self.repository.object_ref(view,ref['batch_ids'][0],ref['namespace'],ref['object_id'])
        require(current['payload_sha256']==ref['payload_sha256'],'对象载荷已不匹配')
        return {'ref':current,'artifact':copy.deepcopy(a),'producer_revision_id':manifest['revision_id']}

    def _plan(self,view,request):
        r=normalize_request(request);bid=r['batch_id'];batches=view.state['batches']
        require(bid is None or bid in batches,'批次不属于当前项目')
        require(r['filters'].get('project_id',view.project_id)==view.project_id,'不得导出其他项目审计')
        if 'batch_id' in r['filters']:require(r['filters']['batch_id'] in batches,'筛选批次不属于项目')
        bids=[bid] if bid else sorted(batches)
        index=self._index(view,bids,True)
        available={row['object_id']:row for row in index if row['kind']=='cbe' and row['current_status']=='current'}
        require(set(r['object_ids'])<=set(available),'所选必选CBE缺失、阻断或已失效')
        chosen=r['object_ids'] or sorted(available)
        missing=[{'batch_id':b,'state':'not_generated_or_not_current','reason':'没有当前有效CBE'}for b in bids
                 if not any(row['batch_id']==b and row['object_id'] in chosen for row in available.values())]
        if r['mode']=='minimal_results':
            require(bool(chosen),'没有可导出的当前CBE；可另选审计模式')
            require(not missing or r['allow_partial'],'项目有未完成批次；须明确选择部分覆盖并保留缺项清单')
        scope={'kind':'batch' if bid else 'project','batch_ids':bids,'coverage':'partial' if missing and r['mode']=='minimal_results' else 'complete',
               'missing':missing}
        refs=[row['ref']for row in index]
        cbes=[]
        if r['mode']=='minimal_results':
            for oid in chosen:
                row=available[oid];ref=row['ref']
                m=self.repository.read_verified_history(ref['producer_revision_id'],expected_revision=view.revision_id)
                b=m['state']['batches'][row['batch_id']];a=b['analysis']['artifacts'][oid]
                load_verified(a['value'])
                inputs={k:{n:copy.deepcopy(v[n])for n in ('source','import_parse','preparation') if n in v}
                        for k,v in m['state']['batches'].items()}
                external=any(e.get('source_locator',{}).get('external_calculation_authorization')
                             for e in b.get('preparation',{}).get('evidence_records',[]))
                cbes.append({'ref':ref,'artifact':copy.deepcopy(a),'producer_inputs':inputs,
                             'source_sha256':b['source']['sha256'],'notice':NOTICE if external else ''})
        pointer=storage.read_json(self.repository.root/'current.json')
        identity=semantic_identity()
        deps=content_dependencies(view.state,bids,r,refs)
        return {'project_id':view.project_id,'request':r,'scope':scope,'index':index,'refs':refs,'cbes':cbes,
            'identity':identity,'dependencies':deps,'read_revision_id':view.revision_id,'read_manifest_sha256':pointer['manifest_sha256']}

    def preflight(self,request,*,expected_revision):
        plan=self._plan(self._view(expected_revision),request)
        return {k:copy.deepcopy(v)for k,v in plan.items()if k!='cbes'}|{'cbe_count':len(plan['cbes']),
            'share_notice':'本包未脱敏，可能包含测量值、样品、操作者、地点、本地路径及完整业务审计；分享前核对敏感清单。'}

    def submit(self,request,*,command_id,expected_revision):
        """reused=True returns ORIGINAL producer revision; never current revision."""
        storage.uuid_text(command_id);r=normalize_request(request)
        with self.repository.lock():
            view=self.repository.require_writable();ns=view.state.get('exports',{})
            old=ns.get('commands',{}).get(command_id)
            project=storage.read_json(self.repository.root/'project.json')
            if old:
                original=ns['objects'][old['export_id']]
                require(original['request']==r and original['created_by']==self.repository.actor,'同一command_id不得用于不同请求或操作者')
                def forbidden(*args):raise ValidationError('幂等命令不得重建历史记录')
                return self.repository.publish(project=project,command_id=command_id,fingerprint=old['fingerprint'],
                    batch_id=original['batch_id'],object_id=original['export_id'],started_type='report_export_started',
                    terminal_type=original['publication']['terminal_type'],build_state=forbidden,expected_revision=expected_revision)
            if view.revision_id!=expected_revision:raise StaleRevisionError('项目版本已变化')
            require(not (self.repository.root/'intents'/(command_id+'.json')).exists(),'该命令ID已用于其他业务，不能登记为导出')
            plan=self._plan(view,r);eid=str(uuid4());created_at=now()
            fp=digest({'request':r,'dependencies':plan['dependencies'],'identity':plan['identity'],'actor':self.repository.actor})
            def build(state,directory,bid):
                intent=storage.read_json(self.repository.root/'intents'/(command_id+'.json'))
                target,manifest,anchor=build_package(self.repository,directory,eid,created_at,plan,intent['terminal_event_id'])
                events=checked_store(self.repository.database_path).query_events()
                starts=[e for e in events if e.event_type=='report_export_started' and e.details.get('command_id')==command_id]
                require(len(starts)==1,'缺少唯一真实开始事件')
                prefix=target.relative_to(self.repository.root).as_posix()+'/'
                rows=[{**f,'path':prefix+f['path']}for f in manifest['files']]
                mi={'path':prefix+'export_manifest.json',**file_info(target/'export_manifest.json')}
                rows.append({**mi,'purpose':'export_manifest','format':'json','format_schema':'1.0.0','media_type':'application/json'})
                record={'schema':1,'export_id':eid,'project_id':view.project_id,'batch_id':r['batch_id'],'batch_ids':plan['scope']['batch_ids'],
                    'created_at':created_at,'created_by':self.repository.actor,'build_status':'built','request':r,'scope':plan['scope'],
                    'object_refs':plan['refs'],'read_revision_id':view.revision_id,'read_manifest_sha256':plan['read_manifest_sha256'],
                    'dependencies':plan['dependencies'],'dependencies_sha256':digest(plan['dependencies']),'audit_anchor':anchor,
                    'identity':plan['identity'],'files':rows,'package':{'path':prefix+'package.zip',**file_info(target/'package.zip')},'manifest':mi,
                    'publication':{'producer_revision_id':directory.name,'command_id':command_id,'fingerprint':fp,'start_event_id':starts[0].event_id,
                        'terminal_event_id':intent['terminal_event_id'],'started_type':'report_export_started',
                        'terminal_type':'report_exported' if r['mode']=='minimal_results' else 'audit_exported','audit_run_id':project['audit_run_id']},
                    'limitations':[NOTICE,'CSV仅展示，不可用于正式重算','QC诊断仅索引，无全文附件','完整审计为指定截面；发布回执在包外']}
                ExportRecord.load(record)
                ns=state.setdefault('exports',{'schema':1,'objects':{},'commands':{}})
                require(eid not in ns['objects'] and command_id not in ns['commands'],'重复登记')
                ns['objects'][eid]=record;ns['commands'][command_id]={'fingerprint':fp,'export_id':eid,
                    'producer_revision_id':directory.name,'terminal_event_id':intent['terminal_event_id']}
                return state
            def audit(adapter,state,bid):
                obj=state['exports']['objects'][eid]
                return {'event_ids':[],'details':{'export_id':eid,'package_sha256':obj['package']['sha256'],
                    'export_manifest_sha256':obj['manifest']['sha256'],'audit_anchor':obj['audit_anchor'],'scope_sha256':digest(obj['scope'])}}
            return self.repository.publish(project=project,command_id=command_id,fingerprint=fp,batch_id=r['batch_id'],object_id=eid,
                started_type='report_export_started',terminal_type='report_exported' if r['mode']=='minimal_results' else 'audit_exported',
                build_state=build,expected_revision=expected_revision,object_type='export_package',audit_candidate=audit,
                audit_details={'scope':'application_export','mode':r['mode']})

    def get_export(self,export_id,*,expected_revision):
        view=self._view(expected_revision);r=copy.deepcopy(view.state.get('exports',{}).get('objects',{}).get(export_id))
        require(r is not None,'导出记录不存在')
        content,reasons=content_status(r,view.state,semantic_identity())
        summary=checked_store(self.repository.database_path).get_audit_summary()
        freshness='matched_cutoff' if summary['database_event_count']==r['audit_anchor']['event_count'] else 'prefix_stale'
        return {'record':r,'publication_status':'committed','content_status':content,'reasons':reasons,'audit_freshness':freshness,
                'current_revision_id':view.revision_id,'producer_revision_id':r['publication']['producer_revision_id']}

    def list_exports(self,*,expected_revision):
        view=self._view(expected_revision)
        return [self.get_export(eid,expected_revision=expected_revision)for eid in view.state.get('exports',{}).get('objects',{})]

    def read_download(self,export_id,*,expected_revision,history=False):
        row=self.get_export(export_id,expected_revision=expected_revision)
        require(history is True or row['content_status']=='current','该包是历史/失效快照；请明确选择历史下载或重新导出')
        obj=row['record'];p=storage.relative_file(self.repository.root,obj['package']['path']);data=p.read_bytes()
        require(storage.digest_bytes(data)==obj['package']['sha256'],'下载前包SHA不符')
        return {'data':data,'filename':export_id+'.zip','sha256':obj['package']['sha256'],'status':row}

    def get_publication_receipt(self,export_id,*,expected_revision):
        self._view(expected_revision)
        return self.repository.get_publication_receipt(export_id,expected_revision=expected_revision)
