"""Offline validation with explicit proof levels; never silently skips errors.

Batch 10 proof scope: conclusions are itemised.  Hash consistency proves
only internal consistency of the supplied copies; it never proves
scientific correctness, external source authenticity, excerpt membership
in the original chain (without the full chain), cutoff completeness of a
partial excerpt, or identity acceptance (without a compatibility-table
entry for the exact combination).  Old packages/receipts keep their
original identity and are reported as historical/unapproved, not bricked
and not silently upgraded to accepted.
"""
import io
import json
import zipfile
from pathlib import Path
import tempfile
from application import storage
from application.calculation_codecs import load_verified
from audit_trail.store import verify_full_export
from audit_trail.model import AuditEvent, canonical as audit_canonical, digest as audit_digest
from .export_models import relative,require,digest,sha_text,PACKAGE_SCHEMA,json_document,timestamp,NOTICE
from .export_codecs import verify_precise
from .export_dependencies import identity_acceptance_for_package

CAPABILITIES={'files_sha256','sensitive_categories','package_readme','disclosure_scope','minimal_results','audit_full','audit_excerpt'}
FILE_PROFILES={
    **{n:('json',1,'application/json')for n in ('scope','result_index','original_object_evidence','excerpt_membership','identity_trace','disclosure_scope')},
    'cbe_display':('csv','utf8-bom-crlf-g15-v1','text/csv'),
    'precise_values':('hydrochem-precise-json','hydrochem-precise-values/1.0.0','application/json'),
    'audit_full':('hydrochem-audit-jsonl-v1',1,'application/x-ndjson'),
    'audit_excerpt':('hydrochem-audit-jsonl-v1',1,'application/x-ndjson'),
    'sensitive_categories':('json','1.0.0','application/json'),
    'package_readme':('plain-text',None,'text/plain')}
MANIFEST_KEYS={'package_schema','producer_version','project_id','batch_id','batch_ids','scope','export_id','exported_at','created_by',
    'mode','coverage','read_revision_id','source_object_refs','audit_anchor','reserved_terminal_event_id','format_profiles','files',
    'sensitive_categories','required_capabilities'}


def serialized_snapshot_sample_ids(entry):
    """Verify each producer independently. A repeated ID never grants more cells."""
    from application.importing import column_letter
    from application.preparation_workflow import mapping_candidate
    mapping = (entry.get('preparation') or {}).get('mapping') or {}
    parsed = entry.get('import_parse') or {}
    snap = parsed.get('snapshot') or {}
    cells = snap.get('cells')
    error = '原表实际行列超出明确授权选区或范围不明，阻断生成和下载'
    require(snap.get('sheet') and snap.get('file_sha256')
            and snap['file_sha256'] == (entry.get('source') or {}).get('sha256')
            and parsed.get('sheet', snap['sheet']) == snap['sheet']
            and isinstance(cells, list) and len(cells) == snap.get('max_row')
            and mapping.get('settings'), error)
    for i, row in enumerate(cells, 1):
        require(isinstance(row, list) and len(row) == snap.get('max_column'), error)
        for j, cell in enumerate(row, 1):
            require(isinstance(cell, dict) and cell.get('address') == column_letter(j) + str(i)
                    and isinstance(cell.get('raw_text'), str), error)
    rebuilt = mapping_candidate(snap, mapping)
    for field in ('included_rows', 'excluded_rows', 'effective_columns',
                  'sample_ids', 'duplicate_sample_ids', 'sample_row_count'):
        require(rebuilt[field] == mapping.get(field), error)
    settings = rebuilt['settings']
    sample = settings['sample_column']
    rows = set(rebuilt['included_rows'])
    require(rows and sample and not rebuilt['blockers'], error)
    metadata = {settings['header_row'], settings.get('unit_row')}
    columns = {sample, *rebuilt['effective_columns'].values()}
    found = set()
    for i, row in enumerate(cells, 1):
        if i in rows:
            found.add(row[sample-1]['raw_text'].strip())
        for j, cell in enumerate(row, 1):
            if (i in rows or i in metadata) and j in columns:
                continue
            require(not cell.get('is_formula') and all(
                cell.get(k) in (None, '') for k in ('value', 'raw_text', 'formula', 'cached_value')
            ), error)
    return found, set(rebuilt['sample_ids'])


# A B1 producer already used batch-scoped source refs. Do not reinterpret
# those refs as pre-B1, or apply B1.1 output rules to local history.
_B1_PRODUCER = '6bcb9d36ae36f7adfbd4e4e291d9ecd355778e2cb15b8e31248898adea7f5894'


def _stored_b1_ids(entry):
    """Recheck the original B1 invariant for a pinned local record only."""
    mapping = entry['preparation']['mapping']
    settings = mapping['settings']
    sample = settings['sample_column']
    require(sample and settings['header_row'], '历史原表缺少样品列或表头')
    found = set()
    for i, row in enumerate(entry['import_parse']['snapshot']['cells'], 1):
        if i == settings['header_row']:
            continue
        cell = row[sample-1]
        sid = str(cell.get('raw_text') or cell.get('value') or '').strip()
        if sid:
            found.add(sid)
    return found, set(mapping['sample_ids'])


def verify_bundle(path,*,expected_package_sha=None,expected_manifest_sha=None,receipt=None,full_audit_path=None,disclosure='strict',require_approved=False):
    proof = _verify_bundle(path, expected_package_sha=expected_package_sha,
                          expected_manifest_sha=expected_manifest_sha, receipt=receipt,
                          full_audit_path=full_audit_path, disclosure=disclosure)
    if require_approved:
        require(proof['identity_acceptance']['status']=='accepted',
                '缺少生产时的正式核准，拒绝将开发或历史包用于正式发布')
    return proof


