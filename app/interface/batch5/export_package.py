"""Build only selected saved results. No scientific computation or confirmation."""
import json
from os import fsync
from pathlib import Path
import zipfile
from application import storage
from application.audit_facade import checked_store
from application.calculation_codecs import load_verified
from .export_models import VERSION, PACKAGE_SCHEMA, NOTICE, digest, require
from .export_codecs import cbe_projection


def file_info(p):return {'bytes':p.stat().st_size,'sha256':storage.file_sha256(p)}


def build_package(repository,directory,eid,created_at,plan,terminal_id):
    target=directory/'results'/eid;target.mkdir(parents=True)
    purposes={};formats={}
    def put(name,value,purpose,fmt='json',schema=1,media='application/json'):
        p=target/name;p.parent.mkdir(parents=True,exist_ok=True)
        if isinstance(value,bytes):
            with p.open('xb') as f:
                f.write(value);f.flush();fsync(f.fileno())
            require(p.read_bytes()==value,'导出字节复读失败')
        else:storage.write_new_json(p,value)
        purposes[name]=purpose;formats[name]=(fmt,schema,media);return p
    request=plan['request'];mode=request['mode']
    store=checked_store(repository.database_path)
    cutoff=target/'cutoff.tmp.jsonl'
    store.export_full_audit(cutoff)
    lines=cutoff.read_text(encoding='utf-8').splitlines();header=json.loads(lines[0])
    anchor={'database_id':header['database_id'],'sequence':header['event_count'],
            'event_count':header['event_count'],'head_hash':header['head_hash']}
    if mode=='audit_full':
        (target/'audit').mkdir();cutoff.rename(target/'audit/full.jsonl')
        purposes['audit/full.jsonl']='audit_full';formats['audit/full.jsonl']=('hydrochem-audit-jsonl-v1',1,'application/x-ndjson')
    elif mode=='audit_excerpt':
        (target/'audit').mkdir();path=target/'audit/excerpt.jsonl'
        # Only actual Stage3C filter arguments reach its API.
        store.export_audit_excerpt(path,filters=request['filters'])
        excerpt=[json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]
        require(excerpt[0]['database_id']==anchor['database_id'] and excerpt[0]['head_hash']==anchor['head_hash'],'导出期间审计截面已变化')
        full={r['event_id']:r for r in map(json.loads,lines[1:])}
        require(all(full.get(e['event_id'])==e for e in excerpt[1:]),'摘录成员不属于同一原链')
        purposes['audit/excerpt.jsonl']='audit_excerpt';formats['audit/excerpt.jsonl']=('hydrochem-audit-jsonl-v1',1,'application/x-ndjson')
        put('audit/excerpt_membership.json',{'schema':1,'partial':True,'filters':request['filters'],'audit_anchor':anchor,
            'members':[{'event_id':e['event_id'],'sequence':e['sequence'],'event_hash':e['event_hash']}for e in excerpt[1:]],
            'independent_membership':'membership_not_independently_verified_without_full_source_chain'},'excerpt_membership')
        cutoff.unlink()
    else:cutoff.unlink()
    put('scope.json',plan['scope'],'scope')
    put('result_index.json',{'schema':1,'project_id':plan['project_id'],'read_revision_id':plan['read_revision_id'],
        'objects':plan['index'],'missing':plan['scope']['missing'],
        'notice':'QC/诊断仅索引，不附全文；不可评估、阻断和历史状态不表示通过。'},'result_index')
    for item in plan['cbes']:
        ref=item['ref'];a=item['artifact'];bid=ref['batch_ids'][0];branch=a['branch']
        frame=load_verified(a['value']).cbe
        csv_path='batches/'+bid+'/cbe/'+branch+'.csv'
        precise_path='batches/'+bid+'/cbe/'+branch+'_precise.json'
        evidence_path='evidence/objects/'+ref['object_id']+'.json'
        evidence=put(evidence_path,{'schema':1,'ref':ref,'artifact':a,'producer_inputs':item['producer_inputs']},'original_object_evidence')
        data,doc=cbe_projection(frame,ref=ref,record_id=eid,branch=branch,source_sha=item['source_sha256'],notice=item['notice'])
        csv_file=put(csv_path,data,'cbe_display','csv','utf8-bom-crlf-g15-v1','text/csv')
        doc['csv_ref']={'path':csv_path,**file_info(csv_file),'csv_profile':'utf8-bom-crlf-g15-v1'}
        doc['source_evidence_refs']=[{'path':evidence_path,**file_info(evidence),'payload_sha256':ref['payload_sha256']}]
        put(precise_path,doc,'precise_values','hydrochem-precise-json','hydrochem-precise-values/1.0.0')
        put('batches/'+bid+'/identity_and_trace.json',{'schema':1,'ref':ref,'source':a['source'],'provenance':a.get('provenance',[]),
            'producer_inputs':item['producer_inputs'],'external_input_notice':item['notice'],
            'csv_is_display_only':True},'identity_trace')
    readme=('HydroChem DataLab 最小导出包\r\npackage_schema: '+PACKAGE_SCHEMA+'\r\n'
        +'mode: '+mode+'\r\n目录：export_manifest.json清单；scope.json范围；result_index.json状态索引；'
        +'batches/为实际CBE与来源；evidence/为原对象；audit/为所选审计模式。未出现的目录表示本模式未生成。\r\n'
        +'CSV仅展示，UTF-8 BOM/CRLF/15位有效数字，不用于正式重算。Excel请按文本导入样品ID及自由文本，避免前导零丢失或公式解释。\r\n'
        +'精确复核用对应precise.json和原对象。无CBE模式不含CBE文件。QC与诊断不附全文。\r\n'
        +'原样审计可能包含操作者、位置、路径及业务信息，未脱敏。分享前检查sensitive_data_manifest.json和来源授权。\r\n'
        +'完整审计只覆盖指定截面，不含本包自己的未来完成事件；发布回执单独提供。此包不是项目恢复备份。\r\n'
        +'文件校验不等于真实用户验收或第三方真实性背书。\r\n').encode('utf-8')
    put('README.txt',readme,'package_readme','plain-text',None,'text/plain')
    names=sorted(purposes)
    categories=[]
    categories_definition=[
        ('original_measurements','原始测量','undetermined','来源原文存在时仍须区分实测与外部处理，不能从采用批准推断独立核实。',('identity_and_trace','evidence','audit/')),
        ('analysis_or_processed_values','分析或处理数值','present' if plan['cbes'] else 'undetermined','数值及清洗记录可能暴露检测与外部处理结果。',('batches/','evidence','audit/')),
        ('sample_identifiers','样品标识','present' if plan['cbes'] else 'undetermined','样品和关联事件可能识别采样对象。',('batches/','evidence','audit/')),
        ('sampling_locations','采样位置','undetermined','来源/历史自由文本可能含地点；未承诺脱敏。',('batches/','evidence','audit/')),
        ('operator_identity','操作者','present','生成者、原确认或审计可识别个人。',('export_manifest.json','audit/','evidence')),
        ('local_paths_environment','本地路径/环境','undetermined','原审计及自由文本可能包含本地环境信息。',('audit/','evidence','batches/')),
        ('audit_business_information','审计业务信息','present','事件或来源引用包含命令、结果和业务过程。',('audit/','evidence','result_index.json')),
        ('external_sources','外部来源','present' if any(i['notice'] for i in plan['cbes']) else 'undetermined','外部采用不等于独立核实，分享前核对授权。',('batches/','evidence','audit/')),
        ('other_identifiers','项目关联标识','present','项目、批次、版本与对象ID可形成关联。',('scope.json','export_manifest.json','result_index.json'))]
    final_names=names+['export_manifest.json','sensitive_data_manifest.json']
    for key,label,presence,risk,patterns in categories_definition:
        matched=[n for n in final_names if any(s in n for s in patterns)]
        if not matched:presence='absent'
        categories.append({'category_id':key,'label':label,'presence':presence,'files':matched,'risk':risk,
            'share_notice':'分享前检查实际文件、来源授权和可识别信息；本包未脱敏。',
            'assessment_basis':'按本次模式及实际序列化文件/字段分类；自由文本不能排除的类别明确undetermined。'})
    put('sensitive_data_manifest.json',{'schema':'1.0.0','assessment_method':'actual_file_field_projection_conservative_free_text',
        'content_scope':plan['scope'],'redaction_performed':False,'categories':categories},'sensitive_categories','json','1.0.0')
    files=[]
    for name in sorted(purposes):
        fmt,schema,media=formats[name]
        files.append({'path':name,'purpose':purposes[name],'format':fmt,'format_schema':schema,'media_type':media,**file_info(target/name)})
    manifest={'package_schema':PACKAGE_SCHEMA,'producer_version':VERSION,'project_id':plan['project_id'],
        'batch_id':request['batch_id'],'batch_ids':plan['scope']['batch_ids'],'scope':plan['scope'],'export_id':eid,'exported_at':created_at,
        'created_by':repository.actor,'mode':mode,'coverage':plan['scope']['coverage'],'read_revision_id':plan['read_revision_id'],
        'source_object_refs':plan['refs'],'audit_anchor':anchor,'reserved_terminal_event_id':terminal_id,
        'format_profiles':{'csv':'utf8-bom-crlf-g15-v1' if plan['cbes'] else {'status':'not_applicable'},
            'precise':'hydrochem-precise-values/1.0.0' if plan['cbes'] else {'status':'not_applicable'},'sensitive_schema':'1.0.0'},
        'files':files,'sensitive_categories':{'path':'sensitive_data_manifest.json','schema':'1.0.0'},
        'required_capabilities':['files_sha256','sensitive_categories','package_readme',mode]}
    storage.write_new_json(target/'export_manifest.json',manifest)
    package=target/'package.zip'
    with zipfile.ZipFile(package,'x',zipfile.ZIP_DEFLATED) as archive:
        for row in files:archive.write(target/row['path'],row['path'])
        archive.write(target/'export_manifest.json','export_manifest.json')
    with package.open('r+b')as f:fsync(f.fileno())
    return target,manifest,anchor
