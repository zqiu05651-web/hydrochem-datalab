"""Offline validation with explicit proof levels; never silently skips errors."""
import io
import json
import zipfile
from pathlib import Path
import tempfile
from application import storage
from application.calculation_codecs import load_verified
from audit_trail.store import verify_full_export
from .export_models import relative,require,digest,sha_text,PACKAGE_SCHEMA,json_document,timestamp
from .export_codecs import verify_precise

CAPABILITIES={'files_sha256','sensitive_categories','package_readme','minimal_results','audit_full','audit_excerpt'}
FILE_PROFILES={
    **{n:('json',1,'application/json')for n in ('scope','result_index','original_object_evidence','excerpt_membership','identity_trace')},
    'cbe_display':('csv','utf8-bom-crlf-g15-v1','text/csv'),
    'precise_values':('hydrochem-precise-json','hydrochem-precise-values/1.0.0','application/json'),
    'audit_full':('hydrochem-audit-jsonl-v1',1,'application/x-ndjson'),
    'audit_excerpt':('hydrochem-audit-jsonl-v1',1,'application/x-ndjson'),
    'sensitive_categories':('json','1.0.0','application/json'),
    'package_readme':('plain-text',None,'text/plain')}
MANIFEST_KEYS={'package_schema','producer_version','project_id','batch_id','batch_ids','scope','export_id','exported_at','created_by',
    'mode','coverage','read_revision_id','source_object_refs','audit_anchor','reserved_terminal_event_id','format_profiles','files',
    'sensitive_categories','required_capabilities'}


def verify_bundle(path,*,expected_package_sha=None,expected_manifest_sha=None,receipt=None,full_audit_path=None):
    content=path if isinstance(path,bytes) else Path(path).read_bytes()
    package_sha=storage.digest_bytes(content)
    if expected_package_sha is not None:require(package_sha==expected_package_sha,'ZIP外部SHA不符')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names=archive.namelist()
        require(len(names)==len(set(n.casefold() for n in names)),'ZIP存在重复路径或大小写碰撞')
        for n in names:relative(n)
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
        csvs=[r for r in rows if r['purpose']=='cbe_display']
        require(len(csvs)==len(cbes) and (bool(cbes) if manifest['mode']=='minimal_results' else not csvs),'CBE展示/精确件数量与模式不符')
        audit_level='not_included'
        if 'audit/full.jsonl' in names:
            with tempfile.TemporaryDirectory(prefix='hydrochem_b5_verify_') as folder:
                temp=Path(folder)/'full.jsonl';temp.write_bytes(archive.read('audit/full.jsonl'))
                verified=verify_full_export(temp)
            header=json.loads(archive.read('audit/full.jsonl').splitlines()[0])
            require(header['database_id']==manifest['audit_anchor']['database_id'] and verified.head_hash==manifest['audit_anchor']['head_hash']
                and verified.event_count==manifest['audit_anchor']['event_count'],'完整审计截面不符');audit_level='full_chain_valid_at_cutoff'
        if 'audit/excerpt.jsonl' in names:
            excerpt=[json.loads(s)for s in archive.read('audit/excerpt.jsonl').splitlines()]
            membership=json.loads(archive.read('audit/excerpt_membership.json'))
            require(excerpt[0]['partial'] is True and membership['partial'] is True,'摘录不得伪装完整链')
            require(excerpt[0]['database_id']==manifest['audit_anchor']['database_id'] and excerpt[0]['head_hash']==manifest['audit_anchor']['head_hash']
                and membership['audit_anchor']==manifest['audit_anchor'] and membership['filters']==excerpt[0]['filters'],'摘录截面/筛选不符')
            require(membership['members']==[{'event_id':e['event_id'],'sequence':e['sequence'],'event_hash':e['event_hash']}for e in excerpt[1:]],'摘录成员清单不符')
            audit_level='membership_not_independently_verified'
            if full_audit_path is not None:
                verified=verify_full_export(full_audit_path)
                full=[json.loads(s)for s in Path(full_audit_path).read_text(encoding='utf-8').splitlines()]
                all_events={e['event_id']:e for e in full[1:]}
                require(full[0]['database_id']==manifest['audit_anchor']['database_id']
                    and all(all_events.get(e['event_id'])==e for e in excerpt[1:]),'摘录不属于提供的原链')
                audit_level='membership_verified_against_supplied_full_chain'
        publication='not_supplied'
        if receipt is not None:
            event=receipt['terminal_event'];producer=receipt['producer_manifest']
            require(receipt['project_id']==manifest['project_id'] and receipt['export_id']==manifest['export_id']
                and event['details']['package_sha256']==package_sha and event['details']['export_manifest_sha256']==storage.digest_bytes(raw)
                and digest(producer)==receipt['producer_manifest_sha256'] and producer['terminal_event_id']==event['event_id'],'回执不匹配')
            require(event['project_id']==manifest['project_id'] and event['object_id']==manifest['export_id'] and event['status']=='success'
                and event['event_id']==manifest['reserved_terminal_event_id'] and event['details']['audit_anchor']==manifest['audit_anchor']
                and producer['object_id']==manifest['export_id'] and producer['revision_id']==receipt['producer_revision_id'],'回执生产身份不符')
            publication='receipt_internally_consistent_chain_not_supplied'
            if full_audit_path is not None:
                verify_full_export(full_audit_path)
                full=[json.loads(s)for s in Path(full_audit_path).read_text(encoding='utf-8').splitlines()]
                require(any(e==event for e in full[1:]),'回执终结事件不属于所提供原链')
                publication='receipt_verified_against_supplied_full_chain'
    return {'files':'verified','numeric_payloads':'verified' if cbes else 'not_applicable','audit':audit_level,
            'publication':publication,'external_source_authenticity':'not_supplied','package_sha256':package_sha,
            'uninterpreted_optional_extensions':bool(manifest.get('extensions')),
            'manifest_sha256':storage.digest_bytes(raw),'manifest':manifest}


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('package');parser.add_argument('--sha256')
    args=parser.parse_args();result=verify_bundle(args.package,expected_package_sha=args.sha256)
    print(json.dumps({k:v for k,v in result.items()if k!='manifest'},ensure_ascii=False,indent=2))
