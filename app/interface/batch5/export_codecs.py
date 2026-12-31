"""Display CSV and exact binary64 exchange; never a formal calculation input."""
import csv
import io
import math
import re
import struct
import json
from application import storage
from .export_models import require, PRECISE_SCHEMA

NUMERIC={'sum_cation_meq_L':('sum_cation','meq/L'), 'sum_anion_meq_L':('sum_anion','meq/L'),'cbe_pct':('cbe_pct','%')}
BASE_COLUMNS=['project_id','batch_id','sample_id','branch','cbe_object_id','producer_revision_id','source_sha256',
              *NUMERIC,'status','status_detail','missing_ions','missing_type','ions_used','ions_excluded','external_input_notice',
              # 批 06：来源状态标签随 CSV/精确件走，不丢标签。
              'source_provenance_labels']
CSV_COLUMNS=BASE_COLUMNS+[n+'_'+s for n in NUMERIC for s in ('value_kind','availability_state','confirmation_state')]+['operation_state']
DECIMAL=re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z')


def typed_numeric(value, unit, *, confirmation='user_confirmed', availability=None):
    require(type(value) in (float,int,type(None)) and type(value) is not bool,'不支持的精确数值类型')
    kind=('null' if value is None else 'finite' if type(value) is int or math.isfinite(value)
          else 'nan' if math.isnan(value) else 'pos_inf' if value>0 else 'neg_inf')
    av=availability or ('present' if kind=='finite' else 'null_value' if kind=='null' else 'invalid_result')
    require((av=='present')==(kind=='finite'),'可用性与数值矛盾')
    return {'numeric_type':'int64' if type(value) is int else 'float64','value_kind':kind,
            'decimal':(str(value) if type(value) is int else repr(value)) if kind=='finite' else None,
            'availability_state':av,'confirmation_state':confirmation,'unit':unit}


def decode_numeric(t):
    require(set(t)=={'numeric_type','value_kind','decimal','availability_state','confirmation_state','unit'},'精确值字段不符')
    require(t['availability_state'] in ('present','null_value','missing','not_assessable','not_applicable','invalid_result','not_generated','unknown'),'未知可用性状态')
    require(t['confirmation_state'] in ('user_confirmed','unconfirmed','provisional','unknown'),'未知确认状态')
    require((t['availability_state']=='present')==(t['value_kind']=='finite'),'精确值状态矛盾')
    require(t['value_kind'] in ('finite','null','nan','pos_inf','neg_inf'),'未知数值类别')
    if t['value_kind']!='finite':
        require(t['decimal'] is None,'非有限值不得伪造数字');return None
    text=t['decimal']
    require(type(text) is str and DECIMAL.fullmatch(text) is not None,'精确数值必须是十进制字符串')
    require(t['numeric_type'] in ('float64','int64'),'未知数值类型')
    value=int(text) if t['numeric_type']=='int64' else float(text)
    require(type(value) is int or math.isfinite(value),'精确值溢出')
    return value


def display_numeric(t):
    value=decode_numeric(t)
    return '' if value is None else str(value) if type(value) is int else format(value,'.15g')


def csv_bytes(rows, columns=CSV_COLUMNS):
    out=io.StringIO(newline='')
    writer=csv.DictWriter(out,fieldnames=columns,lineterminator='\r\n',extrasaction='raise')
    writer.writeheader()
    for row in rows:
        normalized={k:(v.replace('\r\n','\n').replace('\r','\n').replace('\n','\r\n') if isinstance(v,str) else v)for k,v in row.items()}
        writer.writerow(normalized)
    return out.getvalue().encode('utf-8-sig')


def cbe_projection(frame, *, ref, record_id, branch, source_sha, notice, provenance_labels=None):
    displays=[];precise=[]
    for sample, row in frame.iterrows():
        d={k:'' for k in CSV_COLUMNS}
        _labels=(provenance_labels or {}).get(str(sample),'')
        d.update(project_id=ref['project_id'],batch_id=ref['batch_ids'][0],sample_id=str(sample),branch=branch,
                 cbe_object_id=ref['object_id'],producer_revision_id=ref['producer_revision_id'],source_sha256=source_sha,
                 external_input_notice=notice,source_provenance_labels=_labels,operation_state='completed')
        p={'sample_id':str(sample),'operation_state':'completed','values':{},
           'source_provenance_labels':_labels,'external_input_notice':notice}
        for name,(source,unit) in NUMERIC.items():
            # .item converts numpy scalars without converting textual/Decimal data.
            v=row[source]
            if hasattr(v,'item'):v=v.item()
            t=typed_numeric(v,unit)
            p['values'][name]=t;d[name]=display_numeric(t)
            for state in ('value_kind','availability_state','confirmation_state'):d[name+'_'+state]=t[state]
        for name in ('status','status_detail','missing_ions','missing_type','ions_used','ions_excluded'):
            require(isinstance(row[name],str),'CBE文本状态类型不符');d[name]=row[name];p[name]=row[name]
        displays.append(d);precise.append(p)
    data=csv_bytes(displays)
    fields={name:{'meaning':name,'numeric_type':'float64','unit':unit,'source_path':'verified_cbe.cbe.'+source,
                  'csv_column':name,'state_columns':{s:name+'_'+s for s in ('value_kind','availability_state','confirmation_state')}}
            for name,(source,unit) in NUMERIC.items()}
    for name in BASE_COLUMNS:
        fields.setdefault(name,{'meaning':name,'numeric_type':'text','unit':None,'csv_column':name})
    precise_doc={'precise_schema':PRECISE_SCHEMA,'project_id':ref['project_id'],'batch_id':ref['batch_ids'][0],
        # Batch 10: top-level source summary binds CSV source_sha256 column,
        # precise rows and identity_and_trace source_refs to one another.
        'source_sha256':source_sha,
        'export_id':record_id,'branch':branch,'audit_run_id':ref['audit_run_id'],'result_object_id':ref['object_id'],
        'producer_revision_id':ref['producer_revision_id'],'producer_manifest_sha256':ref['producer_manifest_sha256'],
        'report_run_id':None,'report_run_id_status':'not_defined_for_cbe','source_refs':ref['source_refs'],
        'source_evidence_refs':[], 'numeric_profile':{'finite_float':'repr_binary64_decimal_string',
            'csv':'utf8-bom-crlf-g15-v1','csv_is_lossless_exchange':False,'negative_zero':'preserved',
            'unavailable_states':['null_value','missing','not_assessable','not_applicable','invalid_result','not_generated','unknown']},
        'fields':fields,'rows':precise}
    return data,precise_doc


