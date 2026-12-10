"""Strict codecs before calling the frozen permissive from_dict methods."""
from dataclasses import fields
from application.errors import ValidationError
from application.preparation_codecs import envelope, unpack
from core.quality_control import QualityReport, QualityFinding
from core.diagnostics import DiagnosticReport, DiagnosticFinding


def exact(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValidationError(name + '字段缺失或存在未知字段')


def pack_quality(report):
    return envelope('quality_report', report.to_dict())


def load_quality(value):
    data = unpack(value, 'quality_report')
    exact(data, [f.name for f in fields(QualityReport)], 'QC报告')
    seen = set()
    if not isinstance(data['findings'], list):
        raise ValidationError('QC findings必须为列表')
    for finding in data['findings']:
        exact(finding, [f.name for f in fields(QualityFinding)], 'QC finding')
        if (finding['finding_id'] in seen or finding['run_id'] != data['run_id'] or
                finding['status'] not in ('detected', 'not_assessable', 'recorded', 'confirmed', 'unresolved') or
                finding['severity'] not in ('error', 'warning', 'info', 'not_assessable')):
            raise ValidationError('QC finding身份或枚举非法')
        seen.add(finding['finding_id'])
    return QualityReport.from_dict(data)


def pack_diagnostics(report):
    return envelope('diagnostic_report', report.to_dict())


def load_diagnostics(value):
    data = unpack(value, 'diagnostic_report')
    exact(data, [f.name for f in fields(DiagnosticReport)], '诊断报告')
    seen = set()
    for finding in data['findings']:
        exact(finding, [f.name for f in fields(DiagnosticFinding)], '诊断finding')
        if finding['diagnostic_id'] in seen or not finding['source_finding_ids']:
            raise ValidationError('诊断ID重复或缺少QC关联')
        seen.add(finding['diagnostic_id'])
    return DiagnosticReport.from_dict(data)
