"""Strict, explicit JSON codecs. No pickle, dynamic classes or NaN literals."""
from dataclasses import fields
import math
from .errors import ValidationError
from . import storage
from core.cleaning import CleaningRecord, CleaningIssue, CleaningResult
from core.duplicate_utils import DuplicateEventResolution
from detection_report import ConfirmationItem, DetectionReport
from trace import CellTrace, DuplicateSampleError, TraceTable

def encode(value):
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if math.isfinite(value):
            return value
        return {'$number': 'nan' if math.isnan(value) else 'inf' if value > 0 else '-inf'}
    if isinstance(value, (tuple, list)):
        return [encode(v) for v in value]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: encode(v) for k, v in value.items()}
    raise ValidationError('快照包含不支持的数据类型')

def decode(value):
    if isinstance(value, list):
        return [decode(v) for v in value]
    if isinstance(value, dict):
        if '$number' in value:
            if set(value) != {'$number'} or value['$number'] not in ('nan', 'inf', '-inf'):
                raise ValidationError('非法非有限数标记')
            return float(value['$number'])
        return {k: decode(v) for k, v in value.items()}
    if type(value) is float and not math.isfinite(value):
        raise ValidationError('JSON不允许NaN字面量')
    return value

def envelope(kind, payload):
    payload = encode(payload)
    return {'schema': 1, 'kind': kind, 'payload': payload,
            'sha256': storage.digest_bytes(storage.canonical_bytes(payload))}

def unpack(value, kind):
    if (not isinstance(value, dict) or set(value) != {'schema', 'kind', 'payload', 'sha256'}
            or value['schema'] != 1 or value['kind'] != kind
            or storage.digest_bytes(storage.canonical_bytes(value['payload'])) != value['sha256']):
        raise ValidationError('对象schema/类型/摘要不匹配')
    return decode(value['payload'])

def construct(cls, data, tuple_fields=()):
    if not isinstance(data, dict) or set(data) != {f.name for f in fields(cls)}:
        raise ValidationError('对象缺少字段或含未知字段')
    return cls(**{k: tuple(v) if k in tuple_fields else v for k,v in data.items()})

def pack_traces(table):
    return envelope('trace_table', {'records': [r.__dict__ for r in table.records],
        'duplicates': [{k: d.__dict__[k] for k in ('sheet','sample_id','ion','conflicting_cells','conflicting_trace_ids')}
                       for d in table.duplicates],
        'resolutions': [r.__dict__ for r in table.resolutions], 'file_sha256': table.file_sha256})

def load_traces(value):
    d = unpack(value, 'trace_table')
    if set(d) != {'records','duplicates','resolutions','file_sha256'}:
        raise ValidationError('追溯对象含未知字段')
    duplicates = []
    for item in d['duplicates']:
        if set(item) != {'sheet','sample_id','ion','conflicting_cells','conflicting_trace_ids'}:
            raise ValidationError('重复事件字段不匹配')
        duplicates.append(DuplicateSampleError(**item))
    return TraceTable(tuple(construct(CellTrace, r) for r in d['records']), tuple(duplicates),
        tuple(construct(DuplicateEventResolution, r) for r in d['resolutions']), d['file_sha256'])

def pack_cleaning(result):
    if not isinstance(result, CleaningResult):
        raise ValidationError('禁止序列化内部基础扫描对象')
    return envelope('cleaning_result', {'records': [r.__dict__ for r in result.records],
        'issues': [r.__dict__ for r in result.issues], 'units': result.units,
        'bdl_method': result.bdl_method, 'batch_id': result.batch_id,
        'combined_columns': result.combined_columns})

def load_cleaning(value):
    d = unpack(value, 'cleaning_result')
    if set(d) != {'records','issues','units','bdl_method','batch_id','combined_columns'}:
        raise ValidationError('清洗对象含未知字段')
    return CleaningResult(tuple(construct(CleaningRecord,r) for r in d['records']),
        tuple(construct(CleaningIssue,r,('related_trace_ids',)) for r in d['issues']),
        d['units'], d['bdl_method'], d['batch_id'], tuple(d['combined_columns']))

def pack_report(report):
    return envelope('detection_report', [r.__dict__ for r in report.items])

def load_report(value):
    return DetectionReport([construct(ConfirmationItem,r,('conflicting_cells','conflicting_trace_ids'))
                            for r in unpack(value,'detection_report')])