def verify_precise(doc, csv_content, original_frame=None):
    require(doc['precise_schema']==PRECISE_SCHEMA,'精确件版本不符')
    require(doc['numeric_profile']['finite_float']=='repr_binary64_decimal_string'and doc['numeric_profile']['csv']=='utf8-bom-crlf-g15-v1'
        and doc['numeric_profile']['csv_is_lossless_exchange']is False and doc['numeric_profile']['negative_zero']=='preserved','数值精度约定不符')
    for n,(source,unit)in NUMERIC.items():
        f=doc['fields'][n]
        require(f['unit']==unit and f['numeric_type']=='float64'and f['csv_column']==n
            and f['source_path']=='verified_cbe.cbe.'+source
            and f['state_columns']=={s:n+'_'+s for s in ('value_kind','availability_state','confirmation_state')},'字段字典与真实数值约定不符')
    require(csv_content.startswith(b'\xef\xbb\xbf') and not csv_content[3:].startswith(b'\xef\xbb\xbf')
            and csv_content.endswith(b'\r\n'),'CSV编码/末尾换行不符')
    text=csv_content[3:].decode('utf-8')
    require('\n' not in text.replace('\r\n','') and '\r' not in text.replace('\r\n',''),'CSV必须使用CRLF')
    reader=csv.DictReader(io.StringIO(text,newline=''))
    require(reader.fieldnames==CSV_COLUMNS,'CSV字段不符')
    rows=list(reader);require(len(rows)==len(doc['rows']),'精确件/CSV行数不符')
    require(len({r.get('source_sha256') for r in rows})<=1,'CSV来源摘要逐行不一致')
    if original_frame is not None:
        require([str(x)for x in original_frame.index]==[p['sample_id']for p in doc['rows']],'精确件/原对象样品顺序不符')
    for d,p in zip(rows,doc['rows'],strict=True):
        require(d['sample_id']==p['sample_id'],'样品关联不符')
        for column,key in (('project_id','project_id'),('batch_id','batch_id'),('branch','branch'),('cbe_object_id','result_object_id'),('producer_revision_id','producer_revision_id')):
            require(d[column]==doc[key],'CSV/精确件身份不符：'+column)
        require(d['operation_state']==p['operation_state']=='completed','执行状态不符')
        require(d.get('source_provenance_labels','')==p.get('source_provenance_labels',''),
                'CSV/精确件来源标签不一致')
        # Batch 10: external-input notice and source summary are part of the
        # trace contract in every copy, not display-only decoration.
        require(d.get('external_input_notice','')==p.get('external_input_notice',''),
                'CSV/精确件外部输入告知不一致')
        if doc.get('source_sha256') is not None:
            require(d.get('source_sha256')==doc['source_sha256'],
                    'CSV来源摘要与精确件来源摘要不一致')
        for n,(source,unit) in NUMERIC.items():
            t=p['values'][n];require(t['unit']==unit,'单位不符')
            require(d[n]==display_numeric(t),'g15展示不符')
            for state in ('value_kind','availability_state','confirmation_state'):
                require(d[n+'_'+state]==t[state],'CSV状态不符')
            if original_frame is not None:
                v=original_frame.loc[p['sample_id'],source]
                if hasattr(v,'item'):v=v.item()
                expected=typed_numeric(v,unit)
                require(expected==t,'精确件与原保存对象不符')
                if t['value_kind']=='finite':
                    require(struct.pack('>d',float(decode_numeric(t)))==struct.pack('>d',float(v)),'浮点逐位往返失败')
        for n in ('status','status_detail','missing_ions','missing_type','ions_used','ions_excluded'):
            require(d[n]==p[n].replace('\r\n','\n').replace('\r','\n').replace('\n','\r\n'),'科学状态丢失')
            if original_frame is not None:require(p[n]==original_frame.loc[p['sample_id'],n],'科学状态与原对象不符')
    return True
