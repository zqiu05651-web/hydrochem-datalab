"""Batch4 orchestration and the ONE module-level evidence qualification policy."""
import copy
import hashlib
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
from application import storage
from application import storage as app_storage
from application.errors import ValidationError, ProjectBlockedError
from application.confirmation_policy import fingerprint, formal, check_evidence, validate_review
from application.preparation_models import now, BASES
from application.preparation_workflow import axis_target
from application.preparation_codecs import envelope, load_report, load_traces, unpack
from application.models import CommandResult
from core.quality_control import QualityControlConfig, run_quality_checks as frozen_quality
from core.diagnostics import run_diagnostics as frozen_diagnostics
from ui_approved_calculation import ApprovedCalculationService, authorization_metadata
from ui_external_inputs import external_metadata
from quality_models import empty_quality, PURPOSES, POLICY_VERSION, ROLES, MAD_NOTICE, DIAGNOSTIC_NOTICE
from quality_codecs import exact, pack_quality, load_quality, pack_diagnostics, load_diagnostics
from quality_dependencies import semantic_identity, input_dependencies, artifact_current
from quality_context import assemble_context
from repository_quality import QualityRepository

VERIFICATION_FIELDS = {'verification_id', 'project_id', 'owner_batch_id', 'evidence_id',
    'evidence_record_sha256', 'purpose', 'target', 'target_fingerprint', 'review_state',
    'verification_decision', 'basis_type', 'actor', 'recorded_at', 'reason', 'policy_version',
    'policy_fingerprint', 'command_id', 'terminal_event_id', 'supersedes'}


def evaluate_evidence_eligibility(*, evidence, verification_records, project_id,
                                  owner_batch_id, purpose, target, policy_fingerprint):
    """Pure policy. Explicit snapshots only; no service, repository, time or I/O."""
    if purpose not in PURPOSES or not isinstance(target, dict) or not target:
        raise ValidationError('核实用途/目标不完整')
    if not isinstance(verification_records, (list, tuple)) or not isinstance(evidence, dict):
        raise ValidationError('依据或核实记录结构非法')
    if not all(k in evidence for k in ('evidence_id', 'source_sha256', 'source_locator', 'applies_to')):
        raise ValidationError('依据字段缺失')
    locator = evidence['source_locator']
    if not isinstance(locator, dict):
        raise ValidationError('依据定位结构非法')
    has_external = 'external_input_declaration' in locator
    has_authorization = 'external_calculation_authorization' in locator
    external = external_metadata(evidence)
    authorization = authorization_metadata(evidence)
    if (has_external and external is None) or (has_authorization and authorization is None) or (external and authorization):
        raise ValidationError('外部登记/授权元数据非法或冲突')
    if external:
        return {'classification': 'external_version_registration', 'eligible': False,
                'state': 'not_independently_verified', 'reason': '外部版本登记不是修正证明',
                'label': '外部版本登记（修正依据未独立核实）', 'verification_id': None}
    if authorization:
        return {'classification': 'calculation_use_authorization', 'eligible': False,
                'state': 'usage_only', 'reason': '计算使用批准不是修正依据核实',
                'label': '计算使用已批准（不等于修正依据已核实）', 'verification_id': None}
    matches = []
    superseded = {r.get('supersedes') for r in verification_records}
    for record in verification_records:
        exact(record, VERIFICATION_FIELDS, '目标核实记录')
        if (record['basis_type'] not in set(BASES) - {'temporary_inference'} or
                record['review_state'] != 'user_confirmed' or
                record['verification_decision'] != 'verified_for_target' or
                not isinstance(record['recorded_at'], str) or not record['recorded_at'] or
                not isinstance(record['actor'], str) or not record['actor'].strip() or
                not isinstance(record['reason'], str) or len(record['reason'].strip()) < 5):
            raise ValidationError('目标核实记录不是有效正式核对')
        if (record['project_id'] != project_id or record['owner_batch_id'] != owner_batch_id or
                record['evidence_id'] != evidence['evidence_id']):
            continue
        if (record['verification_id'] not in superseded and record['purpose'] == purpose and
                record['target'] == target and record['target_fingerprint'] == fingerprint(target) and
                record['evidence_record_sha256'] == fingerprint(evidence) and
                record['policy_fingerprint'] == policy_fingerprint and record['policy_version'] == POLICY_VERSION and
                record['review_state'] == 'user_confirmed' and record['basis_type'] != 'temporary_inference' and
                record['verification_decision'] == 'verified_for_target' and record['actor'] and
                record['recorded_at'] and len(record['reason'].strip()) >= 5):
            matches.append(record)
    if len(matches) > 1:
        raise ValidationError('目标核实记录多重匹配')
    if matches:
        return {'classification': 'ordinary_candidate', 'eligible': True, 'state': 'verified_for_target',
                'reason': '', 'label': '针对本目标已正式核实', 'verification_id': matches[0]['verification_id']}
    return {'classification': 'ordinary_candidate', 'eligible': False, 'state': 'pending_verification',
            'reason': '没有当前目标有效的正式核实记录', 'label': '普通候选／待核实', 'verification_id': None}


