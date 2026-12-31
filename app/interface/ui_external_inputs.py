"""External adoption is durable user provenance, never scientific approval.

UI-only orchestration of the existing atomic save_mapping_review command.
No replacement values, formula evaluation, new backend state or gate changes.
"""
import copy
from uuid import uuid4

from application.calculation_reference_view import ReferenceCalculationService
from application.confirmation_policy import fingerprint
from application.errors import ValidationError
from application.bulk_preparation import mapping_body

KIND = 'external_processed_input_adoption_v1'
LABEL = '外部处理结果已登记；修正依据未核实'


def external_metadata(evidence):
    locator = evidence.get('source_locator', {})
    if not isinstance(locator, dict):
        return None
    value = locator.get('external_input_declaration')
    if (isinstance(value, dict) and value.get('kind') == KIND
            and value.get('correction_verification') == 'not_independently_verified'):
        return value
    return None


def scope_for(prep, columns, project_id, batch_id):
    declarations = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
    if (not isinstance(columns, list) or not columns or any(type(c) is not int for c in columns)
            or len(set(columns)) != len(columns) or not set(columns) <= declarations.keys()):
        raise ValidationError('请选择当前映射中的实际输入列，适用列不能重复')
    selected = [declarations[c] for c in sorted(columns)]
    first = selected[0]
    return {'project_id': project_id, 'batch_id': batch_id,
            'source_sha256': first['source_file_sha256'], 'sheet': first['sheet'],
            'parse_fingerprint': first['parse_fingerprint'],
            'columns': sorted(columns), 'rows': list(prep['mapping']['included_rows']),
            # B2: 授权范围绑定报告基准，基准变更使旧授权失效、不沿用。
            'targets': [{'column': d['column_index'], 'metric': d['metric_selection'],
                         'unit': d['effective']['unit'],
                         'reporting_basis': d['effective'].get('reporting_basis'),
                         'row_scope': d['row_scope']} for d in selected]}


def current_registrations(prep, project_id, batch_id):
    """An old evidence record remains history; it is current only at exact scope."""
    result = []
    by_column = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
    reviews = {r['review_id']: r for r in prep['review_records']}
    for evidence in prep['evidence_records']:
        metadata = external_metadata(evidence)
        if not metadata:
            continue
        scope = metadata.get('scope', {})
        try:
            if scope_for(prep, scope.get('columns'), project_id, batch_id) != scope:
                continue
        except ValidationError:
            continue
        columns = []
        for column in scope['columns']:
            d = by_column[column]
            rr = reviews.get(d['axis_reviews'].get('source_nature'), {})
            if (rr.get('review_state') == 'provisional' and rr.get('decision') == 'unverified'
                    and rr.get('target_ref', {}).get('source_file_sha256') == scope['source_sha256']
                    and any(ref.get('evidence_id') == evidence['evidence_id'] for ref in rr.get('evidence_refs', []))):
                columns.append(column)
        if columns:
            result.append({'evidence': evidence, 'metadata': metadata, 'columns': columns})
    return result


def registered_columns(prep, project_id, batch_id):
    return {c for record in current_registrations(prep, project_id, batch_id) for c in record['columns']}


