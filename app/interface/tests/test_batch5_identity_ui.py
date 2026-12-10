"""F01-F09 byte formats, exact values, bundle semantics, identity and UI projection."""
import ast
import copy
import csv
import io
import json
import math
from pathlib import Path
import shutil
import struct
import zipfile
import pytest
from test_batch5_export_contracts import HERE,b5_template,b5_ready,b5_exported_template,b5_exported,saved
from batch5.export_codecs import csv_bytes,typed_numeric,decode_numeric,display_numeric
from batch5.export_models import digest
from batch5.verify_bundle import verify_bundle
from application import storage
from application.errors import ValidationError


def repack(data,change,*,extra=None):
    with zipfile.ZipFile(io.BytesIO(data))as z:parts={n:z.read(n) for n in z.namelist()}
    manifest=json.loads(parts['export_manifest.json']);change(parts,manifest)
    for row in manifest['files']:
        if row['path']in parts:row.update(bytes=len(parts[row['path']]),sha256=storage.digest_bytes(parts[row['path']]))
    parts['export_manifest.json']=storage.canonical_bytes(manifest)
    if extra:parts.update(extra)
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED)as z:
        for n,b in parts.items():z.writestr(n,b)
    return out.getvalue()


def test_F01_csv_bom_crlf_quoting_and_identifiers():
    rows=[{'sample_id':'00012345678901234567890','text':'中文,"引号"\n新行','zero':'0'},
          {'sample_id':'=1+1','text':'','zero':'0'}]
    data=csv_bytes(rows,['sample_id','text','zero'])
    assert data.count(b'\xef\xbb\xbf')==1 and data.endswith(b'\r\n')
    assert b'\n' not in data.replace(b'\r\n',b'')
    recovered=list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'),newline='')))
    assert recovered[0]['sample_id']==rows[0]['sample_id'] and recovered[0]['text']==rows[0]['text'].replace('\n','\r\n')
    assert recovered[1]['sample_id']=='=1+1' and recovered[1]['zero']=='0'


@pytest.mark.parametrize('value',[0.,-0.,1.0000000000000002,math.nextafter(1.,0.),1e-300,1e300,123456789.12345679,9007199254740993])
def test_F02_F03_g15_and_exact_roundtrip(value):
    typed=typed_numeric(value,'meq/L');restored=decode_numeric(typed)
    assert isinstance(typed['decimal'],str)
    if type(value)is float:
        assert struct.pack('>d',restored)==struct.pack('>d',value)
        assert display_numeric(typed)==format(value,'.15g')
    else:assert restored==value and display_numeric(typed)==str(value)


@pytest.mark.parametrize('value,availability',[(None,'null_value'),(None,'missing'),(None,'not_assessable'),(None,'not_generated'),(float('nan'),'invalid_result'),(float('inf'),'invalid_result')])
def test_F03_F04_nonfinite_and_unconfirmed_are_not_zero(value,availability):
    typed=typed_numeric(value,'%',availability=availability,confirmation='provisional')
    assert typed['decimal'] is None and typed['availability_state']==availability and typed['confirmation_state']=='provisional'
    assert display_numeric(typed)=='' and typed_numeric(0.,'%')['decimal']=='0.0'


@pytest.mark.parametrize('fault',['unknown_major','unknown_capability','unregistered_file','missing_readme','readme_format','sensitive_false',
    'missing_category','precise_batch','precise_branch','precise_run','precise_value','precise_status','precise_dictionary','precise_profile','format_metadata','format_schema_type','csv_identity','scope','missing_full','duplicate_json'])
def test_F05_F07_F08_semantic_tampering_rejected_after_rehash(b5_exported,fault):
    svc,_,_,r=b5_exported;data=(svc.repository.root/saved(svc,r)['package']['path']).read_bytes()
    def change(parts,m):
        if fault=='unknown_major':m['package_schema']='2.0.0'
        elif fault=='unknown_capability':m['required_capabilities'].append('magic')
        elif fault=='unregistered_file':parts['temp.txt']=b'undeclared'
        elif fault=='missing_readme':parts.pop('README.txt');m['files']=[x for x in m['files']if x['path']!='README.txt']
        elif fault=='readme_format':next(x for x in m['files']if x['path']=='README.txt')['format_schema']=1
        elif fault=='format_metadata':next(x for x in m['files']if x['purpose']=='cbe_display')['media_type']='application/json'
        elif fault=='format_schema_type':next(x for x in m['files']if x['purpose']=='scope')['format_schema']=True
        elif fault in ('sensitive_false','missing_category'):
            s=json.loads(parts['sensitive_data_manifest.json'])
            if fault=='sensitive_false':s['redaction_performed']=True
            else:s['categories'].pop()
            parts['sensitive_data_manifest.json']=storage.canonical_bytes(s)
        elif fault.startswith('precise_'):
            path=next(x['path']for x in m['files']if x['purpose']=='precise_values');p=json.loads(parts[path])
            key=fault.removeprefix('precise_')
            if key=='value':p['rows'][0]['values']['cbe_pct']['decimal']='123.456'
            elif key=='status':p['rows'][0]['status']='正常'
            elif key=='dictionary':p['fields']['cbe_pct']['unit']='mg/L'
            elif key=='profile':p['numeric_profile']['csv_is_lossless_exchange']=True
            elif key=='run':p['audit_run_id']='00000000-0000-4000-8000-000000000000'
            else:p[key if key!='batch' else 'batch_id']='wrong'
            parts[path]=storage.canonical_bytes(p)
        elif fault=='csv_identity':
            path=next(x['path']for x in m['files']if x['purpose']=='cbe_display')
            parts[path]=parts[path].replace(m['project_id'].encode(),b'wrong_project')
        elif fault=='scope':s=json.loads(parts['scope.json']);s['coverage']='partial';parts['scope.json']=storage.canonical_bytes(s)
        elif fault=='missing_full':m['mode']='audit_full'
        elif fault=='duplicate_json':
            s=parts['scope.json'];parts['scope.json']=b'{"coverage":"complete",'+s[1:]
    damaged=repack(data,change)
    with pytest.raises((ValidationError,ValueError,KeyError,StopIteration)):verify_bundle(damaged)


