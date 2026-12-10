"""Stable issue links and conservative dependency invalidation."""
import copy
from dataclasses import asdict
from trace import parse_trace_id
from detection_report import ConfirmationItem, DetectionReport
from .confirmation_policy import fingerprint
from .calculation_models import LinkRecord, CalculationBlocked
from .calculation_codecs import load_pairing
from .errors import ValidationError


def preparation_fingerprint(batch):
    prep = copy.deepcopy(batch.get('preparation', {}))
    prep.pop('commands', None)
    if 'steps' in prep:
        prep['steps'] = {k: v for k, v in prep['steps'].items() if k in ('traces', 'cleaning')}
    return fingerprint({'source': batch['source'], 'parse': batch.get('import_parse'), 'preparation': prep})


def dependencies(state, batch_ids, *, with_pairing=False, with_confirmations=False):
    result = {}
    for bid in sorted(set(batch_ids)):
        if bid not in state['batches']:
            raise CalculationBlocked('依赖批次已不存在')
        b = state['batches'][bid]
        result[bid] = {'preparation': preparation_fingerprint(b)}
        if with_confirmations:
            analysis = b.get('analysis', {})
            sid = analysis.get('current', {}).get('source_confirmation')
            source = analysis.get('artifacts', {}).get(sid)
            result[bid]['source_confirmation'] = fingerprint(source) if source else None
        if with_pairing:
            analysis = b.get('analysis', {})
            pid = analysis.get('current', {}).get('pairing')
            pair = analysis.get('artifacts', {}).get(pid)
            result[bid]['pairing'] = fingerprint(pair) if pair else None
    return result


def artifact_current(state, artifact):
    try:
        return artifact['dependencies'] == dependencies(state, artifact['dependencies'],
            with_pairing=artifact['branch'] == 'corrected' and artifact['kind'] == 'cbe',
            with_confirmations=artifact['kind'] == 'cbe')
    except CalculationBlocked:
        return False


def invalidate_analysis(state):
    for batch in state['batches'].values():
        for artifact in batch.get('analysis', {}).get('artifacts', {}).values():
            if artifact['status'] != 'invalidated' and not artifact_current(state, artifact):
                artifact['status'] = 'invalidated'
                artifact['invalidation_reason'] = '上游输入或确认变化；本批相关计算结果已失效，请明确重算'
    return state


def link_pairing(report, *, project_id, batch_id, source_sha, generation_id, input_fp):
    links, projected, ids = [], DetectionReport(), set()
    for issue in report.issues:
        if issue.issue_id in ids:
            raise ValidationError('配对问题ID重复，不能精确关联')
        ids.add(issue.issue_id)
        if not issue.requires_confirmation:
            continue
        qualified = []
        for tid in issue.trace_ids:
            p = parse_trace_id(tid)
            if p.file_sha256_prefix != source_sha[:12]:
                raise ValidationError('配对问题trace文件不符')
            qualified.append({'source_sha256': source_sha, 'sheet': p.sheet, 'address': p.address})
        for cell in issue.cells:
            if '!' in cell:
                sheet, address = cell.rsplit('!', 1)
            else:
                matches = [x for x in qualified if x['address'] == cell]
                if len(matches) == 1:
                    continue
                # Never qualify both sides of an ambiguous A1 using issue.sheet.
                if len(matches) > 1 or issue.trace_ids:
                    if not matches:
                        raise ValidationError('配对坐标无法唯一限定来源')
                    continue
                if not issue.sheet or '/' in issue.sheet:
                    raise ValidationError('配对坐标来源不明确')
                sheet, address = issue.sheet, cell
            item = {'source_sha256': source_sha, 'sheet': sheet, 'address': address}
            if item not in qualified:
                qualified.append(item)
        key = {'project_id': project_id, 'batch_id': batch_id, 'source_sha256': source_sha,
               'pairing_generation_id': generation_id, 'input_fingerprint': input_fp,
               'issue_id': issue.issue_id, 'issue_payload_fingerprint': fingerprint(
                   {'issue': asdict(issue), 'qualified_cells': qualified})}
        event_id = 'pair:' + fingerprint(key)
        record = asdict(LinkRecord(issue.issue_id, event_id, key, tuple(qualified)))
        record['qualified_cells'] = qualified
        links.append(record)
        projected.add(ConfirmationItem(error_type=issue.code, message=issue.message,
            sheet=issue.sheet, sample_id=issue.sample_id, ion=issue.ion,
            conflicting_cells=issue.cells, conflicting_trace_ids=issue.trace_ids, event_id=event_id))
    return links, projected


def check_links(artifact, report):
    pairing = load_pairing(artifact['value'])
    key = artifact['link_context']
    expected, projection = link_pairing(pairing, **key)
    if artifact['links'] != expected:
        raise ValidationError('配对关联键/证据不匹配')
    if len(report.items) != len(expected):
        raise ValidationError('配对Detection项数量不匹配')
    confirmations = {c.issue_id: c for c in pairing.confirmations}
    if len(confirmations) != len(pairing.confirmations):
        raise ValidationError('配对确认重复')
    if set(confirmations) - {x['issue_id'] for x in expected}:
        raise ValidationError('配对确认不属于当前精确问题')
    for link, item in zip(expected, projection.items, strict=True):
        matches = [r for r in report.items if r.event_id == link['event_id']]
        if len(matches) != 1:
            raise ValidationError('配对Detection关联缺失或多重匹配')
        found = matches[0]
        a, b = asdict(found), asdict(item)
        for field in ('resolved', 'confirmed_by', 'resolution_note'):
            a.pop(field); b.pop(field)
        if a != b or found.resolved != (link['issue_id'] in confirmations):
            raise ValidationError('配对报告与Detection状态不一致')
        if found.resolved:
            c = confirmations[link['issue_id']]
            if found.confirmed_by != c.confirmed_by or found.resolution_note != c.rationale:
                raise ValidationError('配对两侧确认人/依据不同')
    return pairing