def adoption_payload(prep, batch, *, project_id, batch_id, columns, provider, note, actor):
    if not isinstance(provider, str) or not provider.strip():
        raise ValidationError('请填写数据提供者；可以写师姐，不要求解释未知修正系数')
    if not isinstance(note, str) or len(note.strip()) < 5:
        raise ValidationError('请保留采用版本与依据未核实的说明')
    scope = scope_for(prep, columns, project_id, batch_id)
    if scope['source_sha256'] != batch['source']['sha256']:
        raise ValidationError('当前声明与导入原件SHA不一致')
    declarations = {d['column_index']: d for d in prep['input_declarations'] if d['column_role'] == 'input'}
    if any(declarations[c]['effective']['source_nature'] is not None for c in columns):
        raise ValidationError('本入口只登记来源待核实列，不能覆盖已有正式来源确认')
    registration = {'kind': KIND, 'schema_version': 1, 'provider': provider.strip(),
        'provider_information_basis': 'user_statement',
        'adoption_state': 'user_adopted', 'source_classification': 'externally_processed',
        'correction_verification': 'not_independently_verified',
        'formal_calculation_authorized': False, 'user_note': note.strip(),
        'declared_by': actor, 'scope': scope}
    signature = fingerprint(registration)
    for current in current_registrations(prep, project_id, batch_id):
        if (current['metadata'].get('registration_fingerprint') == signature
                and set(current['columns']) == set(columns)):
            return None
    snapshot = batch['import_parse']['snapshot']
    if snapshot['file_sha256'] != scope['source_sha256'] or snapshot['sheet'] != scope['sheet']:
        raise ValidationError('来源快照身份不一致')
    # These are actual workbook contents. User provenance is separately tagged
    # as a user statement, not invented as a laboratory quotation.
    excerpts = []
    for row in scope['rows']:
        for column in scope['columns']:
            cell = snapshot['cells'][row - 1][column - 1]
            excerpts.append(cell['address'] + ': ' + str(cell['formula'] if cell.get('formula') is not None else cell.get('raw_text', '')))
    registration['registration_fingerprint'] = signature
    evidence = {'evidence_id': str(uuid4()), 'evidence_kind': 'data_dictionary',
        'source_file': 'batch_source', 'source_sha256': scope['source_sha256'],
        'applies_to': {k: copy.deepcopy(scope[k]) for k in ('source_sha256','sheet','columns','rows')},
        'original_excerpt': '\n'.join(excerpts),
        'source_locator': {'description': '用户来源登记；原文摘录为本次适用原格，不是实验室修正说明',
                           'external_input_declaration': registration}}
    ref = {k: copy.deepcopy(evidence[k]) for k in ('evidence_id','source_sha256','source_locator')}
    body = mapping_body(prep['mapping'])
    body.update(evidence_records=[evidence], declarations={}, reviews=[])
    for column in columns:
        body['declarations'][str(column)] = {'source_nature_selection': 'unverified'}
        body['reviews'].append({'target': {'axis': 'source_nature', 'column': column},
            'review_state': 'provisional', 'basis_type': 'user_formal_review',
            'reason': '用户登记采用' + provider.strip() + '提供的外部处理版本；修正依据未独立核实；'
                      '本记录不确认原始实测、不确认整列派生有效性、不解除正式计算门禁。用户说明：' + note.strip(),
            'evidence_refs': [copy.deepcopy(ref)]})
    return body


class ExternalInputService(ReferenceCalculationService):
    """Only add rejection checks; persistence and every calculation are inherited."""

    def _reject_unverified_scientific_refs(self, batch_id, reviews, submitted=()):
        data = self.get_preparation_view(batch_id)
        evidence = {e['evidence_id']: e for e in [*data['preparation']['evidence_records'], *submitted]}
        for review in reviews:
            if review.get('review_state') != 'user_confirmed':
                continue
            if any(external_metadata(evidence.get(ref.get('evidence_id'), {}))
                   for ref in review.get('evidence_refs', [])):
                raise ValidationError('外部版本采用登记不是已核实的修正依据，不能用来解除正式来源或公式门禁')

    def save_mapping_review(self, batch_id, review, *, command_id, expected_revision):
        if isinstance(review, dict):
            data = self.get_preparation_view(batch_id)
            project_id = self.get_project_view().project_id
            adopted = registered_columns(data['preparation'], project_id, batch_id)
            declarations = review.get('declarations', {})
            for item in review.get('reviews', []):
                target = item.get('target', {})
                column = target.get('column')
                if (target.get('axis') == 'source_nature' and column in adopted
                        and item.get('review_state') == 'user_confirmed'
                        and declarations.get(str(column), {}).get('source_nature_selection') == 'measured'):
                    raise ValidationError('该列已登记为外部处理结果，不能改标原始实测；只有独立核实来源后才能提交相应正式确认')
            self._reject_unverified_scientific_refs(batch_id, review.get('reviews', []), review.get('evidence_records', []))
        return super().save_mapping_review(batch_id, review, command_id=command_id, expected_revision=expected_revision)

    def confirm_analysis_issue(self, batch_id, event_id, review, *, command_id, expected_revision):
        self._reject_unverified_scientific_refs(batch_id, [review])
        return super().confirm_analysis_issue(batch_id, event_id, review, command_id=command_id, expected_revision=expected_revision)