def canonical_target(state, batch_id, purpose, target):
    if purpose not in PURPOSES or not isinstance(target, dict):
        raise ValidationError('未知用途或目标')
    batch = state['batches'][batch_id]
    prep = batch.get('preparation', {})
    kind = target.get('kind')
    base = {'batch_id': batch_id, 'source_sha256': batch['source']['sha256'],
            'sheet': batch['import_parse']['snapshot']['sheet'],
            'parse_fingerprint': batch['import_parse']['fingerprint'], 'purpose': purpose}
    if kind == 'source_nature':
        exact(target, ('kind', 'column', 'decision'), '来源目标')
        matches = [d for d in prep['input_declarations'] if d['column_index'] == target['column'] and d['column_role'] == 'input']
        if len(matches) != 1 or target['decision'] not in ('measured', 'formula_derived'):
            raise ValidationError('来源目标缺失或决定无效')
        d = matches[0]
        return {**base, **target, 'axis_target': axis_target(d, 'source_nature'),
                'declared_metric': d['metric_selection'], 'declared_unit': d['unit_selection'],
                'scopes': [{'batch_id': batch_id, 'columns': [d['column_index']], 'rows': d['row_scope']}]}
    if kind in ('detection_limit', 'marker'):
        exact(target, ('kind', 'trace_id', 'decision'), '检测目标')
        traces = load_traces(prep['artifacts']['traces']['value'])
        matches = [t for t in traces.records if t.trace_id == target['trace_id']]
        if len(matches) != 1:
            raise ValidationError('检测目标trace缺失或不唯一')
        t = matches[0]
        return {**base, **target, 'raw_trace_sha256': fingerprint(asdict(t)),
                'scopes': [{'batch_id': batch_id, 'columns': [t.excel_column], 'rows': [t.excel_row]}]}
    if kind == 'formula':
        exact(target, ('kind', 'event_id'), '公式目标')
        report = load_report(prep['artifacts']['cleaning']['report'])
        matches = [i for i in report.items if i.event_id == target['event_id']]
        if len(matches) != 1:
            raise ValidationError('公式问题缺失或不唯一')
        issue = matches[0]
        traces = load_traces(prep['artifacts']['traces']['value'])
        ts = [t for t in traces.records if t.trace_id in issue.conflicting_trace_ids]
        if not ts:
            ds = [d for d in prep['input_declarations'] if issue.event_id == 'source-' + fingerprint(axis_target(d, 'source_nature'))]
            if len(ds) != 1:
                raise ValidationError('公式问题没有完整物理范围')
            columns, rows = [ds[0]['column_index']], ds[0]['row_scope']
        else:
            columns, rows = sorted({t.excel_column for t in ts}), sorted({t.excel_row for t in ts})
        return {**base, **target, 'issue_sha256': fingerprint(asdict(issue)),
                'scopes': [{'batch_id': batch_id, 'columns': columns, 'rows': rows}]}
    if kind == 'pairing':
        exact(target, ('kind', 'generation_id', 'event_id'), '配对目标')
        analysis = batch.get('analysis', {})
        current_id = analysis.get('current', {}).get('pairing')
        current = analysis.get('artifacts', {}).get(current_id)
        # Confirmation publishes a new immutable object for the same pairing
        # generation. Only the current pointer is authoritative; older object
        # revisions remain historical and must not make the target ambiguous.
        matches = ([current] if current and current.get('kind') == 'pairing' and
                   current.get('status') != 'invalidated' and
                   current.get('link_context', {}).get('generation_id') == target['generation_id'] else [])
        if len(matches) != 1:
            raise ValidationError('配对代次不存在或不唯一')
        pair = matches[0]
        links = [r for r in pair['links'] if r['event_id'] == target['event_id']]
        if len(links) != 1:
            raise ValidationError('配对问题缺失或不唯一')
        scopes = []
        for cell in links[0]['qualified_cells']:
            peers = [(bid, b) for bid, b in state['batches'].items() if bid in pair['dependencies'] and
                     b['source']['sha256'] == cell['source_sha256'] and b['import_parse']['snapshot']['sheet'] == cell['sheet']]
            if len(peers) != 1:
                raise ValidationError('配对双方来源无法唯一定位')
            from openpyxl.utils.cell import coordinate_to_tuple
            row, column = coordinate_to_tuple(cell['address'])
            scopes.append({'batch_id': peers[0][0], 'columns': [column], 'rows': [row]})
        return {**base, **target, 'link': copy.deepcopy(links[0]), 'scopes': scopes}
    raise ValidationError('不支持的依据目标')


