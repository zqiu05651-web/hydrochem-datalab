"""Independent Batch4 projects and real publisher/audit integration guards."""
import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4
import pytest
from openpyxl import Workbook

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent/'hydrochem_datalab'))
sys.path.insert(0, str(HERE))
from quality_service import QualityService, evaluate_evidence_eligibility
from repository_quality import QualityRepository
from quality_dependencies import semantic_identity
from quality_codecs import load_quality
from application.bulk_preparation import structure_review
from application.errors import ValidationError
from application.storage import file_sha256

IONS = ['Na','K','Ca','Mg','HCO3','Cl','SO4','NO3','F']
GOLD = [100.,5.,60.,20.,300.,90.,80.,10.,1.]


def _isolated_test_root():
    configured = os.environ.get('HYDROCHEM_BATCH4_TEST_ROOT')
    if configured:
        root = Path(configured).expanduser().resolve()
    else:
        root = (Path(tempfile.gettempdir()) / 'hydrochem_datalab_batch4_tests').resolve()

    # User projects and independent reviewer projects are kept under Documents;
    # Desktop is also rejected to prevent accidental use of source workbooks.
    protected = [Path.home() / 'Documents', Path.home() / 'Desktop']
    for protected_root in protected:
        protected_root = protected_root.resolve()
        if root == protected_root or protected_root in root.parents:
            raise RuntimeError(
                'HYDROCHEM_BATCH4_TEST_ROOT must point to an isolated test folder '
                'outside Documents and Desktop.'
            )

    root.mkdir(parents=True, exist_ok=True)
    return root


TEST_ROOT = _isolated_test_root()


def command():
    return str(uuid4())


@pytest.fixture
def runtime():
    path = TEST_ROOT/str(uuid4())[:8]
    path.mkdir(parents=True)
    return path


def prepared(path, *, token=None, cbe=False, approved=True, source_file=None):
    raw = path/'source.xlsx'
    if source_file is not None:
        shutil.copy2(source_file, raw)
    else:
        book=Workbook(); sheet=book.active; sheet.title='water'
        sheet.append(['样品编号',*IONS,'TDS','pH','EC','TEMP'])
        sheet.append(['A',*GOLD,700,7.2,1100,19])
        sheet.append(['B',*GOLD,710,7.3,1120,20])
        if token is not None:
            sheet.cell(3, 2, token)
        book.save(raw)
    svc=QualityService.create_project(path/'p',actor='Batch4独立测试者',command_id=command())
    svc.register_source(raw,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    bid=next(iter(svc.get_project_view().state['batches']))
    svc.parse_source(bid,'water',command_id=command(),expected_revision=svc.get_project_view().revision_id)
    body={'settings':{'header_row':1,'data_start_row':2,'data_end_row':3,'sample_column':1,'unit_row':None},
          'column_fields':{'1':None,**{str(c):m for c,m in enumerate([*IONS,'TDS','pH','EC','TEMP'],2)}},
          'conflict_selections':{},'extra_excluded_rows':[],'exclusions_acknowledged':True}
    preview=svc.preview_preparation(bid,body)
    body=structure_review(preview)
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=svc.get_project_view().revision_id)
    if not approved:
        return svc,bid,raw
    svc.approve_external_inputs(bid,columns=list(range(2,15)),
        units={c: ('无量纲' if c==12 else 'µS/cm' if c==13 else '°C' if c==14 else 'mg/L') for c in range(2,15)},
        provider='独立测试提供者',note='仅用于本轮独立测试；修正依据未独立核实。',acknowledged=True,
        command_id=command(),expected_revision=svc.get_project_view().revision_id)
    revision,_=svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    if cbe:
        svc.run_cbe_verified(bid,{'branch':'raw'},command_id=command(),expected_revision=revision)
    return svc,bid,raw


def qc(svc,bid,**request):
    return svc.run_quality_checks(bid,{'branch':'raw',**request},command_id=command(),expected_revision=svc.get_project_view().revision_id)


def artifact(svc,bid,oid):
    return svc.get_project_view().state['batches'][bid]['quality']['artifacts'][oid]