def test_F06_compatible_optional_extensions_are_disclosed(b5_exported):
    svc,_,_,r=b5_exported;data=(svc.repository.root/saved(svc,r)['package']['path']).read_bytes()
    def change(parts,m):
        m['package_schema']='1.1.0';m['extensions']={'optional_note':'uninterpreted'}
        parts['README.txt']=parts['README.txt'].replace(b'1.0.0',b'1.1.0')
    result=verify_bundle(repack(data,change));assert result['uninterpreted_optional_extensions']


def test_F07_external_anchors_and_duplicate_zip_paths(b5_exported):
    svc,_,_,r=b5_exported;obj=saved(svc,r);data=(svc.repository.root/obj['package']['path']).read_bytes()
    with pytest.raises(ValidationError):verify_bundle(data,expected_package_sha='0'*64)
    with pytest.raises(ValidationError):verify_bundle(data,expected_manifest_sha='0'*64)
    out=io.BytesIO(data)
    with zipfile.ZipFile(out,'a')as z:
        with pytest.warns(UserWarning):z.writestr('README.txt',b'duplicate')
    with pytest.raises(ValidationError):verify_bundle(out.getvalue())


def test_F08_F09_readme_sensitive_members_and_no_qc_full(b5_exported):
    svc,_,_,r=b5_exported;obj=saved(svc,r)
    with zipfile.ZipFile(svc.repository.root/obj['package']['path'])as z:
        m=json.loads(z.read('export_manifest.json'));s=json.loads(z.read('sensitive_data_manifest.json'))
        assert set(z.namelist())=={f['path']for f in m['files']}|{'export_manifest.json'}
        readme=next(f for f in m['files']if f['path']=='README.txt')
        assert (readme['purpose'],readme['format'],readme['media_type'],readme['format_schema'])==('package_readme','plain-text','text/plain',None)
        assert s['redaction_performed']is False
        assert all(set(c['files'])<=set(z.namelist()) for c in s['categories'])
        assert next(c for c in s['categories']if c['category_id']=='external_sources')['presence']=='present'
        assert '未独立核实' in z.read('README.txt').decode('utf-8') or '未脱敏' in z.read('README.txt').decode('utf-8')
        assert not any('quality_report' in n or 'diagnostic_report'in n for n in z.namelist())


def test_P01_identity_tracks_semantic_bytes_only(tmp_path,monkeypatch):
    import batch5.export_dependencies as dep
    root=tmp_path/'release';root.mkdir();reg=storage.read_json(HERE.parent/'BATCH5_EXTENSION_REGISTRY.json')
    for row in reg['files']:
        p=root/row['path'];p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(HERE.parent/row['path'],p)
    storage.write_new_json(root/'BATCH5_EXTENSION_REGISTRY.json',reg);monkeypatch.setattr(dep,'ROOT',root)
    before=dep.semantic_identity();ui=root/'interface/pages/8_审计与最小导出.py';ui.parent.mkdir(exist_ok=True)
    ui.write_text('# display colors only\n',encoding='utf-8');assert dep.semantic_identity()==before
    p=root/'interface/batch5/export_codecs.py';p.write_bytes(p.read_bytes()+b'\n# changed semantic bytes\n')
    with pytest.raises(ValidationError):dep.semantic_identity()
    for row in reg['files']:
        p=root/row['path'];row.update(bytes=p.stat().st_size,sha256=storage.file_sha256(p))
    (root/'BATCH5_EXTENSION_REGISTRY.json').write_bytes(storage.canonical_bytes(reg))
    assert dep.semantic_identity()['extension_identity']!=before['extension_identity']


def test_U01_entry_and_page_use_shared_context_and_replay_contract():
    entry=(HERE/'app_stage4_batch5.py').read_text(encoding='utf-8');page=(HERE/'pages/8_审计与最小导出.py').read_text(encoding='utf-8')
    assert all(x in entry for x in ('pages/7_QC与诊断.py','pages/6_R3_输入准备.py','pages/4_分步输入准备.py','pages/5_配对与CBE_分步衔接.py','pages/8_审计与最小导出.py'))
    ast.parse(entry);ast.parse(page)
    assert "hydro_guided_context"in page and 'replay_message(result)'in page and 'current=service.get_project_view()'in page
    assert 'core.cbe'not in page and 'sqlite3'not in page


def test_U01_streamlit_page_preflight_download_and_advance(b5_exported):
    from streamlit.testing.v1 import AppTest
    svc,bid,_,r=b5_exported;view=svc.get_project_view()
    app=AppTest.from_file(str(HERE/'pages/8_审计与最小导出.py'),default_timeout=60)
    app.session_state['hydro_guided_context']={'project_path':str(svc.repository.root),'project_id':view.project_id,
        'actor':'Batch5独立测试者','batch_id':bid,'last_read_revision':view.revision_id}
    app.run();assert not app.exception
    assert any('当前项目版本' in c.value for c in app.caption)
    next(b for b in app.button if b.label=='预检范围与状态').click().run();assert not app.exception
    assert app.session_state['hydro_guided_context']['b5_plan']['plan']['cbe_count']==1
    assert any(b.label=='生成并登记导出包'and b.disabled for b in app.button)
    assert any('下载已登记ZIP'==b.label for b in app.get('download_button'))