def validate_profile(profile, batch):
    exact(profile, ('water_types', 'references', 'review_state', 'reason', 'actor', 'recorded_at'), 'QC配置')
    samples = batch.get('preparation', {}).get('mapping', {}).get('sample_ids', [])
    if profile['review_state'] not in ('user_confirmed', 'provisional') or len(profile['reason'].strip()) < 5:
        raise ValidationError('QC配置需明确状态与至少5字原因')
    if (not isinstance(profile['water_types'], dict) or set(profile['water_types']) - set(samples) or
            any(not isinstance(v, str) or not v.strip() for v in profile['water_types'].values())):
        raise ValidationError('水体类型范围非法')
    if not isinstance(profile['references'], dict):
        raise ValidationError('参考配置必须为字典')
    for key, value in profile['references'].items():
        if key not in {s + '|' + m for s in samples for m in ('TDS', 'pH', 'EC')}:
            raise ValidationError('参考配置范围非法；TEMP仅作参考')
        if (not isinstance(value, dict) or set(value) - {'reference_id', 'role', 'participates', 'reason', 'evidence_refs'} or
                value.get('role', 'unknown') not in ROLES or type(value.get('participates', True)) is not bool or
                len(value.get('reason', '').strip()) < 5):
            raise ValidationError('参考选源/角色/参与状态及原因非法')
        if value.get('role') == 'nonindependent_derived' and value.get('participates', True):
            raise ValidationError('已确认为非独立派生的参考值不能恢复为独立比较；须先更正角色并留记录')
        snapshot = batch.get('import_parse', {}).get('snapshot', {})
        source = batch.get('source', {}).get('sha256')
        metric = key.split('|', 1)[1]
        declarations = [d for d in batch.get('preparation', {}).get('input_declarations', [])
                        if d.get('metric_selection') == metric]
        valid_refs = set()
        for d in declarations:
            for row in batch.get('preparation', {}).get('mapping', {}).get('included_rows', []):
                cell = snapshot['cells'][row-1][d['column_index']-1]
                payload = {'source_sha256': source, 'sheet': snapshot['sheet'], 'cell': cell['address']}
                valid_refs.add(hashlib.sha256(app_storage.canonical_bytes(payload)).hexdigest())
        if value.get('reference_id') not in valid_refs:
            raise ValidationError('配置引用的非离子原格不属于当前来源/范围')


