"""Compose exact old service and separate export repository; no scientific writes."""
import copy
import os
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
from .export_dependencies import semantic_identity,content_dependencies,content_status,acceptance_status
from .verify_bundle import serialized_snapshot_sample_ids
from .export_package import build_package,file_info


def windows_export_length(root, members):
    """Maximum UTF-16 path length for this plan, before a revision exists."""
    # Both identifiers are generated with str(uuid4()). The ZIP member
    # names are also the paths persisted under the results directory.
    folder = root / 'revisions' / ('0' * 36) / 'results' / ('0' * 36)
    names = set(members) | {'package.zip', 'cutoff.tmp.jsonl', 'export_manifest.json'}
    # AuditStore creates a sibling temporary file before committing JSONL.
    names.add('.cutoff.tmp.jsonl.00000000.tmp')
    if 'audit/excerpt.jsonl' in names:
        names.add('audit/.excerpt.jsonl.00000000.tmp')
    return max(len(str(folder / name).encode('utf-16-le')) // 2 for name in names)


def _require_export_room(root, members):
    if os.name == 'nt':
        longest = windows_export_length(root, members)
        if longest >= 260:
            raise ValidationError(
                f'导出路径过长（{longest} 个 UTF-16 单元，最多 259）。本次未开始发布。'
                f'请关闭项目后，在路径至少缩短 {longest - 259} 个单元的本机目录中'
                '核验完整项目副本，保留原件，不要单独移动证据文件。')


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

    def _plan(self,view,request,for_preflight=False):
        r=normalize_request(request);bid=r['batch_id'];batches=view.state['batches']
        require(bid is None or bid in batches,'批次不属于当前项目')
        require(r['filters'].get('project_id',view.project_id)==view.project_id,'不得导出其他项目审计')
        if 'batch_id' in r['filters']:require(r['filters']['batch_id'] in batches,'筛选批次不属于项目')
        bids=[bid] if bid else sorted(batches)
        authorizations=r.get('disclosure_authorizations',[])
        # R05：重复授权条目拒绝（normalize 已查，此处生产路径再守一道）。
        require(len({a['batch_id'] for a in authorizations})
                ==len(authorizations),'跨批披露授权批次重复')
        for auth in authorizations:
            require(auth['batch_id'] in batches,'跨批披露授权批次不属于当前项目：'+auth['batch_id'])
            require(auth['batch_id'] not in bids,'跨批披露授权不得重复授权导出范围内的批次：'+auth['batch_id'])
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
        # True cross-batch dependencies: evidence this package must disclose
        # beyond the export scope. Anything else from peer batches is excluded.
        dependencies={}
        def note(dep_bid,reason,oid=None):
            if dep_bid in bids:return
            entry=dependencies.setdefault(dep_bid,{'reasons':set(),'object_ids':set()})
            entry['reasons'].add(reason)
            if oid:entry['object_ids'].add(oid)
        for row in index:
            ref=row['ref']
            for source_ref in ref['source_refs']:
                note(source_ref['batch_id'],'结果索引来源坐标引用该批原表单元格（source_refs）',row['object_id'])
            if isinstance(ref['dependencies'],dict):
                for dep_bid in ref['dependencies']:
                    note(dep_bid,'结果依赖指纹包含该批准备状态（dependencies）',row['object_id'])
        cbes=[]
        if r['mode']=='minimal_results':
            for oid in chosen:
                row=available[oid];ref=row['ref'];own=row['batch_id']
                m=self.repository.read_verified_history(ref['producer_revision_id'],expected_revision=view.revision_id)
                b=m['state']['batches'][own];a=b['analysis']['artifacts'][oid]
                load_verified(a['value'])
                artifact_deps=a.get('dependencies',{}) if isinstance(a.get('dependencies'),dict) else {}
                for dep_bid in artifact_deps:
                    note(dep_bid,'CBE依赖指纹包含该批准备状态（dependencies）',oid)
                # Exact gate artifacts bound by the CBE dependency fingerprints:
                # source confirmation always, pairing for the corrected branch.
                dependency_evidence={}
                own_deps=artifact_deps.get(own,{}) if isinstance(artifact_deps.get(own),dict) else {}
                for kind in ('source_confirmation','pairing'):
                    fingerprint=own_deps.get(kind)
                    if fingerprint is None:continue
                    matches=[candidate for candidate in b.get('analysis',{}).get('artifacts',{}).values()
                             if candidate.get('kind')==kind and digest(candidate)==fingerprint]
                    require(len(matches)==1,'CBE依赖证据缺失或不唯一，阻断导出：'+kind)
                    dependency_evidence[kind]=copy.deepcopy(matches[0])
                pairing=dependency_evidence.get('pairing')
                if pairing is not None:
                    for dep_bid in pairing.get('dependencies',{}):
                        note(dep_bid,'修正分支CBE的配对门禁依赖该批工作表证据（pairing）',oid)
                evidence_batches={own}|set(artifact_deps)|{s['batch_id'] for s in ref['source_refs']}
                if pairing is not None:evidence_batches|=set(pairing.get('dependencies',{}))
                inputs={k:{n:copy.deepcopy(v[n])for n in ('source','import_parse','preparation') if n in v}
                        for k,v in m['state']['batches'].items() if k in evidence_batches}
                require(set(inputs)==evidence_batches,'CBE必要生产输入批次缺失，阻断导出')
                external=any(e.get('source_locator',{}).get('external_calculation_authorization')
                             for entry in inputs.values()
                             for e in entry.get('preparation',{}).get('evidence_records',[]))
                for _dep_bid,_entry in inputs.items():
                    _found,_included=serialized_snapshot_sample_ids(_entry)
                    if _found-_included:
                        raise ValidationError(
                            '序列化原表超出当前明确选区/授权，阻断生成和下载：'
                            +'、'.join(sorted(_found-_included))
                            +'。完整原件留在本地；最小包不得默认扩大到排除行或选区外行。')
                    if not _included and _found:
                        raise ValidationError('无法判明序列化范围对应的明确授权，阻断生成')
                cbes.append({'ref':ref,'artifact':copy.deepcopy(a),'producer_inputs':inputs,
                             'dependency_evidence':dependency_evidence,
                             'source_sha256':b['source']['sha256'],'notice':NOTICE if external else ''})
        audit_events=[]
        if r['mode'] in ('audit_full','audit_excerpt'):
            filters={} if r['mode']=='audit_full' else r['filters']
            audit_events=[e.to_dict() for e in checked_store(self.repository.database_path).query_events(**filters)]
            sample_batches={}
            for sample_bid,sample_batch in batches.items():
                for sample_id in sample_batch.get('preparation',{}).get('mapping',{}).get('sample_ids',[]):
                    sample_batches.setdefault(sample_id,set()).add(sample_bid)
            def scan(value):
                if isinstance(value,str):
                    if value in batches:note(value,'审计事件引用该批批次标识')
                    elif value in sample_batches and not sample_batches[value]&set(bids):
                        for dep_bid in sample_batches[value]:
                            note(dep_bid,'审计事件引用该批样品标识')
                elif isinstance(value,dict):
                    for item in value.values():scan(item)
                elif isinstance(value,list):
                    for item in value:scan(item)
            for event in audit_events:
                if event.get('batch_id'):note(event['batch_id'],'审计事件属于该批')
                scan(event.get('sample_ids',[]));scan(event.get('details',{}))
        dependency_ids=sorted(dependencies)
        authorized_ids=sorted(a['batch_id'] for a in authorizations)
        # R05（批准口径）：授权可大于必要披露。未被真正依赖用到的授权
        # 单列声明（unused），默认仍只披露必要批次；真正依赖未授权
        # 仍在下方阻断，实际披露不得超出授权（声明内校验+包校验）。
        extra=[x for x in authorized_ids if x not in dependency_ids]
        authorization_required=[x for x in dependency_ids if x not in authorized_ids]
        if authorization_required and not for_preflight:
            detail='；'.join(x+'（'+'；'.join(sorted(dependencies[x]['reasons']))+'）'
                              for x in authorization_required)
            raise ValidationError('导出真正依赖范围外批次证据，未获授权阻断外发：'+detail+
                '。可修复办法：在请求中为上述批次逐一添加 disclosure_authorizations'
                '（batch_id、至少5字reason、acknowledged=true），或改选整个项目导出。')
        authorized=sorted(set(bids)|set(authorized_ids))
        necessary=set(row['batch_id'] for row in index)
        if r['mode']!='minimal_results':necessary|=set(bids)
        disclosed=set(bids)|set(dependency_ids)
        disclosed|={row['batch_id'] for row in index}
        for ref in refs:
            disclosed|={s['batch_id'] for s in ref['source_refs']}
            if isinstance(ref['dependencies'],dict):disclosed|=set(ref['dependencies'])
        necessary_evidence=[];samples=set()
        for item in cbes:
            ref=item['ref'];own=ref['batch_ids'][0]
            evidence_batches=set(item['producer_inputs'])
            necessary|=evidence_batches;disclosed|=evidence_batches
            kinds=['artifact','csv','identity_trace','precise','producer_inputs']
            for kind in ('pairing','source_confirmation'):
                if kind in item['dependency_evidence']:kinds.append(kind)
            pairing=item['dependency_evidence'].get('pairing')
            if pairing is not None:
                necessary|=set(pairing.get('dependencies',{}));disclosed|=set(pairing.get('dependencies',{}))
            necessary_evidence.append({'object_id':ref['object_id'],'batch_id':own,
                'evidence_batch_ids':sorted(evidence_batches),'kinds':sorted(kinds)})
            for entry in item['producer_inputs'].values():
                samples|=set(entry.get('preparation',{}).get('mapping',{}).get('sample_ids',[]))
            samples|={p['sample_id'] for p in item['artifact'].get('provenance',[]) if p.get('sample_id')}
        for event in audit_events:
            if event.get('batch_id'):disclosed.add(event['batch_id'])
            samples|=set(event.get('sample_ids',[]))
        files={'scope.json','result_index.json','README.txt','sensitive_data_manifest.json',
               'disclosure.json','export_manifest.json'}
        if r['mode']=='audit_full':files.add('audit/full.jsonl')
        elif r['mode']=='audit_excerpt':files|={'audit/excerpt.jsonl','audit/excerpt_membership.json'}
        for item in cbes:
            ref=item['ref'];own=ref['batch_ids'][0];branch=item['artifact']['branch']
            files|={'batches/'+own+'/cbe/'+branch+'.csv','batches/'+own+'/cbe/'+branch+'_precise.json',
                    'batches/'+own+'/identity_and_trace.json','evidence/objects/'+ref['object_id']+'.json'}
        disclosure={'schema':1,'mode':r['mode'],'scope_kind':scope['kind'],'scope_batch_ids':list(bids),
            'authorized_batch_ids':authorized,'authorizations':copy.deepcopy(authorizations),
            'authorization_basis':('explicit_disclosure_authorizations' if authorizations else
                'project_scope_explicit' if scope['kind']=='project' else 'batch_scope_no_cross_batch_dependency'),
            'dependencies':[{'batch_id':x,'reasons':sorted(dependencies[x]['reasons']),
                             'object_ids':sorted(dependencies[x]['object_ids'])} for x in dependency_ids],
            'authorization_required':authorization_required,'blocked':bool(authorization_required),
            'unused_authorized_batch_ids':extra,
            'necessary_batch_ids':sorted(necessary),'disclosed_batch_ids':sorted(disclosed),
            'disclosed_files':sorted(files),'disclosed_sample_ids':sorted(samples),
            'necessary_evidence':sorted(necessary_evidence,key=lambda x:x['object_id'])}
        require(set(disclosure['necessary_batch_ids'])<=set(disclosure['disclosed_batch_ids'])
                <=set(authorized)|set(authorization_required),'披露范围内部不一致，阻断导出')
        _require_export_room(self.repository.root, disclosure['disclosed_files'])
        pointer=storage.read_json(self.repository.root/'current.json')
        identity=semantic_identity()
        approval=acceptance_status(identity)
        if approval['status'] != 'accepted':
            approval['non_release_dev'] = True
        deps=content_dependencies(view.state,bids,r,refs)
        deps['producer_approval']={k:approval[k] for k in ('running_software_identity','status')}
        deps['disclosure']['declaration_sha256']=digest(disclosure)
        # Bind the receipt's whole dependency record to the package. It cannot
        # be replaced or stripped by editing the receipt and its own digest.
        approval['producer_dependencies_sha256']=digest(deps)
        return {'project_id':view.project_id,'request':r,'scope':scope,'index':index,'refs':refs,'cbes':cbes,
            'disclosure':disclosure,'identity':identity,
            'identity_acceptance':approval,'dependencies':deps,
            'read_revision_id':view.revision_id,'read_manifest_sha256':pointer['manifest_sha256']}

    def preflight(self,request,*,expected_revision):
        plan=self._plan(self._view(expected_revision),request,for_preflight=True)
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
        identity=semantic_identity()
        content,reasons=content_status(r,view.state,identity)
        summary=checked_store(self.repository.database_path).get_audit_summary()
        freshness='matched_cutoff' if summary['database_event_count']==r['audit_anchor']['event_count'] else 'prefix_stale'
        return {'record':r,'publication_status':'committed','content_status':content,'reasons':reasons,'audit_freshness':freshness,
                'runtime_acceptance':acceptance_status(identity),
                'current_revision_id':view.revision_id,'producer_revision_id':r['publication']['producer_revision_id']}

    def list_exports(self,*,expected_revision):
        view=self._view(expected_revision)
        return [self.get_export(eid,expected_revision=expected_revision)for eid in view.state.get('exports',{}).get('objects',{})]

    def read_download(self,export_id,*,expected_revision,history=False):
        row=self.get_export(export_id,expected_revision=expected_revision)
        require(history is True or row['content_status']=='current',
                '该包未通过当前下载条件：'+'；'.join(row['reasons'])+
                '。如需查阅旧包，请明确选择历史下载并核验披露范围。')
        obj=row['record'];p=storage.relative_file(self.repository.root,obj['package']['path']);data=p.read_bytes()
        require(storage.digest_bytes(data)==obj['package']['sha256'],'下载前包SHA不符')
        # External release gate: a historical package that over-discloses
        # beyond its scope/authorization must not leave again; re-export.
        from .verify_bundle import verify_bundle
        try:
            proof=verify_bundle(data,expected_package_sha=obj['package']['sha256'],
                          expected_manifest_sha=obj['manifest']['sha256'])
        except ValidationError as exc:
            raise ValidationError('该导出包未通过披露范围校验，阻断下载外发：'+str(exc)+
                                  '。可修复办法：按当前范围重新导出（跨批依赖须逐批授权）。') from exc
        require(history is True or proof['identity_acceptance']['status']=='accepted',
                '包内生产身份未获核准，仅可按历史查看')
        return {'data':data,'filename':export_id+'.zip','sha256':obj['package']['sha256'],'status':row}

    def get_publication_receipt(self,export_id,*,expected_revision):
        self._view(expected_revision)
        return self.repository.get_publication_receipt(export_id,expected_revision=expected_revision)