@pytest.fixture(scope='session')
def template():
    path = TEST_ROOT/('tpl_'+str(uuid4())[:8]); path.mkdir(parents=True)
    return prepared(path)


@pytest.fixture
def ready(runtime, template):
    original, bid, raw = template
    shutil.copytree(original.repository.root, runtime/'p')
    shutil.copy2(raw, runtime/'source.xlsx')
    return QualityService.open_project(runtime/'p', actor='Batch4独立测试者'), bid, runtime/'source.xlsx'


def add_evidence(svc, bid):
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation']
    view=svc.get_project_view(); batch=view.state['batches'][bid]
    body=mapping_body(prep['mapping'])
    body['reviews']=[{'target':{'axis':'structure'},'review_state':'user_confirmed','basis_type':'user_formal_review',
                      'reason':'本轮独立核对结构与依据登记，不确认修正科学性','evidence_refs':[]}]
    evidence={'evidence_id':command(),'evidence_kind':'laboratory_statement','source_file':'batch_source',
        'source_sha256':batch['source']['sha256'],
        'applies_to':{'source_sha256':batch['source']['sha256'],'sheet':'water','columns':list(range(2,15)),'rows':[2,3]},
        'original_excerpt':'独立测试依据：此表已处理浓度供测试，需明确核实后才能作目标证明。',
        'source_locator':{'description':'独立测试表格对应列及行'}}
    body['evidence_records']=[evidence]
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=view.revision_id)
    return evidence


def verify(svc,bid,evidence,*,purpose='source_nature_proof',target=None,cmd=None):
    target=target or {'kind':'source_nature','column':2,'decision':'formula_derived'}
    request={'purpose':purpose,'target':target,'evidence_refs':[{'owner_batch_id':bid,'evidence_id':evidence['evidence_id']}],
        'verification_decision':'verified_for_target','review':{'review_state':'user_confirmed','basis_type':'user_formal_review','reason':'独立测试者已核对原件、说明及精确目标关系'},'acknowledged':True}
    return svc.verify_evidence_for_target(bid,request,command_id=cmd or command(),expected_revision=svc.get_project_view().revision_id)


def test_E01_formal_target_verification_and_confirmation(ready):
    svc,bid,_=ready;evidence=add_evidence(svc,bid)
    target={'kind':'source_nature','column':2,'decision':'formula_derived'}
    before=svc.get_evidence_reference_view(bid,purpose='source_nature_proof',target=target,expected_revision=svc.get_project_view().revision_id)
    assert any(r['evidence_id']==evidence['evidence_id'] for r in before['pending_candidates'])
    verify(svc,bid,evidence)
    result=svc.get_evidence_reference_view(bid,purpose='source_nature_proof',target=target,expected_revision=svc.get_project_view().revision_id)
    eligible=result['eligible_refs'];assert len(eligible)==1
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation'];body=mapping_body(prep['mapping'])
    body['reviews']=[{'target':{'axis':'source_nature','column':2},'review_state':'user_confirmed','basis_type':'user_formal_review',
        'reason':'依据已针对本目标正式核实后确认来源性质','evidence_refs':[eligible[0]['canonical_ref']]}]
    svc.save_mapping_review(bid,body,command_id=command(),expected_revision=result['revision_id'])
    svc.prepare_approved_inputs(bid,expected_revision=svc.get_project_view().revision_id)
    r=qc(svc,bid)
    assert svc.get_project_view().writes_allowed
    assert QualityService.open_project(svc.repository.root,actor='复核者').get_quality_view(bid,expected_revision=r.revision_id)['quality']['artifacts'][r.object_id]['status']=='completed'