def validate_evidence_state(state, project_id, batch_id, quality, *, previous=None):
    """Persistence guards delegate eligibility to the same pure function."""
    prep = state['batches'][batch_id].get('preparation', {})
    records = quality['evidence_verifications']
    for vid, record in records.items():
        exact(record, VERIFICATION_FIELDS, '目标核实记录')
        if vid != record['verification_id'] or record['project_id'] != project_id:
            raise ValidationError('核实记录身份不符')
        owner = state['batches'].get(record['owner_batch_id'])
        if not owner:
            raise ValidationError('核实依据所属批次不存在')
        evidence = [e for e in owner.get('preparation', {}).get('evidence_records', []) if e['evidence_id'] == record['evidence_id']]
        if len(evidence) != 1 or record['target_fingerprint'] != fingerprint(record['target']):
            raise ValidationError('核实依据引用或目标摘要不符')
        if (record['review_state'] != 'user_confirmed' or record['verification_decision'] != 'verified_for_target'
                or record['basis_type'] not in set(BASES) - {'temporary_inference'}
                or len(record['reason'].strip()) < 5 or not record['actor'] or not record['recorded_at']
                or not isinstance(record['policy_fingerprint'], str) or len(record['policy_fingerprint']) != 64):
            raise ValidationError('伪核实状态')
        # Validate historical content with its recorded policy. Current eligibility
        # is recomputed separately; never rewrite history to the new identity.
        result = evaluate_evidence_eligibility(evidence=evidence[0], verification_records=list(records.values()),
            project_id=project_id, owner_batch_id=record['owner_batch_id'], purpose=record['purpose'],
            target=record['target'], policy_fingerprint=record['policy_fingerprint'])
        if result['classification'] != 'ordinary_candidate':
            raise ValidationError('外部登记/授权不能成为科学核实记录')
        if record['evidence_record_sha256'] != fingerprint(evidence[0]):
            # Original evidence records are append-only. Changed evidence content
            # is corruption, distinct from a target/identity becoming historical.
            raise ValidationError('核实依据内容摘要不符')
    if previous is None:
        return
    old = previous['batches'].get(batch_id, {}).get('preparation', {})
    old_ids = {r['review_id'] for r in old.get('review_records', [])}
    for review in prep.get('review_records', []):
        if review['review_id'] in old_ids or not formal(review):
            continue
        if review['target_ref'].get('axis') == 'marker':
            require_snapshot_evidence(state, project_id, batch_id, 'marker_interpretation',
                {'kind': 'marker', 'trace_id': review['target_ref']['trace_id'], 'decision': review['decision']}, review['evidence_refs'])
            continue
        if review['target_ref'].get('axis') != 'source_nature':
            continue
        column = review['target_ref']['column_index']
        refs = review['evidence_refs']
        found = [e for e in prep['evidence_records'] if e['evidence_id'] in {r['evidence_id'] for r in refs}]
        # The dedicated external-use path remains a usage fact, never verified.
        decisions = [evaluate_evidence_eligibility(evidence=e, verification_records=list(records.values()),
                     project_id=project_id, owner_batch_id=batch_id, purpose='source_nature_proof',
                     target=canonical_target(state, batch_id, 'source_nature_proof',
                         {'kind': 'source_nature', 'column': column, 'decision': review['decision']}),
                     policy_fingerprint=semantic_identity()['policy_fingerprint']) for e in found]
        if decisions and all(r['classification'] == 'calculation_use_authorization' for r in decisions):
            from ui_approved_calculation import current_authorizations
            grants = current_authorizations(prep, project_id, batch_id)
            if review['decision'] == 'formula_derived' and any(column in g['columns'] for g in grants):
                continue
        if not decisions or not all(r['eligible'] for r in decisions):
            raise ValidationError('来源证明缺少当前目标有效正式核实记录')
        require_snapshot_evidence(state, project_id, batch_id, 'source_nature_proof',
            {'kind': 'source_nature', 'column': column, 'decision': review['decision']}, refs)
    current_limits = prep.get('artifacts', {}).get('cleaning', {}).get('policy', {}).get('limits', {})
    if prep.get('artifacts', {}).get('cleaning') != old.get('artifacts', {}).get('cleaning'):
        for tid, limit in current_limits.items():
            require_snapshot_evidence(state, project_id, batch_id, 'detection_limit',
                {'kind': 'detection_limit', 'trace_id': tid, 'decision': {k: limit[k] for k in ('value','unit','limit_type')}}, limit['evidence_refs'])
    old_analysis = previous['batches'].get(batch_id, {}).get('analysis', {}).get('artifacts', {})
    for oid, artifact in state['batches'][batch_id].get('analysis', {}).get('artifacts', {}).items():
        if oid in old_analysis:
            continue
        if artifact['kind'] == 'source_confirmation':
            if artifact.get('exact_formula_use_confirmations'):
                from ui_approved_calculation import current_authorizations
                grants = current_authorizations(prep, project_id, batch_id)
                known = {g['evidence']['evidence_id'] for g in grants}
                if not known or any(not set(item['authorization_ids']) <= known or not item['authorization_ids']
                                    for item in artifact['exact_formula_use_confirmations']):
                    raise ValidationError('外部公式使用记录缺少精确授权')
            else:
                require_snapshot_evidence(state, project_id, batch_id, 'correction_proof',
                    {'kind': 'formula', 'event_id': artifact['event_id']}, artifact['review']['evidence_refs'])
        elif artifact['kind'] == 'pairing':
            for review in artifact.get('reviews', []):
                links = [r for r in artifact['links'] if r['key'] == review['target_ref']]
                if len(links) != 1:
                    raise ValidationError('配对核实目标不唯一')
                require_snapshot_evidence(state, project_id, batch_id, 'correction_proof',
                    {'kind': 'pairing', 'generation_id': artifact['link_context']['generation_id'],
                     'event_id': links[0]['event_id']}, review['evidence_refs'])


def require_snapshot_evidence(state, project_id, batch_id, purpose, target, refs):
    canonical = canonical_target(state, batch_id, purpose, target)
    identity = semantic_identity()
    if not refs or len({r['evidence_id'] for r in refs}) != len(refs):
        raise ValidationError('科学证明需非重复的目标核实引用')
    verifications = [r for b in state['batches'].values()
                     for r in b.get('quality', {}).get('evidence_verifications', {}).values()]
    selected = []
    for ref in refs:
        found = [(owner, e) for owner in {s['batch_id'] for s in canonical['scopes']}
                 for e in state['batches'][owner]['preparation']['evidence_records']
                 if {k: e[k] for k in ('evidence_id','source_sha256','source_locator')} == ref]
        if len(found) != 1:
            raise ValidationError('依据跨项目、不唯一或定位不符')
        owner, evidence = found[0]
        decision = evaluate_evidence_eligibility(evidence=evidence, verification_records=verifications,
            project_id=project_id, owner_batch_id=owner, purpose=purpose, target=canonical,
            policy_fingerprint=identity['policy_fingerprint'])
        if not decision['eligible']:
            raise ValidationError(decision['reason'])
        selected.append((owner, ref))
    for scope in canonical['scopes']:
        owner = state['batches'][scope['batch_id']]
        owner_refs = [r for bid, r in selected if bid == scope['batch_id']]
        if not owner_refs:
            raise ValidationError('依据未覆盖所有参与批次')
        check_evidence(owner_refs, owner['preparation']['evidence_records'], source_sha=owner['source']['sha256'],
                       sheet=owner['import_parse']['snapshot']['sheet'], columns=scope['columns'], rows=scope['rows'])