def _verify_bundle(path,*,expected_package_sha=None,expected_manifest_sha=None,receipt=None,
                   full_audit_path=None,disclosure='strict',repository_identity=None):
    stored_b1 = (repository_identity is not None
                 and repository_identity.get('extension_identity') == _B1_PRODUCER)
    if stored_b1:
        require(isinstance(path, Path) and expected_package_sha and expected_manifest_sha
                and receipt is None and disclosure == 'strict', '历史记录必须绑定本地包与清单摘要')
    require(disclosure in ('strict','legacy_record'),'未知披露校验模式')
    content=path if isinstance(path,bytes) else Path(path).read_bytes()
    package_sha=storage.digest_bytes(content)
    if expected_package_sha is not None:require(package_sha==expected_package_sha,'ZIP外部SHA不符')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names=archive.namelist()
        require(len(names)==len(set(n.casefold() for n in names)),'ZIP存在重复路径或大小写碰撞')
        for n in names:relative(n)
        # R05：目录条目/符号链接条目拒绝（额外文件夹夹带不得通过，
        # 无外部哈希时亦按结构白名单判定，不靠哈希自洽放行）。
        for info in archive.infolist():
            require(not info.is_dir(),'ZIP含目录条目：'+info.filename)
            require(((info.external_attr>>16)&0o170000)!=0o120000,
                    'ZIP含符号链接条目：'+info.filename)
        require(archive.testzip() is None,'ZIP CRC不符')
        raw=archive.read('export_manifest.json');manifest=json_document(raw)
        if expected_manifest_sha is not None:require(storage.digest_bytes(raw)==expected_manifest_sha,'manifest外部SHA不符')
        version=manifest['package_schema']
        import re
        require(isinstance(version,str) and re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)',version) is not None,'非法package_schema')
        require(version.split('.')[0]=='1','不支持的导出包主版本')
        require(MANIFEST_KEYS<=set(manifest) and set(manifest)<=MANIFEST_KEYS|{'extensions'},'manifest字段不符；可选字段只允许extensions')
        require(manifest['mode'] in ('minimal_results','audit_full','audit_excerpt'),'未知导出模式')
        for k in ('project_id','export_id','read_revision_id','reserved_terminal_event_id'):storage.uuid_text(manifest[k])
        timestamp(manifest['exported_at'])
        require(set(manifest['required_capabilities'])<=CAPABILITIES,'不支持的必需能力')
        rows=manifest['files'];paths=[r['path']for r in rows]
        require(len(paths)==len(set(n.casefold()for n in paths)) and 'export_manifest.json' not in paths,'manifest自引用或重复')
        require(set(names)==set(paths)|{'export_manifest.json'},'ZIP成员与manifest不严格一致')
        require({'README.txt','scope.json','result_index.json','sensitive_data_manifest.json'}<=set(names),'缺少公共文件')
        require(('audit/full.jsonl'in names)==(manifest['mode']=='audit_full')
            and ('audit/excerpt.jsonl'in names)==(manifest['mode']=='audit_excerpt'),'审计文件与模式不符')
        # R05 文件白名单：路径与 purpose 必须为规范组合，额外文件夹/
        # 额外文件即使自洽重绑哈希也不得通过；单例 purpose 不得重复。
        import re as _re
        _canonical={'README.txt':'package_readme','scope.json':'scope',
            'result_index.json':'result_index',
            'sensitive_data_manifest.json':'sensitive_categories',
            'disclosure.json':'disclosure_scope',
            'audit/full.jsonl':'audit_full',
            'audit/excerpt.jsonl':'audit_excerpt',
            'audit/excerpt_membership.json':'excerpt_membership'}
        _singletons=set(_canonical.values())
        _seen_singletons=set()
        for row in rows:
            _path=row['path'];_purpose=row.get('purpose')
            _expected=_canonical.get(_path)
            if _expected is None:
                _m=_re.fullmatch(r'batches/([^/]+)/cbe/(raw|corrected)\.csv',_path)
                _m2=_re.fullmatch(r'batches/([^/]+)/cbe/(raw|corrected)_precise\.json',_path)
                _m3=_re.fullmatch(r'batches/([^/]+)/identity_and_trace\.json',_path)
                _m4=_re.fullmatch(r'evidence/objects/([0-9a-fA-F-]{36})\.json',_path)
                if _m:_expected='cbe_display';_bid=_m.group(1)
                elif _m2:_expected='precise_values';_bid=_m2.group(1)
                elif _m3:_expected='identity_trace';_bid=_m3.group(1)
                elif _m4:_expected='original_object_evidence';_bid=None
                else:_expected=None;_bid=None
                require(_expected is not None,
                        '包内额外文件不在白名单：'+str(_path))
                require(_bid is None or _bid in manifest['batch_ids'],
                        '包内批次文件超出清单范围：'+str(_path))
            require(_purpose==_expected,
                    '文件路径与purpose不符白名单：'+str(_path))
            if _purpose in _singletons:
                require(_purpose not in _seen_singletons,
                        '单例文件重复：'+str(_path))
                _seen_singletons.add(_purpose)
        for row in rows:
            relative(row['path']);sha_text(row['sha256'])
            require(set(row)>={'path','purpose','format','format_schema','media_type','bytes','sha256'},'文件条目不完整')
            require(row['purpose']in FILE_PROFILES and tuple(row[k]for k in ('format','format_schema','media_type'))==FILE_PROFILES[row['purpose']],'文件格式声明不符')
            require(type(row['format_schema'])is type(FILE_PROFILES[row['purpose']][1]),'format_schema类型不符')
            data=archive.read(row['path'])
            require(type(row['bytes']) is int and len(data)==row['bytes'] and storage.digest_bytes(data)==row['sha256'],'成员SHA/字节数不符')
        readme=next(r for r in rows if r['path']=='README.txt')
        require(readme['purpose']=='package_readme' and readme['format']=='plain-text' and readme['media_type']=='text/plain'
                and readme['format_schema'] is None,'README归属不符')
        require(manifest['package_schema'] in archive.read('README.txt').decode('utf-8'),'README格式版本不符')
        sensitive=json_document(archive.read(manifest['sensitive_categories']['path']))
        require(sensitive['schema']=='1.0.0' and sensitive['redaction_performed'] is False,'敏感清单版本/脱敏声明不符')
        required_categories={'original_measurements','analysis_or_processed_values','sample_identifiers','sampling_locations','operator_identity',
            'local_paths_environment','audit_business_information','external_sources','other_identifiers'}
        require({c['category_id']for c in sensitive['categories']}==required_categories and len(sensitive['categories'])==len(required_categories),'敏感类别缺失/重复')
        for category in sensitive['categories']:
            require(category['presence'] in ('present','absent','undetermined') and set(category['files'])<=set(names),'敏感清单引用不存在文件')
            require(bool(category['files']) if category['presence']!='absent' else not category['files'],'敏感类别存在性不符')
        cbes=[r for r in rows if r['purpose']=='precise_values']
        index=json_document(archive.read('result_index.json'))
        require(index['project_id']==manifest['project_id'] and index['read_revision_id']==manifest['read_revision_id']
            and [o['ref']for o in index['objects']]==manifest['source_object_refs'],'结果索引关联不符')
        require(json_document(archive.read('scope.json'))==manifest['scope'] and sensitive['content_scope']==manifest['scope'],'范围清单不符')
        require(manifest['mode']=='minimal_results' or not cbes,'审计模式不得造CBE文件')
        evidence_docs=[]
        for row in cbes:
            precise=json_document(archive.read(row['path']))
            require(precise['project_id']==manifest['project_id'] and precise['export_id']==manifest['export_id'],'精确件项目/对象关联不符')
            csv=archive.read(precise['csv_ref']['path'])
            require(storage.digest_bytes(csv)==precise['csv_ref']['sha256'] and len(csv)==precise['csv_ref']['bytes'],'精确件绑定CSV不符')
            evidence_ref=precise['source_evidence_refs'][0]
            evidence_bytes=archive.read(evidence_ref['path'])
            require(len(evidence_bytes)==evidence_ref['bytes'] and storage.digest_bytes(evidence_bytes)==evidence_ref['sha256'],'来源文件绑定不符')
            evidence=json_document(evidence_bytes)
            require(evidence['ref']['object_id']==precise['result_object_id'] and evidence['ref']['payload_sha256']==evidence['artifact']['value']['sha256'],'原对象证据关联不符')
            ref=evidence['ref'];a=evidence['artifact']
            require(ref in manifest['source_object_refs'] and ref['batch_ids']==[precise['batch_id']]
                and ref['producer_revision_id']==precise['producer_revision_id'] and ref['audit_run_id']==precise['audit_run_id']
                and ref['source_refs']==precise['source_refs'] and a['branch']==precise['branch'],'来源对象/运行/分支/trace不符')
            require(precise['report_run_id'] is None and precise['report_run_id_status']=='not_defined_for_cbe','不得伪造CBE report_run_id')
            original=load_verified(evidence['artifact']['value']).cbe
            verify_precise(precise,csv,original)
            evidence_docs.append((precise,evidence))
        csvs=[r for r in rows if r['purpose']=='cbe_display']
        require(len(csvs)==len(cbes) and (bool(cbes) if manifest['mode']=='minimal_results' else not csvs),'CBE展示/精确件数量与模式不符')
        require(len([r for r in rows if r['purpose']=='identity_trace'])==len(cbes)
                and len([r for r in rows if r['purpose']=='original_object_evidence'])==len(cbes),
                '身份追溯/原对象证据数量与CBE不符（额外文件夹带）')
        audit_level='not_included';audit_events=[];excerpt_filters=None
        # Batch 10: membership attribution and cutoff completeness are
        # separate conclusions; neither is upgraded by the other.
        audit_membership='not_included';audit_cutoff='not_included'
        extensions_all=manifest.get('extensions') or {}
        audit_binding=extensions_all.get('audit_binding')
        require(manifest['audit_anchor'].get('sequence')==manifest['audit_anchor'].get('event_count'),
                '审计锚点截面序号与事件数不符')
        if 'audit/full.jsonl' in names:
            with tempfile.TemporaryDirectory(prefix='hydrochem_b5_verify_') as folder:
                temp=Path(folder)/'full.jsonl';temp.write_bytes(archive.read('audit/full.jsonl'))
                verified=verify_full_export(temp)
            header=json.loads(archive.read('audit/full.jsonl').splitlines()[0])
            audit_events=[json.loads(x) for x in archive.read('audit/full.jsonl').splitlines()[1:]]
            require(header.get('format')=='hydrochem-audit-jsonl-v1' and header.get('partial') is False
                and header.get('event_count')==len(audit_events),'完整审计头不符')
            require(header['database_id']==manifest['audit_anchor']['database_id'] and verified.head_hash==manifest['audit_anchor']['head_hash']
                and verified.event_count==manifest['audit_anchor']['event_count'],'完整审计截面不符');audit_level='full_chain_valid_at_cutoff'
            audit_membership='full_chain_events_verified_at_cutoff'
            audit_cutoff='complete_at_declared_cutoff_not_beyond'
            if audit_binding is not None:
                require(audit_binding.get('kind')=='full'
                    and audit_binding.get('event_count')==verified.event_count
                    and audit_binding.get('head_hash')==verified.head_hash
                    and audit_binding.get('database_id')==header['database_id'],
                    'manifest审计绑定与完整审计截面不符（可能被篡改）')
        if 'audit/excerpt.jsonl' in names:
            excerpt=[json.loads(s)for s in archive.read('audit/excerpt.jsonl').splitlines()]
            audit_events=excerpt[1:];excerpt_filters=excerpt[0].get('filters',{})
            membership=json.loads(archive.read('audit/excerpt_membership.json'))
            require(excerpt[0].get('format')=='hydrochem-audit-jsonl-v1'
                and excerpt[0].get('event_count')==len(audit_events),'摘录头事件数不符（可能删减事件）')
            require(excerpt[0]['partial'] is True and membership['partial'] is True,'摘录不得伪装完整链')
            require(membership.get('schema')==1
                and membership.get('independent_membership')
                =='membership_not_independently_verified_without_full_source_chain',
                '摘录成员归属声明被改写')
            require(excerpt[0]['database_id']==manifest['audit_anchor']['database_id'] and excerpt[0]['head_hash']==manifest['audit_anchor']['head_hash']
                and membership['audit_anchor']==manifest['audit_anchor'] and membership['filters']==excerpt[0]['filters'],'摘录截面/筛选不符')
            members=[{'event_id':e['event_id'],'sequence':e['sequence'],'event_hash':e['event_hash']}for e in excerpt[1:]]
            require(membership['members']==members,'摘录成员清单不符')
            # Recompute every excerpt event hash: tampering with event
            # content while keeping id/sequence/hash must be identifiable
            # and located, even without the full chain.
            sequences=[e['sequence'] for e in audit_events]
            require(sequences==sorted(sequences) and len(set(sequences))==len(sequences)
                and len({e['event_id'] for e in audit_events})==len(audit_events),
                '摘录事件序号/标识不单调或重复')
            for e in audit_events:
                data=dict(e);hashed=data.pop('event_hash')
                seq=data.pop('sequence');prev=data.pop('previous_event_hash')
                try:
                    parsed=AuditEvent.from_dict(data)
                except Exception as exc:
                    raise type(exc)('摘录事件结构不符 sequence='+str(seq)+': '+str(exc)) from exc
                require(audit_digest(audit_canonical(
                    {**parsed.to_dict(),'sequence':seq,'previous_event_hash':prev}))==hashed,
                    '摘录事件哈希不符（内容被篡改）sequence='+str(seq)
                    +' event_id='+str(e.get('event_id')))
                for key,value in (excerpt_filters or {}).items():
                    if key=='sample_id':
                        require(value in e.get('sample_ids',[]),
                                '摘录事件不匹配筛选 sample_id sequence='+str(seq))
                    elif key=='start_time':
                        require(str(e.get('timestamp',''))>=value,'摘录事件不匹配筛选 start_time')
                    elif key=='end_time':
                        require(str(e.get('timestamp',''))<=value,'摘录事件不匹配筛选 end_time')
                    elif key in ('project_id','batch_id','event_type','actor','audit_run_id'):
                        require(e.get(key)==value,
                                '摘录事件不匹配筛选 '+key+' sequence='+str(seq))
            if audit_binding is not None:
                require(audit_binding.get('kind')=='excerpt'
                    and audit_binding.get('event_count')==len(members)
                    and audit_binding.get('members_sha256')==digest(members)
                    and audit_binding.get('filters')==excerpt_filters
                    and audit_binding.get('database_id')==excerpt[0]['database_id']
                    and audit_binding.get('head_hash')==excerpt[0]['head_hash'],
                    'manifest审计绑定与摘录成员不符（事件可能被删减/篡改）')
            audit_level='membership_not_independently_verified'
            audit_membership='event_hashes_internally_verified_membership_not_independently_verified'
            audit_cutoff='partial_excerpt_completeness_not_verified'
            if full_audit_path is not None:
                verified=verify_full_export(full_audit_path)
                full=[json.loads(s)for s in Path(full_audit_path).read_text(encoding='utf-8').splitlines()]
                all_events={e['event_id']:e for e in full[1:]}
                require(full[0]['database_id']==manifest['audit_anchor']['database_id']
                    and all(all_events.get(e['event_id'])==e for e in excerpt[1:]),'摘录不属于提供的原链')
                # Completeness against the supplied chain: every event in
                # the full chain matching the filters must be present.
                def _matches(e):
                    for key,value in (excerpt_filters or {}).items():
                        if key=='sample_id':
                            if value not in e.get('sample_ids',[]):return False
                        elif key=='start_time':
                            if str(e.get('timestamp',''))<value:return False
                        elif key=='end_time':
                            if str(e.get('timestamp',''))>value:return False
                        elif e.get(key)!=value:return False
                    return True
                expected={e['event_id'] for e in full[1:] if _matches(e)
                          and e['sequence']<=manifest['audit_anchor']['event_count']}
                require(expected=={e['event_id'] for e in audit_events},
                        '摘录相对所提供原链不完整（少应有事件）')
                audit_level='membership_verified_against_supplied_full_chain'
                audit_membership='membership_verified_against_supplied_full_chain'
                audit_cutoff='excerpt_complete_against_supplied_full_chain_at_cutoff'
        # --- Disclosure scope: necessary evidence <= actual <= authorized ---
        scope=manifest['scope'];scope_ids=list(scope['batch_ids'])
        if stored_b1:
            require(extensions_all.get('identity') == repository_identity,
                    '历史记录与包内生产身份不一致')
        declaration=None;disclosure_level='legacy_record_not_disclosure_verified'
        if disclosure=='strict':
            require(manifest['batch_ids']==scope_ids,'manifest批次与范围不符')
            require(scope['kind'] in ('batch','project'),'范围类型不符')
            if scope['kind']=='batch':
                require(scope_ids==[manifest['batch_id']],'单批范围与batch_id不符')
            else:
                require(manifest['batch_id'] is None,'项目范围不得带单批batch_id')
            require(all(m.get('batch_id') in scope_ids for m in scope.get('missing',[])),'缺项清单超出范围')
            extensions=manifest.get('extensions') or {}
            if 'disclosure.json' in names:
                declaration=json_document(archive.read('disclosure.json'))
                row=next(r for r in rows if r['path']=='disclosure.json')
                require(row['purpose']=='disclosure_scope','披露声明文件归属不符')
                if 'disclosure' in extensions:
                    require(extensions['disclosure']==declaration,'披露声明与manifest扩展不符（可能被篡改）')
            elif 'disclosure' in extensions:
                declaration=extensions['disclosure']
            if 'disclosure_scope' in manifest['required_capabilities']:
                require(declaration is not None and 'disclosure.json' in names,
                        '声明具备disclosure_scope能力但披露声明缺失（必要字段被删减）')
            if declaration is not None:
                require(declaration.get('schema')==1 and declaration.get('mode')==manifest['mode']
                        and declaration.get('scope_kind')==scope['kind']
                        and declaration.get('scope_batch_ids')==scope_ids,'披露声明范围不符')
                require(declaration.get('blocked') is False and not declaration.get('authorization_required'),
                        '未获授权的跨批依赖包不得外发')
                authorizations=declaration.get('authorizations',[])
                require(isinstance(authorizations,list)
                        and all(isinstance(a,dict) for a in authorizations),
                        '跨批披露授权结构不符')
                auth_ids=sorted(a['batch_id'] for a in authorizations)
                require(len(auth_ids)==len(set(auth_ids)),
                        '跨批披露授权条目重复，拒绝')
                for _key in ('authorized_batch_ids','unused_authorized_batch_ids',
                             'necessary_batch_ids','disclosed_batch_ids',
                             'disclosed_files','disclosed_sample_ids'):
                    _vals=declaration.get(_key,[])
                    require(isinstance(_vals,list)
                            and len(_vals)==len(set(_vals)),
                            '披露清单含重复条目：'+_key)
                require(all(a.get('acknowledged') is True and isinstance(a.get('reason'),str)
                            and len(a['reason'].strip())>=5 for a in authorizations),'跨批披露授权不完整')
                require(not set(auth_ids)&set(scope_ids),'授权不得重复范围批次')
                authorized=sorted(set(scope_ids)|set(auth_ids))
                require(declaration.get('authorized_batch_ids')==authorized,'授权清单不准确')
                dependency_ids=sorted(d['batch_id'] for d in declaration.get('dependencies',[]))
                require(len(dependency_ids)==len(set(dependency_ids)),
                        '跨批依赖条目重复，拒绝')
                require(all(d.get('reasons') for d in declaration.get('dependencies',[])),'跨批依赖未列明理由')
                # R05（批准口径）：授权可大于必要披露，依赖须为授权子集；
                # 未使用授权须与声明单列一致（旧包无此字段时按空集，
                # 其授权与依赖本就逐一对应）。实际披露<=授权在下方校验。
                require(set(dependency_ids)<=set(auth_ids),
                        '跨批依赖未获明确授权')
                require(declaration.get('unused_authorized_batch_ids',[])
                        ==sorted(set(auth_ids)-set(dependency_ids)),
                        '未使用授权声明与授权/依赖清单不符')
            else:
                auth_ids=[];authorized=list(scope_ids);dependency_ids=[]
            necessary=set(o['batch_id'] for o in index['objects'])
            if manifest['mode']!='minimal_results':necessary|=set(scope_ids)
            actual=set(scope_ids)|set(dependency_ids)
            samples=set();necessary_evidence=[]
            for obj in index['objects']:
                require(obj['batch_id'] in scope_ids,'结果索引对象超出导出范围')
                require(obj['ref']['batch_ids']==[obj['batch_id']],'结果索引对象批次不符')
                actual.add(obj['batch_id'])
                actual|={s['batch_id'] for s in obj['ref']['source_refs']}
                if isinstance(obj['ref']['dependencies'],dict):actual|=set(obj['ref']['dependencies'])
            for name in names:
                parts=name.split('/')
                if len(parts)>2 and parts[0]=='batches':
                    require(parts[1] in scope_ids,'包内批次目录超出导出范围：'+name)
                    actual.add(parts[1])
            def preparation_fingerprint(entry):
                import copy as _copy
                prep=_copy.deepcopy(entry.get('preparation',{}));prep.pop('commands',None)
                if 'steps' in prep:
                    prep['steps']={k:v for k,v in prep['steps'].items() if k in ('traces','cleaning')}
                return digest({'source':entry.get('source'),'parse':entry.get('import_parse'),'preparation':prep})
            for precise,evidence in evidence_docs:
                ref=evidence['ref'];a=evidence['artifact'];own=precise['batch_id']
                require({'schema','ref','artifact','producer_inputs'}<=set(evidence),'原对象证据必要字段被删减')
                require({'object_id','kind','branch','dependencies','value','provenance','source'}<=set(a),
                        'CBE原对象必要字段被删减')
                require(a['object_id']==precise['result_object_id'] and a['kind']=='cbe','CBE原对象身份不符')
                artifact_deps=a['dependencies']
                require(isinstance(artifact_deps,dict) and own in artifact_deps,'CBE依赖指纹缺失本批')
                trace_path='batches/'+own+'/identity_and_trace.json'
                require(trace_path in names,'身份追溯件缺失（必要证据被删减）')
                trace=json_document(archive.read(trace_path))
                require(trace.get('ref')==ref and trace.get('producer_inputs')==evidence['producer_inputs']
                        and trace.get('dependency_evidence',{})==evidence.get('dependency_evidence',{})
                        and trace.get('source')==a['source'] and trace.get('provenance')==a['provenance'],
                        '身份追溯件与原对象证据不符（可能被篡改）')
                # Batch 10: the two traces (identity_and_trace + precise/CSV)
                # must agree on notice, provenance labels and source summary;
                # changing only one copy is identifiable and located.
                precise_notice={row.get('external_input_notice') for row in precise['rows']}
                require(precise_notice<={trace.get('external_input_notice')},
                        '精确件外部输入告知与身份追溯件不一致')
                if 'source_provenance_labels' in trace:
                    require(trace['source_provenance_labels']=={
                        row['sample_id']:row.get('source_provenance_labels','')
                        for row in precise['rows']},
                        '身份追溯件来源标签与精确件不一致（可能被篡改）')
                if precise.get('source_sha256') is not None:
                    require(precise['source_sha256'] in
                            {s.get('source_sha256') for s in ref['source_refs']},
                            '精确件来源摘要与来源坐标不一致')
                dependency_evidence=evidence.get('dependency_evidence',{})
                require(set(dependency_evidence)<={'pairing','source_confirmation'},'依赖证据含未知类型')
                own_deps=artifact_deps.get(own,{}) if isinstance(artifact_deps.get(own),dict) else {}
                for kind in ('source_confirmation','pairing'):
                    fingerprint=own_deps.get(kind)
                    if fingerprint is None:
                        require(kind not in dependency_evidence,'无指纹绑定的依赖证据不得夹带：'+kind)
                    else:
                        require(kind in dependency_evidence,'必要依赖证据缺失：'+kind)
                        require(dependency_evidence[kind].get('kind')==kind
                                and digest(dependency_evidence[kind])==fingerprint,
                                '依赖证据与CBE指纹不符：'+kind)
                pairing=dependency_evidence.get('pairing')
                pairing_deps=pairing.get('dependencies',{}) if pairing else {}
                evidence_batches={own}|set(artifact_deps)|{s['batch_id'] for s in ref['source_refs']}|set(pairing_deps)
                producer_inputs=evidence['producer_inputs']
                # New packages bind producer inputs exactly to necessary
                # evidence. Legacy packages are judged by the three layers:
                # necessary <= actual <= authorized (a legacy project-scope
                # package may carry all batches in each evidence object).
                require(evidence_batches<=set(producer_inputs)
                        and (declaration is None or set(producer_inputs)==evidence_batches),
                        '生产输入披露与必要证据不符（夹带他批或删减必要批次）')
                for dep_bid,entry in producer_inputs.items():
                    require(set(entry)<={'source','import_parse','preparation'}
                            and 'source' in entry and 'preparation' in entry,
                            '生产输入必要字段被删减：'+dep_bid)
                    expected=[]
                    if isinstance(artifact_deps.get(dep_bid),dict) and artifact_deps[dep_bid].get('preparation'):
                        expected.append(artifact_deps[dep_bid]['preparation'])
                    if isinstance(pairing_deps.get(dep_bid),dict) and pairing_deps[dep_bid].get('preparation'):
                        expected.append(pairing_deps[dep_bid]['preparation'])
                    if expected:
                        require(all(preparation_fingerprint(entry)==x for x in expected),
                                '生产输入与依赖指纹不符（样品/原表可能被夹带或篡改）：'+dep_bid)
                for source_ref in ref['source_refs']:
                    entry=producer_inputs[source_ref['batch_id']]
                    require(entry['source'].get('sha256')==source_ref['source_sha256'],
                            '来源坐标与生产输入原件不符')
                external=any(e.get('source_locator',{}).get('external_calculation_authorization')
                             for entry in producer_inputs.values()
                             for e in entry.get('preparation',{}).get('evidence_records',[]))
                require(trace.get('external_input_notice') in ('',NOTICE),'外部输入治理标签被改写')
                if external:
                    require(trace.get('external_input_notice')==NOTICE,'外部处理治理警告不得删减或弱化')
                precise_samples={row['sample_id'] for row in precise['rows']}
                provenance_samples={p['sample_id'] for p in a['provenance'] if p.get('sample_id')}
                require(provenance_samples==precise_samples,'CBE样品与来源追溯样品不符（可能夹带额外样品）')
                samples|=precise_samples|provenance_samples
                for entry in producer_inputs.values():
                    samples|=set(entry.get('preparation',{}).get('mapping',{}).get('sample_ids',[]))
                    found,included=(_stored_b1_ids(entry) if stored_b1 else serialized_snapshot_sample_ids(entry))
                    require(found<=included,
                            '实际序列化原表样品超出当前纳入选区：'+'、'.join(sorted(found-included)))
                    samples|=found
                necessary|=evidence_batches|set(pairing_deps)
                actual|=evidence_batches|set(artifact_deps)|set(pairing_deps)|set(producer_inputs)
                kinds=['artifact','csv','identity_trace','precise','producer_inputs']
                kinds+=[k for k in ('pairing','source_confirmation') if k in dependency_evidence]
                necessary_evidence.append({'object_id':ref['object_id'],'batch_id':own,
                    'evidence_batch_ids':sorted(evidence_batches),'kinds':sorted(kinds)})
            if manifest['mode']=='audit_excerpt' and scope['kind']=='batch':
                require((excerpt_filters or {}).get('batch_id')==scope_ids[0],'单批审计摘录筛选不符')
            for event in audit_events:
                if event.get('batch_id'):actual.add(event['batch_id'])
                samples|=set(event.get('sample_ids',[]))
            necessary_evidence.sort(key=lambda x:x['object_id'])
            require(necessary<=actual,'必要证据未完整披露')
            require(actual<=set(authorized),
                    '实际披露超出明确授权：'+'、'.join(sorted(actual-set(authorized)))+
                    '。该包不得外发，请按范围重新导出或逐批授权真正依赖。')
            if declaration is not None:
                require(declaration.get('necessary_batch_ids')==sorted(necessary)
                        and declaration.get('disclosed_batch_ids')==sorted(actual)
                        and declaration.get('disclosed_files')==sorted(names)
                        and declaration.get('disclosed_sample_ids')==sorted(samples)
                        and declaration.get('necessary_evidence')==necessary_evidence,
                        '披露清单与实际包内容不符（可能夹带额外样品/文件或删减必要证据）')
                disclosure_level='verified'
            else:
                disclosure_level='legacy_structural_verified'
        if stored_b1:
            disclosure_level='stored_b1_integrity_only_not_disclosure_verified'
        # Batch 10: packaged identity acceptance is judged against the
        # compatibility table, separately from file/hash consistency.
        packaged_identity=extensions_all.get('identity')
        producer_binding=None
        producer_dependencies='legacy_no_binding'
        if packaged_identity is not None:
            require(isinstance(packaged_identity,dict)
                and set(packaged_identity)=={'version','extension_identity',
                                             'backend_identity','qc_extension_identity'},
                '包内身份块字段不符')
            for k in ('extension_identity','backend_identity','qc_extension_identity'):
                sha_text(packaged_identity[k])
            require(packaged_identity['version']==manifest['producer_version'],
                    '包内身份版本与生产版本不符')
            claimed=extensions_all.get('identity_acceptance')
            if claimed is not None:
                require(isinstance(claimed,dict)
                    and claimed.get('identity')==packaged_identity,
                    '包内身份验收声明与身份块不一致')
                if 'producer_dependencies_sha256' in claimed:
                    producer_binding=claimed['producer_dependencies_sha256']
                    sha_text(producer_binding)
                    producer_dependencies='declared_without_receipt'
        identity_acceptance=identity_acceptance_for_package(packaged_identity, extensions_all.get('identity_acceptance'))
        publication='not_supplied'
        if receipt is not None:
            require(type(receipt) is dict and receipt.get('schema') in (1,2),'回执schema不符')
            event=receipt['terminal_event'];start=receipt['start_event']
            require(receipt['project_id']==manifest['project_id'] and receipt['export_id']==manifest['export_id']
                    and event['details']['package_sha256']==package_sha
                    and event['details']['export_manifest_sha256']==storage.digest_bytes(raw)
                    and event['details'].get('scope_sha256')==digest(manifest['scope'])
                    and event['details'].get('export_id')==manifest['export_id']
                    and event['details'].get('audit_anchor')==manifest['audit_anchor'],'回执不匹配（可能被篡改）')
            require(event['project_id']==manifest['project_id'] and event['object_id']==manifest['export_id']
                    and event['status']=='success' and event['event_id']==manifest['reserved_terminal_event_id'],
                    '回执终结事件身份不符')
            require(start['event_id']==event['parent_event_id'] and start['event_type']=='report_export_started'
                    and start['status']=='started' and start['object_id']==manifest['export_id']
                    and start['project_id']==manifest['project_id'],'回执开始事件不符')
            require(receipt['package']['sha256']==package_sha
                    and receipt['export_manifest']['sha256']==storage.digest_bytes(raw),'回执包/清单摘要不符')
            if receipt['schema']==1:
                producer=receipt['producer_manifest']
                require(digest(producer)==receipt['producer_manifest_sha256']
                        and producer['terminal_event_id']==event['event_id']
                        and producer['object_id']==manifest['export_id']
                        and producer['revision_id']==receipt['producer_revision_id'],'回执生产身份不符')
                record=producer.get('state',{}).get('exports',{}).get('objects',{}).get(manifest['export_id'])
                require(record is not None,'回执生产清单缺少该导出记录')
                if disclosure=='strict':
                    disclosed_batches=set(producer.get('state',{}).get('batches',{}))
                    require(disclosed_batches<=set(authorized),
                            '旧式回执含范围外批次完整状态，披露超出授权；请重新签发范围化回执')
            else:
                projection=receipt['producer_manifest_projection']
                require(projection['revision_id']==receipt['producer_revision_id']
                        and projection['terminal_event_id']==event['event_id']
                        and projection['object_id']==manifest['export_id']
                        and projection['project_id']==manifest['project_id'],'回执生产投影身份不符')
                record=projection['export_record']
            require(record['export_id']==manifest['export_id'] and record['project_id']==manifest['project_id']
                    and record['scope']==manifest['scope'] and record['batch_ids']==manifest['batch_ids']
                    and record['batch_id']==manifest['batch_id']
                    and record['request']['mode']==manifest['mode']
                    and record['object_refs']==manifest['source_object_refs']
                    and record['audit_anchor']==manifest['audit_anchor']
                    and record['read_revision_id']==manifest['read_revision_id']
                    and record['identity']['version']==manifest['producer_version']
                    and record['package']['sha256']==package_sha
                    and record['manifest']['sha256']==storage.digest_bytes(raw)
                    and record['publication']['producer_revision_id']==receipt['producer_revision_id']
                    and record['publication']['terminal_event_id']==event['event_id']
                    and record['publication']['start_event_id']==start['event_id']
                    and start['details'].get('command_id')==record['publication']['command_id'],
                    '回执导出记录与包不符（可能被篡改）')
            # Receipt identity semantics: the receipt record is the second
            # copy of the packaged identity; disagreement is tampering.
            # Old packages without an identity block keep the receipt
            # identity as their original (historical) identity.
            if packaged_identity is not None:
                require(record['identity']==packaged_identity,
                        '回执记录身份与包内身份块不一致（可能被篡改）')
            else:
                identity_acceptance=identity_acceptance_for_package(record['identity'])
                if identity_acceptance['status']=='accepted':
                    identity_acceptance={**identity_acceptance,
                        'status':'accepted_via_receipt_identity_only'}
            receipt_dependencies=record.get('dependencies')
            if producer_binding is not None or 'dependencies_sha256' in record or 'dependencies' in record:
                require(isinstance(receipt_dependencies,dict)
                        and record.get('dependencies_sha256')==digest(receipt_dependencies),
                        '回执依赖摘要与实际依赖不一致')
            if producer_binding is not None:
                require(record.get('dependencies_sha256')==producer_binding,
                        '回执依赖与导出包生产时的摘要不一致')
                producer_dependencies='package_receipt_match'
            if producer_binding is not None or 'producer_approval' in (receipt_dependencies or {}):
                claim=extensions_all.get('identity_acceptance')
                require(isinstance(claim,dict) and receipt_dependencies.get('producer_approval')
                        == {k:claim.get(k) for k in ('running_software_identity','status')},
                        '回执与包内生产身份核准依据不一致')
            if disclosure=='strict':
                summary=record.get('dependencies',{}).get('disclosure')
                if declaration is not None:
                    require(summary is not None and summary.get('scope_batch_ids')==scope_ids
                            and summary.get('authorized_batch_ids')==authorized
                            and summary.get('authorizations')==declaration.get('authorizations',[])
                            and summary.get('declaration_sha256')==digest(declaration),
                            '回执披露授权/声明摘要与包不符（可能被篡改）')
                elif summary is not None:
                    require(summary.get('authorized_batch_ids')==authorized
                            and not summary.get('authorizations'),'回执披露授权与旧包范围不符')
            publication='receipt_internally_consistent_chain_not_supplied'
            if full_audit_path is not None:
                verify_full_export(full_audit_path)
                full=[json.loads(s)for s in Path(full_audit_path).read_text(encoding='utf-8').splitlines()]
                require(any(e==event for e in full[1:]) and any(e==start for e in full[1:]),
                        '回执事件不属于所提供原链')
                publication='receipt_verified_against_supplied_full_chain'
    # Itemised proof scope: each conclusion states only what was verified.
    proof_scope={
        'files_and_hashes':'verified_internal_consistency_only',
        'numeric_payloads':'verified_against_packaged_original_object' if cbes else 'not_applicable',
        'scientific_correctness':'not_verified_by_hash_consistency',
        'external_source_authenticity':'not_supplied',
        'identity_acceptance':identity_acceptance['status'],
        'audit_membership':audit_membership,
        'audit_cutoff_completeness':audit_cutoff,
        'publication':publication,
        'disclosure':disclosure_level,
        'verified_scope':['包内文件与清单哈希一致性']
            +(['数值精确件与包内原对象一致'] if cbes else [])
            +(['披露三层范围'] if disclosure_level=='verified' else [])
            +(['摘录事件哈希内部一致'] if audit_membership.startswith('event_hashes') else [])
            +(['摘录成员归属（相对所提供完整原链）']
              if audit_membership=='membership_verified_against_supplied_full_chain' else [])
            +(['完整审计链在声明截面有效']
              if audit_membership=='full_chain_events_verified_at_cutoff' else []),
        'not_verified':['科学正确性','外部来源真实性']
            +([] if identity_acceptance['status'].startswith('accepted')
              else ['身份组合已验收'])
            +(['摘录成员在原链中的归属']
              if audit_membership.startswith('event_hashes') else [])
            +(['摘录截面完整性']
              if audit_cutoff=='partial_excerpt_completeness_not_verified' else [])
            +(['截面之后的新事件']
              if audit_cutoff=='complete_at_declared_cutoff_not_beyond' else [])}
    return {'files':'verified','numeric_payloads':'verified' if cbes else 'not_applicable','audit':audit_level,
            'audit_membership':audit_membership,'audit_cutoff_completeness':audit_cutoff,
            'identity_acceptance':identity_acceptance,'producer_dependencies':producer_dependencies,
            'scientific_correctness':'not_verified_by_hash_consistency',
            'proof_scope':proof_scope,
            'publication':publication,'disclosure':disclosure_level,
            'external_source_authenticity':'not_supplied','package_sha256':package_sha,
            'uninterpreted_optional_extensions':bool(set(manifest.get('extensions') or {})
                -{'disclosure','identity','identity_acceptance','audit_binding'}),
            'manifest_sha256':storage.digest_bytes(raw),'manifest':manifest}


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('package');parser.add_argument('--sha256')
    args=parser.parse_args();result=verify_bundle(args.package,expected_package_sha=args.sha256)
    print(json.dumps({k:v for k,v in result.items()if k!='manifest'},ensure_ascii=False,indent=2))
