"""Explicit batch3 commands; only current, audited disk objects are authoritative."""
import copy
import math
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
from io_excel import read_workbook
from core.constants import DEFAULT_CATIONS, IONS
from layout_detect import detect_layout
from formula_pairing import pair_workbook_sheets
from core.consistency import compute_cbe_verified, ConsistencyError
from . import storage
from .errors import ValidationError, StaleRevisionError, ProjectBlockedError
from .models import CommandResult, SCHEMA_VERSION, PENDING_STEPS
from .repository import software_identity
from .repository_calculation import CalculationRepository
from .preparation_service import PreparationService
from .preparation_codecs import load_report, pack_report, load_traces, envelope
from .confirmation_policy import fingerprint, validate_review, formal
from .preparation_workflow import effective_axis
from .calculation_models import VERSION, CalculationBlocked, empty_analysis
from .calculation_inputs import build_inputs
from .calculation_codecs import pack_pairing, load_pairing, pack_verified, load_verified, pack_frame
from .calculation_workflow import dependencies, artifact_current, link_pairing, check_links


class CalculationService(PreparationService):
    def __init__(self, path, *, actor):
        self.repository = CalculationRepository(path, actor)

    @classmethod
    def create_project(cls, path, *, actor, command_id):
        storage.uuid_text(command_id)
        service = cls(path, actor=actor)
        root = service.repository.root
        if root.exists() and any(root.iterdir()):
            raise ValidationError('请新建空目录；旧项目用原版本打开，不自动迁移')
        root.mkdir(parents=True, exist_ok=True)
        with service.repository.lock():
            if any(p.name != '.write.lock' for p in root.iterdir()):
                raise ValidationError('目录已被其他创建操作使用')
            for name in ('intents', 'revisions', 'audit'):
                (root / name).mkdir()
            project = dict(schema_version=SCHEMA_VERSION, project_id=str(uuid4()),
                audit_run_id=str(uuid4()), software_version=VERSION,
                software_identity=software_identity(), created_by=actor.strip())
            storage.write_new_json(root / 'project.json', project)
            service.repository.publish(project=project, command_id=command_id,
                fingerprint=fingerprint({'operation': 'create_project'}), batch_id=None,
                object_id=project['project_id'], started_type='run_started', terminal_type='project_created',
                initial=True, expected_revision=None, build_state=lambda s, d, b: {
                    'batches': {}, 'steps': {k: 'not_implemented' for k in PENDING_STEPS}})
        return service

    @classmethod
    def open_project(cls, path, *, actor):
        service = cls(path, actor=actor)
        service.get_project_view()  # No writes or migration, including on failed inspection.
        return service

    def confirm_mapping(self, *args, **kwargs):
        raise ValidationError('批次3拒绝旧映射确认入口；请使用save_mapping_review逐轴正式核对')

    def _revision(self, view, expected_revision):
        if view.revision_id != expected_revision:
            raise StaleRevisionError('版本已变化，请重新读取后提交')

    def _evidence_current(self, batch):
        prep = batch.get('preparation', {})
        for evidence in prep.get('evidence_records', []):
            path = (storage.relative_file(self.repository.root, batch['source']['path'])
                    if evidence['source_file'] == 'batch_source' else Path(evidence['source_file']))
            if not path.is_file() or storage.file_sha256(path) != evidence['source_sha256']:
                raise CalculationBlocked('来源依据原件已变化或不可读取，不能沿用旧确认')

    def _report(self, batch, state, branch):
        prep = batch.get('preparation', {})
        art = prep.get('artifacts', {}).get('cleaning')
        if not art or art['status'] != 'completed':
            raise CalculationBlocked('请先完成当前清洗')
        report = load_report(art['report'])
        analysis = batch.get('analysis', {})
        sid = analysis.get('current', {}).get('source_confirmation')
        if sid:
            source = analysis['artifacts'][sid]
            if source['status'] != 'invalidated' and artifact_current(state, source):
                report = load_report(source['report'])
        if branch == 'corrected':
            pid = analysis.get('current', {}).get('pairing')
            pair = analysis.get('artifacts', {}).get(pid)
            if not pair or pair['status'] == 'invalidated' or not artifact_current(state, pair):
                raise CalculationBlocked('修正分支需要当前有效且范围兼容的配对对象')
            check_links(pair, load_report(pair['report']))
            for item in load_report(pair['report']).items:
                report.add(item)
        return report

    def _inputs(self, view, batch_id, branch, oid):
        batch = view.state['batches'][batch_id]
        self._evidence_current(batch)
        return build_inputs(view.project_id, batch, view.revision_id, branch, oid,
            dependencies(view.state, [batch_id], with_pairing=branch == 'corrected', with_confirmations=True),
            self._report(batch, view.state, branch))

    def preview_calculation_inputs(self, batch_id, branch='raw', *, expected_revision):
        view, _ = self._batch(batch_id)
        self._revision(view, expected_revision)
        if branch not in ('raw', 'corrected'):
            raise ValidationError('请选择原始或修正分支')
        try:
            inputs = self._inputs(view, batch_id, branch, 'preview')
            return {'ready': not inputs.detection_report.blocking_reasons,
                'reasons': list(inputs.detection_report.blocking_reasons),
                'source': pack_frame(inputs.source_df), 'meq': pack_frame(inputs.df_meq),
                'units': inputs.units_map, 'provenance': list(inputs.provenance),
                # B2: 规范化身份与每列报告基准随预览一并给出，警告不静默。
                'normalized_source': pack_frame(inputs.normalized_df),
                'reporting_bases': dict(inputs.basis_map),
                'basis_warnings': list(inputs.basis_warnings)}
        except CalculationBlocked as exc:
            return {'ready': False, 'reasons': [str(exc)], 'provenance': []}

    def _analysis_command(self, view, bid, operation, payload, builder, *, start, end,
                          command_id, expected_revision, samples, allow_blocked=False):
        storage.uuid_text(command_id)
        fp = fingerprint({'operation': operation, 'payload': payload, 'project_id': view.project_id,
            'batch_id': bid, 'actor': self.repository.actor, 'software': software_identity()})
        path = self.repository.root / 'intents' / (command_id + '.json')
        old = view.state['batches'][bid].get('analysis', {}).get('commands', {}).get(operation)
        if not path.exists():
            self._revision(view, expected_revision)
            if old and old['fingerprint'] == fp:
                artifact = view.state['batches'][bid]['analysis']['artifacts'][old['object_id']]
                if artifact_current(view.state, artifact) and artifact['status'] != 'invalidated':
                    return CommandResult(view.revision_id, old['command_id'], old['object_id'],
                        (old['terminal_event_id'],), reused=True,
                        outcome='blocked' if artifact.get('outcome') == 'blocked' else 'published')
        oid = str(uuid4())
        def build(state, directory, actual):
            artifact = builder(state, oid)
            analysis = state['batches'][actual].setdefault('analysis', empty_analysis())
            if artifact['kind'] == 'cbe':
                for previous in analysis['artifacts'].values():
                    if previous['kind'] == 'cbe' and previous['request'] != artifact['request']:
                        previous['status'] = 'invalidated'
                        previous['invalidation_reason'] = '分支或阈值已变更；旧计算不可继续沿用'
            analysis['artifacts'][oid] = artifact
            analysis['current'][artifact['kind']] = oid
            intent = storage.read_json(path)
            analysis['commands'][operation] = {'fingerprint': fp, 'command_id': command_id,
                'object_id': oid, 'terminal_event_id': intent['terminal_event_id']}
            return state
        return self.repository.publish(project=storage.read_json(self.repository.root/'project.json'),
            command_id=command_id, fingerprint=fp, batch_id=bid, object_id=oid,
            started_type=start, terminal_type=end, expected_revision=expected_revision,
            sample_ids=samples, object_type=operation, build_state=build,
            audit_details={'scope': operation}, allow_cbe_blocked=allow_blocked)

    def run_cbe_verified(self, batch_id, request, *, command_id, expected_revision):
        if not isinstance(request, dict) or set(request) - {'branch', 'thresholds'}:
            raise ValidationError('计算请求字段不符')
        branch = request.get('branch', 'raw')
        if branch not in ('raw', 'corrected'):
            raise ValidationError('分支必须明确')
        thresholds = request.get('thresholds')
        if thresholds is not None:
            if (not isinstance(thresholds, dict) or set(thresholds) != {'pass_limit_pct', 'warn_limit_pct'} or
                any(type(v) not in (float, int) or not math.isfinite(v) for v in thresholds.values()) or
                not 0 <= thresholds['pass_limit_pct'] <= thresholds['warn_limit_pct']):
                raise ValidationError('阈值须为有限且有序的非负百分数')
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            deps = dependencies(view.state, [batch_id], with_pairing=branch == 'corrected', with_confirmations=True)
            def builder(state, oid):
                artifact = {'object_id': oid, 'kind': 'cbe', 'branch': branch, 'dependencies': deps,
                    'request': copy.deepcopy(request), 'value': None, 'reasons': [],
                    'outcome': 'blocked', 'status': 'blocked'}
                try:
                    inputs = self._inputs(view, batch_id, branch, oid)
                    # B2: 一致性验证与 CBE 吃规范化离子 mg/L 身份（基准换算已在
                    # 单位阶段完成并审计）；原始报告值/单位/基准保留在 provenance
                    # 与 source 信封中。NH4 已声明输入时进 CBE（初始约定：
                    # 进 CBE 与分类、不进 TDS 估算），NO2 仍为可选默认不参与。
                    cations = tuple(DEFAULT_CATIONS) + (
                        ('NH4',) if 'NH4' in inputs.df_meq.columns else ())
                    result = compute_cbe_verified(
                        inputs.normalized_df,
                        {ion: 'mg/L' for ion in inputs.units_map}, inputs.df_meq,
                        thresholds, trace_table=inputs.trace_table,
                        detection_report=inputs.detection_report, cations=cations)
                    artifact.update(value=pack_verified(result), outcome='completed', status='completed',
                        provenance=list(inputs.provenance), source=envelope('calculation_source', {
                            'source': pack_frame(inputs.source_df), 'meq': pack_frame(inputs.df_meq),
                            'units': inputs.units_map,
                            'normalized_source': pack_frame(inputs.normalized_df),
                            'normalized_units': {ion: 'mg/L' for ion in inputs.units_map},
                            'reporting_bases': dict(inputs.basis_map),
                            'basis_warnings': list(inputs.basis_warnings)}),
                        report=pack_report(inputs.detection_report))
                except (CalculationBlocked, ConsistencyError) as exc:
                    artifact['reasons'] = [str(exc)]
                    artifact['error_type'] = type(exc).__name__
                return artifact
            return self._analysis_command(view, batch_id, 'cbe', {'request': request, 'dependencies': deps},
                builder, start='cbe_computation_started', end='cbe_computation_completed',
                command_id=command_id, expected_revision=expected_revision,
                samples=batch.get('preparation', {}).get('mapping', {}).get('sample_ids', []), allow_blocked=True)

    def _compatible_pairing(self, view, batch_ids, book):
        represented = {}
        for bid in batch_ids:
            batch = view.state['batches'][bid]
            self._evidence_current(batch)
            prep = batch.get('preparation', {})
            self._structure(batch, prep)
            table = self._traces(prep)
            name = batch['import_parse']['snapshot']['sheet']
            if name in represented or batch['source']['sha256'] != book.sha256:
                raise ValidationError('配对必须是同一原件的不同、唯一工作表批次')
            represented[name] = bid
            layout = detect_layout(book.sheet(name))
            mapping = prep['mapping']
            ions = {k: v['column'] for k, v in layout.ion_positions.items() if 'column' in v}
            chosen = {k: v for k, v in mapping['effective_columns'].items() if k in IONS}
            sample = next((p['column'] for p in layout.sample_positions if 'column' in p), None)
            rows = [r for r in range(layout.data_start_row or 1, (layout.data_end_row or 0)+1)
                    if book.sheet(name).cell(r, sample) and book.sheet(name).cell(r, sample).raw_text.strip()] if sample else []
            if (layout.layout_type != 'horizontal' or layout.needs_confirmation or
                    ions != chosen or mapping['settings']['sample_column'] != sample or
                    mapping['included_rows'] != rows or
                    {t.excel_row for t in table.records} != set(rows)):
                raise ValidationError('应用映射/范围与冻结配对识别不一致；修正分支阻断，不改原表骗过识别')
        if set(represented) != set(book.sheet_names):
            raise ValidationError('配对需逐一登记并核对同一工作簿的全部工作表，不能漏掉配对范围')

    def run_pairing(self, batch_id, request, *, command_id, expected_revision):
        if not isinstance(request, dict) or set(request) != {'peer_batch_ids', 'tolerance'}:
            raise ValidationError('配对需明确关联批次及容差')
        peers, tolerance = request['peer_batch_ids'], request['tolerance']
        if (not isinstance(peers, list) or len(set(peers)) != len(peers) or batch_id in peers or
                type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance < 0):
            raise ValidationError('关联批次或容差不合法')
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            self._revision(view, expected_revision)
            bids = [batch_id, *peers]
            if any(b not in view.state['batches'] for b in bids):
                raise ValidationError('关联批次不存在')
            book = read_workbook(storage.relative_file(self.repository.root, batch['source']['path']))
            self._compatible_pairing(view, bids, book)
            deps = dependencies(view.state, bids)
            fp = fingerprint({'dependencies': deps, 'request': request})
            def build(state, oid):
                report = pair_workbook_sheets(book, tolerance=tolerance)
                context = dict(project_id=view.project_id, batch_id=batch_id, source_sha=book.sha256,
                    generation_id=oid, input_fp=fp)
                links, detection = link_pairing(report, **context)
                return {'object_id': oid, 'kind': 'pairing', 'branch': 'corrected', 'dependencies': deps,
                    'status': 'awaiting_confirmation' if report.unresolved_issues else 'completed',
                    'value': pack_pairing(report), 'report': pack_report(detection), 'links': links,
                    'link_context': context, 'request': copy.deepcopy(request)}
            samples = sorted({s for b in bids for s in view.state['batches'][b]['preparation']['mapping']['sample_ids']})
            return self._analysis_command(view, batch_id, 'pairing', {'request': request, 'dependencies': deps},
                build, start='data_pairing_started', end='data_pairing_completed', command_id=command_id,
                expected_revision=expected_revision, samples=samples)

    def confirm_pairing_issue(self, batch_id, issue_ref, review, *, command_id, expected_revision):
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            self._revision(view, expected_revision)
            analysis = batch.get('analysis', {})
            pair = analysis.get('artifacts', {}).get(analysis.get('current', {}).get('pairing'))
            if not pair or pair['status'] == 'invalidated' or not artifact_current(view.state, pair):
                raise ValidationError('配对已失效或不存在')
            if set(issue_ref) != {'generation_id', 'event_id'} or issue_ref['generation_id'] != pair['link_context']['generation_id']:
                raise ValidationError('配对代次不匹配')
            links = [x for x in pair['links'] if x['event_id'] == issue_ref['event_id']]
            if len(links) != 1:
                raise ValidationError('精确关联缺失或不唯一')
            link = links[0]
            detection = load_report(pair['report'])
            report = check_links(pair, detection)
            issue = next(x for x in report.issues if x.issue_id == link['issue_id'])
            rr = validate_review(review, target=link['key'], decision='confirmed', actor=self.repository.actor)
            if not formal(asdict(rr)) or not rr.evidence_refs:
                raise ValidationError('配对正式确认必须有真实依据，临时推断不能解除问题')
            # Every participating sheet must have its own scoped, current evidence.
            # A reference valid for the selected batch cannot authorize the other side.
            participating = [view.state['batches'][b] for b in pair['dependencies']]
            known_evidence = {e['evidence_id']: (b, e) for b in participating
                              for e in b['preparation']['evidence_records']}
            if len(known_evidence) != sum(len(b['preparation']['evidence_records']) for b in participating):
                raise ValidationError('跨批次依据ID不唯一，不能精确引用')
            if any(ref.get('evidence_id') not in known_evidence for ref in rr.evidence_refs):
                raise ValidationError('依据不属于本次配对范围')
            covered = set()
            for b in participating:
                table = self._traces(b['preparation'])
                selected = [t for t in table.records if t.trace_id in issue.trace_ids]
                relevant = [ref for ref in rr.evidence_refs if known_evidence[ref['evidence_id']][0]['batch_id'] == b['batch_id']]
                sheet_name = b['import_parse']['snapshot']['sheet']
                scoped_cells = [c for c in link['qualified_cells'] if c['sheet'] == sheet_name]
                if selected or scoped_cells or (not link['qualified_cells'] and issue.sheet == sheet_name):
                    if not relevant:
                        raise ValidationError('配对双方来源依据覆盖不完整')
                    scope_traces = selected or list(table.records)
                    self._check_refs(relevant, b['preparation'], b,
                        sorted({t.excel_column for t in scope_traces}), sorted({t.excel_row for t in scope_traces}))
                    covered.add(sheet_name)
            if any(c['sheet'] not in covered for c in link['qualified_cells']) or not covered:
                raise ValidationError('不能限定完整问题范围，保持阻断')
            if issue.issue_id in {c.issue_id for c in report.confirmations}:
                existing = next(c for c in report.confirmations if c.issue_id == issue.issue_id)
                saved = [r for r in pair.get('reviews', []) if r['target_ref'] == rr.target_ref]
                if (existing.confirmed_by != rr.actor or existing.rationale != rr.reason or len(saved) != 1 or
                        saved[0]['input_fingerprint'] != rr.input_fingerprint):
                    raise ValidationError('不得覆盖既有配对确认')
                return CommandResult(view.revision_id, command_id, pair['object_id'], (), reused=True)
            report.confirm(issue.issue_id, confirmed_by=rr.actor, rationale=rr.reason, trace_ids=issue.trace_ids)
            matches = [x for x in detection.items if x.event_id == link['event_id']]
            if len(matches) != 1:
                raise ValidationError('Detection精确项不唯一')
            item = matches[0]
            if not detection.mark_resolved(sheet=item.sheet, sample_id=item.sample_id, ion=item.ion,
                    error_type=item.error_type, confirmed_by=rr.actor, note=rr.reason, event_id=item.event_id):
                raise ValidationError('精确关联解决失败；禁止匿名回退')
            def build(state, oid):
                result = copy.deepcopy(pair)
                result.update(object_id=oid, value=pack_pairing(report), report=pack_report(detection),
                    status='awaiting_confirmation' if report.unresolved_issues else 'completed')
                result.setdefault('reviews', []).append(asdict(rr))
                check_links(result, detection)
                return result
            return self._analysis_command(view, batch_id, 'pairing_confirmation',
                {'event': link['event_id'], 'review': review, 'dependencies': pair['dependencies']}, build,
                start='manual_confirmation_started', end='manual_confirmation_recorded', command_id=command_id,
                expected_revision=expected_revision, samples=[issue.sample_id] if issue.sample_id else
                batch['preparation']['mapping']['sample_ids'])

    def confirm_analysis_issue(self, batch_id, event_id, review, *, command_id, expected_revision):
        with self.repository.lock():
            view, batch = self._batch(batch_id, writable=True)
            self._revision(view, expected_revision)
            self._evidence_current(batch)
            report = self._report(batch, view.state, 'raw')
            matches = [i for i in report.items if i.event_id == event_id and event_id]
            if len(matches) != 1:
                raise ValidationError('来源确认项缺失或不唯一')
            item = matches[0]
            if item.error_type not in ('FORMULA_SOURCE_PENDING', 'FORMULA_DERIVED'):
                raise ValidationError('此问题必须通过对应上游声明/清洗解决，不能通用确认')
            prep = batch['preparation']
            table = self._traces(prep)
            traces = [t for t in table.records if t.trace_id in item.conflicting_trace_ids]
            if not traces or len(traces) != len(set(item.conflicting_trace_ids)) or not prep['source_capabilities']['formulas_available']:
                raise ValidationError('公式来源能力不足或覆盖不完整，保持阻断')
            payload = asdict(item)
            for field in ('resolved', 'confirmed_by', 'resolution_note'):
                payload.pop(field)
            rr = validate_review(review, target={'event_id': event_id, 'issue_sha': fingerprint(payload)},
                decision='confirmed', actor=self.repository.actor)
            if not formal(asdict(rr)) or not rr.evidence_refs:
                raise ValidationError('需真实正式依据，不能临时推断')
            self._check_refs(list(rr.evidence_refs), prep, batch,
                sorted({t.excel_column for t in traces}), sorted({t.excel_row for t in traces}))
            for t in traces:
                declaration = next(d for d in prep['input_declarations'] if d['column_index'] == t.excel_column)
                if effective_axis(declaration, 'source_nature', prep['review_records']) is None:
                    raise ValidationError('来源轴尚未正式确认')
            if item.resolved:
                prior = [a for a in batch.get('analysis', {}).get('artifacts', {}).values()
                         if a['kind'] == 'source_confirmation' and a['event_id'] == event_id
                         and a['status'] != 'invalidated' and artifact_current(view.state, a)]
                if (len(prior) != 1 or prior[0]['review']['actor'] != rr.actor or
                        prior[0]['review']['input_fingerprint'] != rr.input_fingerprint):
                    raise ValidationError('不得覆盖既有来源确认')
                return CommandResult(view.revision_id, command_id, prior[0]['object_id'], (), reused=True)
            if not report.mark_resolved(sheet=item.sheet, sample_id=item.sample_id, ion=item.ion,
                    error_type=item.error_type, confirmed_by=rr.actor, note=rr.reason, event_id=event_id):
                raise ValidationError('精确确认失败')
            deps = dependencies(view.state, [batch_id])
            def build(state, oid):
                return {'object_id': oid, 'kind': 'source_confirmation', 'branch': 'raw',
                    'dependencies': deps, 'status': 'completed', 'report': pack_report(report),
                    'review': asdict(rr), 'event_id': event_id}
            return self._analysis_command(view, batch_id, 'source_confirmation',
                {'event_id': event_id, 'review': review, 'dependencies': deps}, build,
                start='manual_confirmation_started', end='manual_confirmation_recorded', command_id=command_id,
                expected_revision=expected_revision, samples=sorted({t.sample_id for t in traces}))

    def get_analysis_view(self, batch_id):
        view, batch = self._batch(batch_id)
        result = {'project_id': view.project_id, 'batch_id': batch_id, 'revision_id': view.revision_id,
            'writes_allowed': view.writes_allowed, 'blockers': list(view.blockers),
            'analysis': copy.deepcopy(batch.get('analysis', empty_analysis())),
            'version': VERSION, 'future_steps': {'qc': 'not_implemented', 'diagnostics': 'not_implemented'}}
        try:
            result['source_issues'] = [asdict(i) for i in self._report(batch, view.state, 'raw').items]
        except CalculationBlocked:
            result['source_issues'] = []
        result['evidence_options'] = []
        for b in view.state['batches'].values():
            for e in b.get('preparation', {}).get('evidence_records', []):
                result['evidence_options'].append({k: e[k] for k in ('evidence_id', 'source_sha256', 'source_locator')})
        result['result_rows'] = []
        analysis = result['analysis']
        cid = analysis['current'].get('cbe')
        if cid and analysis['artifacts'][cid]['status'] == 'completed':
            frame = load_verified(analysis['artifacts'][cid]['value']).cbe
            result['result_rows'] = [{'sample_id': sample, 'cbe_pct': row['cbe_pct'], 'status': row['status']}
                                     for sample, row in frame.iterrows()]
        return result

    def get_cbe_explanation(self, batch_id, result_object_id, sample_id, *, revision_id):
        view, batch = self._batch(batch_id)
        self._revision(view, revision_id)
        artifact = batch.get('analysis', {}).get('artifacts', {}).get(result_object_id)
        if not artifact or artifact['kind'] != 'cbe' or artifact['status'] != 'completed' or not artifact_current(view.state, artifact):
            raise ValidationError('结果不存在、被阻断或已失效')
        result = load_verified(artifact['value'])
        if sample_id not in result.cbe.index:
            raise ValidationError('样品不属于当前结果')
        explanation = result.explain_with_trace(sample_id, self._traces(batch['preparation']))
        explanation['input_provenance'] = [p for p in artifact['provenance'] if p['sample_id'] == sample_id]
        # B2: 逐离子解释带报告基准审计（原始值取 provenance，不用规范化值冒充原始值）
        audit_by_ion = {p['ion']: p for p in explanation['input_provenance']}
        for item in explanation.get('ions', []):
            audit = audit_by_ion.get(item.get('ion'))
            if audit:
                item.update({
                    'raw_value': audit.get('analysis_value'),
                    'raw_unit': audit.get('source_unit'),
                    'reporting_basis': audit.get('reporting_basis'),
                    'basis_verification_state': audit.get('basis_verification_state'),
                    'normalized_mg_per_l': audit.get('normalized_mg_per_l'),
                    'normalized_meq_per_l': audit.get('normalized_meq_per_l'),
                    'basis_factor_to_ion_mg': audit.get('basis_factor_to_ion_mg'),
                    'basis_conversion_rationale': audit.get('basis_conversion_rationale'),
                    'derived': audit.get('derived', False),
                    'identity': audit.get('identity'),
                    # 批 06 五轴 + 采用值回溯原文（raw_value 为采用值）。
                    'declared_source_nature': audit.get('declared_source_nature'),
                    'source_verification_state': audit.get('source_verification_state'),
                    'authorization': audit.get('authorization'),
                    'independence': audit.get('independence'),
                    'source_label': audit.get('source_label'),
                    'original_raw_text': audit.get('original_raw_text'),
                    'original_value': audit.get('original_value'),
                    'adopted_value': audit.get('adopted_value'),
                    'correction': audit.get('correction'),
                })
        return explanation