class QualityService(ApprovedCalculationService):
    def __init__(self, path, *, actor):
        self.repository = QualityRepository(path, actor)

    def get_project_view(self):
        if type(self.repository) is not QualityRepository:
            raise ValidationError('Batch4必须使用精确QualityRepository类型')
        return super().get_project_view()

    def _batch(self, batch_id, *, writable=False):
        if type(self.repository) is not QualityRepository:
            raise ValidationError('Batch4必须使用精确QualityRepository类型')
        return super()._batch(batch_id, writable=writable)

    def _quality_batch(self, batch_id, expected_revision, *, writable=False):
        view, batch = self._batch(batch_id, writable=writable)
        self._revision(view, expected_revision)
        if view.state is None or not view.writes_allowed:
            raise ProjectBlockedError('项目证据不可核验：' + '；'.join(view.blockers))
        self._evidence_current(batch)
        return view, batch

    def get_preparation_view(self, batch_id):
        result = super().get_preparation_view(batch_id)
        view, batch = self._batch(batch_id)
        self._revision(view, result['revision_id'])
        identity = semantic_identity()
        records = list(batch.get('quality', {}).get('evidence_verifications', {}).values())
        result['preparation']['evidence_reference_options'] = [
            {**evaluate_evidence_eligibility(evidence=e, verification_records=records,
                 project_id=view.project_id, owner_batch_id=batch_id, purpose='correction_proof',
                 target={'registration_listing': True, 'project_id': view.project_id, 'batch_id': batch_id},
                 policy_fingerprint=identity['policy_fingerprint']),
             'evidence_id': e['evidence_id'], 'owner_batch_id': batch_id,
             'canonical_ref': {k: copy.deepcopy(e[k]) for k in ('evidence_id','source_sha256','source_locator')}}
            for e in result['preparation']['evidence_records']]
        return result

    def _refs(self, view, batch_id, purpose, target):
        canonical = canonical_target(view.state, batch_id, purpose, target)
        identity = semantic_identity()
        records = [r for b in view.state['batches'].values()
                   for r in b.get('quality', {}).get('evidence_verifications', {}).values()]
        rows = []
        for owner in sorted({s['batch_id'] for s in canonical['scopes']}):
            batch = view.state['batches'][owner]
            self._evidence_current(batch)
            for evidence in batch.get('preparation', {}).get('evidence_records', []):
                decision = evaluate_evidence_eligibility(evidence=evidence, verification_records=records,
                    project_id=view.project_id, owner_batch_id=owner, purpose=purpose,
                    target=canonical, policy_fingerprint=identity['policy_fingerprint'])
                rows.append({**decision, 'owner_batch_id': owner, 'evidence_id': evidence['evidence_id'],
                    'canonical_ref': {k: copy.deepcopy(evidence[k]) for k in ('evidence_id','source_sha256','source_locator')},
                    'scope': copy.deepcopy(evidence['applies_to'])})
        return canonical, rows

    def get_evidence_reference_view(self, batch_id, *, purpose, target, expected_revision):
        view, _ = self._quality_batch(batch_id, expected_revision)
        canonical, rows = self._refs(view, batch_id, purpose, target)
        return {'project_id': view.project_id, 'batch_id': batch_id, 'revision_id': view.revision_id,
                'purpose': purpose, 'target_fingerprint': fingerprint(canonical),
                'eligible_refs': [r for r in rows if r['eligible']],
                'pending_candidates': [r for r in rows if not r['eligible'] and r['classification'] == 'ordinary_candidate'],
                'excluded_records': [r for r in rows if r['classification'] != 'ordinary_candidate']}

    def _require_verified_evidence(self, view, batch_id, purpose, target, refs):
        require_snapshot_evidence(view.state, view.project_id, batch_id, purpose, target, refs)

    def _quality_command(self, view, batch_id, operation, payload, build, *, command_id, expected_revision,
                         start, end, object_type):
        storage.uuid_text(command_id)
        fp = fingerprint({'operation': operation, 'project_id': view.project_id, 'batch_id': batch_id,
                          'payload': payload, 'actor': self.repository.actor})
        q = view.state['batches'][batch_id].get('quality', empty_quality())
        prior = q['commands'].get(command_id)
        if prior:
            if prior['fingerprint'] != fp:
                raise ValidationError('同一command_id不得用于不同输入')
            return CommandResult(view.revision_id, command_id, prior['object_id'], (prior['terminal_event_id'],), reused=True)
        oid = str(uuid4())
        def builder(state, directory, bid):
            quality = state['batches'][bid].setdefault('quality', empty_quality())
            build(state, quality, oid)
            intent = storage.read_json(self.repository.root / 'intents' / (command_id + '.json'))
            quality['commands'][command_id] = {'command_id': command_id, 'fingerprint': fp,
                'object_id': oid, 'terminal_event_id': intent['terminal_event_id'], 'operation': operation}
            if operation == 'evidence_verification':
                for r in quality['evidence_verifications'].values():
                    if r['command_id'] == command_id:
                        r['terminal_event_id'] = intent['terminal_event_id']
            return state
        def audit(adapter, state, bid):
            a = state['batches'][bid]['quality']['artifacts'].get(oid)
            details = {'purpose': operation, 'quality_schema': 1}
            if a:
                report = load_quality(a['value']) if a['kind'] == 'quality' else load_diagnostics(a['value'])
                details.update(report_run_id=report.run_id, payload_sha256=a['value']['sha256'],
                               source_quality_run_id=a.get('source_quality_run_id'))
            return {'event_ids': (), 'details': details}
        return self.repository.publish(project=storage.read_json(self.repository.root/'project.json'),
            command_id=command_id, fingerprint=fp, batch_id=batch_id, object_id=oid,
            started_type=start, terminal_type=end, expected_revision=expected_revision,
            object_type=object_type, sample_ids=view.state['batches'][batch_id].get('preparation', {}).get('mapping', {}).get('sample_ids', []),
            build_state=builder, audit_candidate=audit)

    def verify_evidence_for_target(self, batch_id, request, *, command_id, expected_revision):
        exact(request, ('purpose', 'target', 'evidence_refs', 'verification_decision', 'review', 'acknowledged'), '核实命令')
        if request['acknowledged'] is not True or request['verification_decision'] != 'verified_for_target' or not formal(request['review']):
            raise ValidationError('必须明确正式核实，不可用采用或草稿代替')
        if len(request['review'].get('reason', '').strip()) < 5:
            raise ValidationError('核实原因至少5字')
        with self.repository.lock():
            view, _ = self._quality_batch(batch_id, expected_revision, writable=True)
            canonical, rows = self._refs(view, batch_id, request['purpose'], request['target'])
            review = validate_review(request['review'], target=canonical, decision='verified_for_target', actor=self.repository.actor)
            selected = []
            for ref in request['evidence_refs']:
                exact(ref, ('owner_batch_id', 'evidence_id'), '核实引用')
                matches = [r for r in rows if r['owner_batch_id'] == ref['owner_batch_id'] and r['evidence_id'] == ref['evidence_id']]
                if len(matches) != 1 or matches[0]['classification'] != 'ordinary_candidate':
                    raise ValidationError('外部登记/授权或无效记录不能核实为修正证明')
                if ref in selected:
                    raise ValidationError('核实引用重复')
                selected.append(ref)
            if not selected:
                raise ValidationError('请选择真实普通依据')
            for scope in canonical['scopes']:
                owner = view.state['batches'][scope['batch_id']]
                refs = [r['canonical_ref'] for r in rows if {'owner_batch_id':r['owner_batch_id'], 'evidence_id':r['evidence_id']} in selected
                        and r['owner_batch_id'] == scope['batch_id']]
                if not refs:
                    raise ValidationError('核实依据未覆盖所有参与批次')
                check_evidence(refs, owner['preparation']['evidence_records'], source_sha=owner['source']['sha256'],
                    sheet=owner['import_parse']['snapshot']['sheet'], columns=scope['columns'], rows=scope['rows'])
            identity = semantic_identity()
            def build(state, q, oid):
                for ref in selected:
                    evidence = next(e for e in state['batches'][ref['owner_batch_id']]['preparation']['evidence_records'] if e['evidence_id'] == ref['evidence_id'])
                    older = [r for r in q['evidence_verifications'].values() if r['owner_batch_id'] == ref['owner_batch_id'] and r['evidence_id'] == ref['evidence_id'] and r['purpose'] == request['purpose'] and r['target_fingerprint'] == fingerprint(canonical)]
                    vid = str(uuid4())
                    q['evidence_verifications'][vid] = {'verification_id': vid, 'project_id': view.project_id,
                        **ref, 'evidence_record_sha256': fingerprint(evidence), 'purpose': request['purpose'],
                        'target': canonical, 'target_fingerprint': fingerprint(canonical),
                        'review_state': 'user_confirmed', 'verification_decision': 'verified_for_target',
                        'basis_type': review.basis_type, 'actor': self.repository.actor,
                        'recorded_at': review.recorded_at, 'reason': review.reason,
                        'policy_version': POLICY_VERSION, 'policy_fingerprint': identity['policy_fingerprint'],
                        'command_id': command_id, 'terminal_event_id': None,
                        'supersedes': older[-1]['verification_id'] if older else None}
            return self._quality_command(view, batch_id, 'evidence_verification', request, build,
                command_id=command_id, expected_revision=expected_revision, start='manual_confirmation_started',
                end='manual_confirmation_recorded', object_type='evidence_verification')

    def save_quality_profile(self, batch_id, profile, *, command_id, expected_revision):
        exact(profile, ('water_types', 'references', 'review_state', 'reason'), 'QC配置提交')
        with self.repository.lock():
            view, batch = self._quality_batch(batch_id, expected_revision, writable=True)
            value = {**copy.deepcopy(profile), 'actor': self.repository.actor, 'recorded_at': now()}
            validate_profile(value, batch)
            def build(state, q, oid):
                q['profiles'][oid] = {'profile_id': oid, 'value': value, 'sha256': fingerprint(value)}
                q['profile_id'] = oid
            return self._quality_command(view, batch_id, 'qc_configuration', profile, build,
                command_id=command_id, expected_revision=expected_revision,
                start='manual_confirmation_started', end='manual_confirmation_recorded', object_type='quality_profile')

    def _context(self, view, batch_id, request):
        if not isinstance(request, dict) or set(request) - {'branch', 'config'} or request.get('branch') not in ('raw', 'corrected'):
            raise ValidationError('QC请求必须明确分支，不能提交自造数据')
        config = QualityControlConfig(**request.get('config', {}))
        batch = view.state['batches'][batch_id]
        self._validate_authorization_scope(view, batch_id)
        q = batch.get('quality', empty_quality())
        p = q['profiles'].get(q['profile_id'], {}).get('value', {})
        if p.get('review_state') != 'user_confirmed':
            p = {}
        context = assemble_context(view, batch_id, request, p, semantic_identity())
        return context, config

    def get_quality_preflight(self, batch_id, *, expected_revision):
        view, _ = self._quality_batch(batch_id, expected_revision)
        try:
            ctx, _ = self._context(view, batch_id, {'branch': 'raw'})
        except (ValidationError, ValueError) as exc:
            return {'input_ready': False, 'reasons': [str(exc)], 'revision_id': view.revision_id}
        return {'input_ready': True, 'context': ctx.metadata, 'reasons': [], 'revision_id': view.revision_id}

    def run_quality_checks(self, batch_id, request, *, command_id, expected_revision):
        with self.repository.lock():
            view, _ = self._quality_batch(batch_id, expected_revision, writable=True)
            ctx, config = self._context(view, batch_id, request)
            identity = ctx.metadata['identity']
            deps = input_dependencies(view.state, batch_id)
            payload = {'request': request, 'dependencies': deps, 'identity': identity}
            q = view.state['batches'][batch_id].get('quality', empty_quality())
            for a in q['artifacts'].values():
                if a['kind'] == 'quality' and a['request'] == request and artifact_current(view.state, batch_id, a, identity):
                    if command_id in q['commands']:
                        break
                    return CommandResult(view.revision_id, command_id, a['object_id'], (), reused=True)
            def build(state, quality, oid):
                report = frozen_quality(ctx.data, input_file_sha256=ctx.metadata['source_sha256'],
                    units_map=ctx.units, water_types=ctx.metadata['water_types'], cbe_result=ctx.cbe,
                    cleaning_result=ctx.cleaning, trace_table=ctx.traces, detection_report=ctx.detection,
                    pairing_report=ctx.pairing, config=config)
                quality['artifacts'][oid] = {'object_id': oid, 'kind': 'quality', 'project_id': view.project_id,
                    'batch_id': batch_id, 'status': 'completed', 'dependencies': deps, 'identity': identity,
                    'value': pack_quality(report), 'context': envelope('qc_input_context', ctx.metadata),
                    'request': copy.deepcopy(request), 'read_revision_id': view.revision_id, 'invalidation_reason': None}
                quality['current']['quality'] = oid
            return self._quality_command(view, batch_id, 'quality', payload, build,
                command_id=command_id, expected_revision=expected_revision,
                start='quality_control_started', end='quality_control_completed', object_type='quality_report')

    def run_diagnostics(self, batch_id, quality_object_id, *, command_id, expected_revision):
        with self.repository.lock():
            view, batch = self._quality_batch(batch_id, expected_revision, writable=True)
            q = batch.get('quality', empty_quality())
            source = q['artifacts'].get(quality_object_id)
            if not source or source['kind'] != 'quality' or not artifact_current(view.state, batch_id, source):
                raise ValidationError('请选择当前有效的本项目QC对象')
            def build(state, quality, oid):
                report = frozen_diagnostics(load_quality(source['value']))
                quality['artifacts'][oid] = {**copy.deepcopy(source), 'object_id': oid, 'kind': 'diagnostics',
                    'value': pack_diagnostics(report), 'source_quality_object_id': quality_object_id,
                    'source_quality_run_id': report.source_quality_run_id,
                    'source_quality_payload_sha': source['value']['sha256'], 'read_revision_id': view.revision_id}
                quality['current']['diagnostics'] = oid
            return self._quality_command(view, batch_id, 'diagnostics', {'quality_object_id': quality_object_id,
                'quality_sha': source['value']['sha256']}, build, command_id=command_id, expected_revision=expected_revision,
                start='diagnostics_started', end='diagnostics_completed', object_type='diagnostic_report')

    def get_quality_view(self, batch_id, *, expected_revision):
        view, batch = self._quality_batch(batch_id, expected_revision)
        q = copy.deepcopy(batch.get('quality', empty_quality()))
        return {'project_id': view.project_id, 'batch_id': batch_id, 'revision_id': view.revision_id,
                'quality': q, 'mad_notice': MAD_NOTICE, 'diagnostic_notice': DIAGNOSTIC_NOTICE}

    def get_quality_finding_details(self, batch_id, object_id, finding_id, *, expected_revision):
        view = self.get_quality_view(batch_id, expected_revision=expected_revision)
        a = view['quality']['artifacts'].get(object_id)
        if not a or a['kind'] != 'quality':
            raise ValidationError('QC对象不属于当前项目/批次')
        report = load_quality(a['value'])
        matches = [f for f in report.findings if f.finding_id == finding_id]
        if len(matches) != 1:
            raise ValidationError('QC finding缺失或不唯一')
        f = matches[0]
        context = unpack(a['context'], 'qc_input_context')
        sources = [r for r in context['ions'] if r.get('selected_trace_id') in f.trace_ids]
        references = [r for r in context['references'] if r['sample_id'] == f.sample_id and (r['metric'] == f.field or f.field in ('EC', 'TDS', '电导率', '溶解性总固体'))]
        return {'object_id': object_id, 'run_id': report.run_id, 'status': a['status'], 'finding': f.to_dict(),
                'ion_sources': sources, 'references': references, 'context_limitations': context,
                'audit_events': [e for e in self.query_audit(batch_id=batch_id) if e.get('object_id') == object_id]}

    def get_diagnostic_details(self, batch_id, object_id, diagnostic_id, *, expected_revision):
        view = self.get_quality_view(batch_id, expected_revision=expected_revision)
        a = view['quality']['artifacts'].get(object_id)
        if not a or a['kind'] != 'diagnostics':
            raise ValidationError('诊断对象不属于当前项目/批次')
        report = load_diagnostics(a['value'])
        matches = [f for f in report.findings if f.diagnostic_id == diagnostic_id]
        if len(matches) != 1:
            raise ValidationError('诊断缺失或不唯一')
        return {'diagnostic': matches[0].to_dict(), 'notice': DIAGNOSTIC_NOTICE,
                'source_quality_object_id': a['source_quality_object_id'], 'source_quality_run_id': a['source_quality_run_id'],
                'sources': [self.get_quality_finding_details(batch_id, a['source_quality_object_id'], fid,
                    expected_revision=expected_revision) for fid in matches[0].source_finding_ids]}

    def confirm_analysis_issue(self, batch_id, event_id, review, *, command_id, expected_revision):
        view, _ = self._quality_batch(batch_id, expected_revision)
        self._require_verified_evidence(view, batch_id, 'correction_proof', {'kind':'formula','event_id':event_id}, review.get('evidence_refs', []))
        return super().confirm_analysis_issue(batch_id, event_id, review, command_id=command_id, expected_revision=expected_revision)

    def confirm_pairing_issue(self, batch_id, issue_ref, review, *, command_id, expected_revision):
        view, _ = self._quality_batch(batch_id, expected_revision)
        self._require_verified_evidence(view, batch_id, 'correction_proof', {'kind':'pairing', **issue_ref}, review.get('evidence_refs', []))
        return super().confirm_pairing_issue(batch_id, issue_ref, review, command_id=command_id, expected_revision=expected_revision)

    def save_mapping_review(self, batch_id, review, *, command_id, expected_revision):
        view, batch = self._quality_batch(batch_id, expected_revision)
        for item in review.get('reviews', []):
            if not formal(item):
                continue
            target = item.get('target', {})
            if target.get('axis') == 'source_nature':
                d = next((d for d in batch.get('preparation', {}).get('input_declarations', [])
                          if d['column_index'] == target.get('column')), None)
                if d is None:
                    raise ValidationError('来源确认请先保存结构/普通依据登记')
                decision = review.get('declarations', {}).get(str(target['column']), {}).get('source_nature_selection', d['source_nature_selection'])
                self._require_verified_evidence(view, batch_id, 'source_nature_proof',
                    {'kind': 'source_nature', 'column': target['column'], 'decision': decision}, item.get('evidence_refs', []))
            elif target.get('axis') == 'marker':
                self._require_verified_evidence(view, batch_id, 'marker_interpretation',
                    {'kind': 'marker', 'trace_id': target.get('trace_id'), 'decision': item.get('decision')}, item.get('evidence_refs', []))
        return super().save_mapping_review(batch_id, review, command_id=command_id, expected_revision=expected_revision)

    def run_cleaning(self, batch_id, policy, *, command_id, expected_revision):
        view, _ = self._quality_batch(batch_id, expected_revision)
        for tid, limit in policy.get('limits', {}).items():
            decision = {k: limit[k] for k in ('value','unit','limit_type')}
            self._require_verified_evidence(view, batch_id, 'detection_limit',
                {'kind':'detection_limit','trace_id':tid,'decision':decision}, limit.get('evidence_refs', []))
        return super().run_cleaning(batch_id, policy, command_id=command_id, expected_revision=expected_revision)
