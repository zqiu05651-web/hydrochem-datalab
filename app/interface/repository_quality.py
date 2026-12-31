"""Extend every publication/inspection path without altering frozen publishers."""
import copy
from application.repository_calculation import CalculationRepository
from application.calculation_workflow import invalidate_analysis
from application.errors import ValidationError
from application.preparation_codecs import unpack
from application.models import ProjectView
from quality_models import empty_quality
from quality_codecs import exact, load_quality, load_diagnostics
from quality_dependencies import invalidate_quality


class QualityRepository(CalculationRepository):
    def _validate_state(self, manifest, events, end):
        super()._validate_state(manifest, events, end)
        self.validate_quality(manifest['state'], manifest['project_id'], events=events)

    @staticmethod
    def validate_quality(state, project_id, *, events=None, previous=None):
        # Local import of a module-level function: never construct a service.
        from quality_service import validate_evidence_state
        for bid, batch in state['batches'].items():
            if 'quality' not in batch:
                validate_evidence_state(state, project_id, bid, empty_quality(), previous=previous)
                continue
            q = batch['quality']
            exact(q, empty_quality(), 'quality命名空间')
            if type(q['schema']) is not int or q['schema'] != 1:
                raise ValidationError('未知quality schema')
            for key in ('profiles', 'artifacts', 'current', 'commands', 'evidence_verifications'):
                if not isinstance(q[key], dict):
                    raise ValidationError('非法quality集合')
            if q['profile_id'] is not None and q['profile_id'] not in q['profiles']:
                raise ValidationError('quality profile指针不存在')
            previous_profiles = {}
            if previous is not None:
                previous_profiles = previous['batches'].get(bid, {}).get(
                    'quality', {}).get('profiles', {})
            for pid, profile in q['profiles'].items():
                from quality_service import validate_profile
                # 批 07：新存/改动的配置严格核对参考格行绑定；历史已存
                # 配置（批 07 前可能含跨样品引用）只读加载不砖化项目，
                # 其错配由只读审计定位、运行 QC 时拒绝采用。
                is_new = previous is not None and (
                    pid not in previous_profiles
                    or previous_profiles[pid].get('value') != profile['value'])
                validate_profile(profile['value'], batch, project_id=project_id,
                                 batch_id=bid, strict_binding=is_new)
                exact(profile, ('profile_id', 'value', 'sha256'), 'profile版本')
                from application.confirmation_policy import fingerprint
                if pid != profile['profile_id'] or profile['sha256'] != fingerprint(profile['value']):
                    raise ValidationError('profile摘要/身份不符')
            for oid, a in q['artifacts'].items():
                common = {'object_id', 'kind', 'project_id', 'batch_id', 'status', 'dependencies',
                          'identity', 'value', 'context', 'request', 'read_revision_id', 'invalidation_reason'}
                if a.get('kind') == 'diagnostics':
                    common |= {'source_quality_object_id', 'source_quality_run_id', 'source_quality_payload_sha'}
                if 'binding' in a:  # 批 07 新增；历史对象无此字段仍可读
                    common.add('binding')
                exact(a, common, 'quality对象')
                binding = a.get('binding')
                if binding is not None:
                    if (not isinstance(binding, dict)
                            or binding.get('project_id') != project_id
                            or binding.get('batch_id') != bid
                            or binding.get('branch') != a['request'].get('branch')
                            or binding.get('dependencies') != a['dependencies']):
                        raise ValidationError('quality对象绑定与项目/批次/分支/依赖不一致')
                    if a['kind'] == 'quality' and binding.get('quality_object_id') != oid:
                        raise ValidationError('QC对象绑定编号不一致')
                    if a['kind'] == 'diagnostics' and (
                            binding.get('source_quality_object_id') != a['source_quality_object_id']
                            or binding.get('source_quality_run_id') != a['source_quality_run_id']
                            or binding.get('source_quality_payload_sha') != a['source_quality_payload_sha']):
                        raise ValidationError('诊断对象绑定源QC不一致')
                if (a['object_id'] != oid or a['project_id'] != project_id or a['batch_id'] != bid or
                        a['status'] not in ('completed', 'invalidated') or len(a['dependencies']) != 64):
                    raise ValidationError('quality对象身份/状态不符')
                exact(a['identity'], ('extension_identity', 'policy_fingerprint'), '扩展身份')
                if any(not isinstance(v, str) or len(v) != 64 for v in a['identity'].values()):
                    raise ValidationError('扩展身份摘要不符')
                context = unpack(a['context'], 'qc_input_context')
                if context['project_id'] != project_id or context['batch_id'] != bid:
                    raise ValidationError('QC上下文跨项目或跨批次')
                if a['kind'] == 'quality':
                    report = load_quality(a['value'])
                    if report.input_file_sha256 != context['source_sha256']:
                        raise ValidationError('QC报告来源不符')
                elif a['kind'] == 'diagnostics':
                    report = load_diagnostics(a['value'])
                    source = q['artifacts'].get(a['source_quality_object_id'])
                    if (not source or source['kind'] != 'quality' or
                            source['value']['sha256'] != a['source_quality_payload_sha']):
                        raise ValidationError('诊断源QC不存在或摘要不符')
                    source_report = load_quality(source['value'])
                    if (report.source_quality_run_id != source_report.run_id or
                            a['source_quality_run_id'] != source_report.run_id or
                            report.input_file_sha256 != source_report.input_file_sha256):
                        raise ValidationError('诊断源run/来源不符')
                    ids = {f.finding_id for f in source_report.findings}
                    if any(not set(f.source_finding_ids) <= ids for f in report.findings):
                        raise ValidationError('诊断finding关联不存在')
                else:
                    raise ValidationError('未知quality对象kind')
            if set(q['current']) - {'quality', 'diagnostics'}:
                raise ValidationError('未知quality当前指针')
            for kind, oid in q['current'].items():
                if oid not in q['artifacts'] or q['artifacts'][oid]['kind'] != kind:
                    raise ValidationError('quality当前指针悬空或kind不符')
            for cmd, record in q['commands'].items():
                exact(record, ('command_id', 'fingerprint', 'object_id', 'terminal_event_id', 'operation'), 'quality命令')
                if cmd != record['command_id']:
                    raise ValidationError('quality命令身份不符')
                if events is not None:
                    event = events.get(record['terminal_event_id'])
                    if (not event or event.project_id != project_id or event.batch_id != bid or
                            event.object_id != record['object_id'] or event.status != 'success'):
                        raise ValidationError('quality命令审计不符')
                    expected_types = {'quality':'quality_control_completed','diagnostics':'diagnostics_completed',
                        'qc_configuration':'manual_confirmation_recorded','evidence_verification':'manual_confirmation_recorded'}
                    if event.event_type != expected_types.get(record['operation']):
                        raise ValidationError('quality命令事件类型不符')
                    if record['object_id'] in q['artifacts']:
                        a = q['artifacts'][record['object_id']]
                        report = load_quality(a['value']) if a['kind'] == 'quality' else load_diagnostics(a['value'])
                        if event.details.get('report_run_id') != report.run_id:
                            raise ValidationError('quality审计run_id不符')
                    elif record['operation'] == 'qc_configuration':
                        profile = q['profiles'].get(record['object_id'])
                        if not profile:
                            raise ValidationError('配置命令没有对应profile版本')
                    elif record['operation'] == 'evidence_verification':
                        if not any(r['command_id'] == cmd and r['terminal_event_id'] == event.event_id
                                   for r in q['evidence_verifications'].values()):
                            raise ValidationError('核实命令没有对应目标核实记录')
            validate_evidence_state(state, project_id, bid, q, previous=previous)

    def inspect(self):
        view = super().inspect()
        if view.state is None:
            return view
        try:
            state = invalidate_quality(copy.deepcopy(view.state))
        except Exception as exc:
            return ProjectView(view.path, view.project_id, view.revision_id, False,
                               (*view.blockers, 'QC证据校验失败：' + str(exc)), None)
        return ProjectView(view.path, view.project_id, view.revision_id, view.writes_allowed, view.blockers, state)

    def publish(self, **kwargs):
        project = kwargs['project']
        previous = None if kwargs.get('initial') else self.require_writable().state
        original_builder = kwargs['build_state']
        original_audit = kwargs.get('audit_candidate')

        def build(state, directory, bid):
            candidate = original_builder(state, directory, bid)
            candidate = invalidate_analysis(candidate)
            # Match the parent's parse-change preparation invalidation before
            # calculating QC dependencies; parent repeats it idempotently.
            if previous:
                from application.preparation_workflow import invalidate
                for key, batch in candidate['batches'].items():
                    old = previous['batches'].get(key)
                    if (old and old.get('import_parse', {}).get('fingerprint') != batch.get('import_parse', {}).get('fingerprint')
                            and batch.get('preparation')):
                        invalidate(batch['preparation'], '上游工作表/解析变更', traces=True)
                        batch['preparation']['mapping_valid'] = False
            invalidate_quality(candidate)
            self.validate_quality(candidate, project['project_id'], previous=previous)
            return candidate

        def audit(adapter, state, bid):
            # The parent's manifest already exists here; do not mutate it.
            self.validate_quality(state, project['project_id'], previous=previous)
            if invalidate_quality(copy.deepcopy(state)) != state:
                raise ValidationError('最终候选QC依赖尚未正确失效')
            return original_audit(adapter, state, bid) if original_audit else ()

        return super().publish(**{**kwargs, 'build_state': build, 'audit_candidate': audit})