@pytest.mark.parametrize('kind',['authorization','external'])
def test_E02_E03_external_or_authorization_is_not_proof(ready,runtime,kind):
    svc,bid,_=ready;prep=svc.get_preparation_view(bid)['preparation']
    if kind=='external':
        fresh=runtime/'external';fresh.mkdir()
        svc,bid,_=prepared(fresh,approved=False)
        prep=svc.get_preparation_view(bid)['preparation']
        from ui_external_inputs import adoption_payload
        from application.bulk_preparation import mapping_body
        view=svc.get_project_view()
        # Use an independent actual registration record, not a fabricated flag.
        payload=adoption_payload(prep,view.state['batches'][bid],project_id=view.project_id,batch_id=bid,columns=[2],provider='测试提供者',note='外部采用仍未独立核实',actor=svc.repository.actor)
        svc.save_mapping_review(bid,payload,command_id=command(),expected_revision=view.revision_id)
        prep=svc.get_preparation_view(bid)['preparation']
        evidence=next(e for e in prep['evidence_records'] if 'external_input_declaration' in e['source_locator'])
    else:
        evidence=next(e for e in prep['evidence_records'] if 'external_calculation_authorization' in e['source_locator'])
    with pytest.raises(ValidationError,match='不能核实'):
        verify(svc,bid,evidence)


def test_E05_direct_service_cannot_bypass_verification(ready):
    svc,bid,_=ready;evidence=add_evidence(svc,bid)
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation'];body=mapping_body(prep['mapping'])
    body['reviews']=[{'target':{'axis':'source_nature','column':2},'review_state':'user_confirmed','basis_type':'user_formal_review',
        'reason':'文字自称已核实但没有结构化正式核实记录','evidence_refs':[{k:evidence[k] for k in ('evidence_id','source_sha256','source_locator')}]}]
    rev=svc.get_project_view().revision_id
    with pytest.raises(ValidationError):svc.save_mapping_review(bid,body,command_id=command(),expected_revision=rev)
    assert svc.get_project_view().revision_id==rev


def test_E11_verification_is_target_specific(ready):
    svc,bid,_=ready;evidence=add_evidence(svc,bid);verify(svc,bid,evidence)
    result=svc.get_evidence_reference_view(bid,purpose='source_nature_proof',target={'kind':'source_nature','column':3,'decision':'formula_derived'},expected_revision=svc.get_project_view().revision_id)
    assert not result['eligible_refs']


@pytest.mark.parametrize('field,value',[('metadata',{'correction_verification':'not_independently_verified'}),('decision','user_confirmed'),('flag',True)])
def test_E04_text_or_client_flags_never_verify(ready,field,value):
    svc,bid,_=ready;evidence=add_evidence(svc,bid)
    target={'kind':'source_nature','column':2,'decision':'formula_derived'}
    if field=='metadata': evidence['source_locator']['description']=str(value)
    fake=copy.deepcopy(evidence)
    if field=='flag': fake['verified']=value
    if field=='decision': fake['decision']=value
    result=evaluate_evidence_eligibility(evidence=fake,verification_records=[],project_id=svc.get_project_view().project_id,
        owner_batch_id=bid,purpose='source_nature_proof',target=target,policy_fingerprint=semantic_identity()['policy_fingerprint'])
    assert not result['eligible'] and result['state']=='pending_verification'


