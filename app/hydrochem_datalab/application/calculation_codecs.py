"""Explicit codecs for pairing and verified calculation objects."""
from dataclasses import asdict
import pandas as pd
from formula_pairing import (PairingReport, PairingIssue, PairingConfirmation,
                             DifferenceRow, SheetClassification, FormulaFlag)
from core.consistency import VerifiedCBEResult, ConsistencyReport
from .preparation_codecs import envelope, unpack, construct
from .errors import ValidationError


def pack_frame(frame):
    if not frame.index.is_unique or not frame.columns.is_unique:
        raise ValidationError('矩阵索引和列必须唯一')
    return {'index': list(frame.index), 'columns': list(frame.columns),
            'data': [[value for value in row] for row in frame.itertuples(index=False, name=None)],
            'dtypes': [str(t) for t in frame.dtypes], 'attrs': frame.attrs,
            'index_name': frame.index.name, 'columns_name': frame.columns.name}


def load_frame(data):
    if set(data) != {'index', 'columns', 'data', 'dtypes', 'attrs', 'index_name', 'columns_name'}:
        raise ValidationError('矩阵字段不匹配')
    if len(data['columns']) != len(data['dtypes']) or len(data['data']) != len(data['index']):
        raise ValidationError('矩阵维数不匹配')
    if any(len(row) != len(data['columns']) for row in data['data']):
        raise ValidationError('矩阵行宽不匹配')
    frame = pd.DataFrame(data['data'], index=data['index'], columns=data['columns'])
    if not frame.index.is_unique or not frame.columns.is_unique:
        raise ValidationError('矩阵存在重复索引或列')
    for col, dtype in zip(data['columns'], data['dtypes'], strict=True):
        if dtype not in ('float64', 'int64', 'object', 'str', 'bool'):
            raise ValidationError('未知矩阵dtype')
        frame[col] = frame[col].astype(dtype)
    frame.attrs = data['attrs']
    frame.index.name, frame.columns.name = data['index_name'], data['columns_name']
    return frame


def pack_pairing(report):
    return envelope('pairing_report', asdict(report))


def load_pairing(value):
    d = unpack(value, 'pairing_report')
    if set(d) != {'formula_flags', 'classifications', 'differences', 'issues',
                  'unrecognized_columns', 'tolerance', 'confirmations'}:
        raise ValidationError('配对对象字段不匹配')
    return PairingReport(
        tuple(construct(FormulaFlag, x) for x in d['formula_flags']),
        tuple(construct(SheetClassification, x, ('reasons',)) for x in d['classifications']),
        tuple(construct(DifferenceRow, x) for x in d['differences']),
        tuple(construct(PairingIssue, x, ('cells', 'trace_ids')) for x in d['issues']),
        tuple(d['unrecognized_columns']), d['tolerance'],
        [construct(PairingConfirmation, x, ('trace_ids',)) for x in d['confirmations']])


def pack_verified(result):
    return envelope('verified_cbe', {'cbe': pack_frame(result.cbe),
                                    'verification': asdict(result.verification)})


def load_verified(value):
    d = unpack(value, 'verified_cbe')
    if set(d) != {'cbe', 'verification'}:
        raise ValidationError('计算对象字段不匹配')
    return VerifiedCBEResult(load_frame(d['cbe']),
        construct(ConsistencyReport, d['verification'], ('compared_ions', 'warnings')))