def test_E06_registry_hash_covers_policy_code_but_not_presentation(tmp_path,monkeypatch):
    import json,hashlib
    import quality_dependencies
    original=quality_dependencies.RELEASE_ROOT
    clone=tmp_path/'release';shutil.copytree(original,clone,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    monkeypatch.setattr(quality_dependencies,'RELEASE_ROOT',clone)
    before=quality_dependencies.semantic_identity()
    policy=clone/'interface/quality_service.py';policy.write_text(policy.read_text(encoding='utf-8')+'\n# altered policy bytes\n',encoding='utf-8')
    regpath=clone/'QC_EXTENSION_REGISTRY.json';reg=json.loads(regpath.read_text(encoding='utf-8'))
    for row in reg['files']:
        p=clone/row['path'];data=p.read_bytes();row.update(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
    regpath.write_text(json.dumps(reg,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    changed=quality_dependencies.semantic_identity();assert changed['extension_identity']!=before['extension_identity']
    assert changed['policy_fingerprint']!=before['policy_fingerprint']
    view=clone/'interface/pages/7_QC与诊断.py';display=view.read_text(encoding='utf-8')+'\n# pure page layout only\n';view.write_text(display,encoding='utf-8')
    stable=quality_dependencies.semantic_identity();assert stable==changed


def test_E05_external_registered_record_no_page_bypass(ready,runtime):
    fresh=runtime/'external';fresh.mkdir();svc,bid,_=prepared(fresh,approved=False)
    from ui_external_inputs import adoption_payload
    from application.bulk_preparation import mapping_body
    prep=svc.get_preparation_view(bid)['preparation'];view=svc.get_project_view()
    payload=adoption_payload(prep,view.state['batches'][bid],project_id=view.project_id,batch_id=bid,columns=[2],provider='测试提供者',note='外部采用仍未独立核实',actor=svc.repository.actor)
    svc.save_mapping_review(bid,payload,command_id=command(),expected_revision=view.revision_id)
    prep=svc.get_preparation_view(bid)['preparation'];e=next(e for e in prep['evidence_records'] if 'external_input_declaration' in e['source_locator'])
    projection=svc.get_evidence_reference_view(bid,purpose='source_nature_proof',target={'kind':'source_nature','column':2,'decision':'formula_derived'},expected_revision=svc.get_project_view().revision_id)
    assert not projection['eligible_refs'] and any(r['evidence_id']==e['evidence_id'] for r in projection['excluded_records'])


def test_E13_command_replay_and_stale_session(ready):
    from application.errors import StaleRevisionError
    svc,bid,_=ready;evidence=add_evidence(svc,bid);cmd=command();old=svc.get_project_view().revision_id
    r=verify(svc,bid,evidence,cmd=cmd);events=svc.query_audit()
    assert verify(svc,bid,evidence,cmd=cmd).reused
    assert svc.query_audit()==events
    with pytest.raises(StaleRevisionError):svc.run_quality_checks(bid,{'branch':'raw'},command_id=command(),expected_revision=old)


def test_QG01_exact_repository_create_and_open(runtime):
    svc,bid,_=prepared(runtime)
    assert type(svc.repository) is QualityRepository
    assert type(QualityService.open_project(svc.repository.root,actor='重开者').repository) is QualityRepository


def test_QG02_real_qc_diagnostics_persistence(runtime):
    svc,bid,raw=prepared(runtime)
    before=file_sha256(raw)
    r=qc(svc,bid)
    d=svc.run_diagnostics(bid,r.object_id,command_id=command(),expected_revision=r.revision_id)
    view=svc.get_project_view()
    assert view.writes_allowed,view.blockers
    q=view.state['batches'][bid]['quality']
    assert len(q['artifacts'])==2
    report=load_quality(q['artifacts'][r.object_id]['value'])
    assert any(f.rule_id=='mad_outlier' and f.status=='not_assessable' for f in report.findings)
    reopened=QualityService.open_project(svc.repository.root,actor='独立重开者')
    assert reopened.get_project_view().state['batches'][bid]['quality']==q
    assert file_sha256(raw)==before
    details=svc.get_quality_finding_details(bid,r.object_id,report.findings[0].finding_id,expected_revision=d.revision_id)
    assert details['run_id']==report.run_id and details['audit_events']


def test_QG08_parent_repository_replacement_rejected(runtime):
    from application.calculation_service import CalculationService
    svc,bid,_=prepared(runtime)
    CalculationService.__init__(svc,svc.repository.root,actor='错误替身')
    with pytest.raises(ValidationError,match='精确'):
        svc.get_project_view()


def test_repository_validation_never_constructs_service(runtime,monkeypatch):
    svc,bid,_=prepared(runtime);qc(svc,bid)
    def fail(*a,**k):raise AssertionError('Repository constructed QualityService')
    monkeypatch.setattr(QualityService,'__init__',fail)
    assert svc.repository.inspect().writes_allowed


def test_E04_pending_is_never_verified(runtime):
    svc,bid,_=prepared(runtime)
    prep=svc.get_preparation_view(bid)['preparation']
    assert prep['evidence_reference_options']
    assert not any(r['eligible'] for r in prep['evidence_reference_options'])
