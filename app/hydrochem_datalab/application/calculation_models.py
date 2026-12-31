"""Batch 3 values. No authority is granted by a detached UI object."""
from dataclasses import dataclass, field

VERSION = 'stage4-batch3-calculation-0.1.0'
SCHEMA = 1


class CalculationBlocked(ValueError):
    """A valid command was refused by a scientific/input gate."""


@dataclass(frozen=True)
class CalculationInputs:
    project_id: str
    batch_id: str
    object_id: str
    revision_id: str
    branch: str
    dependencies: dict
    source_df: object
    units_map: dict
    df_meq: object
    trace_table: object
    detection_report: object
    provenance: tuple
    # B2: normalized_df 是与 CBE/QC/图件/SI/论文清单共用的规范化输入身份
    # （离子基准 mg/L）；source_df/units_map 保留原始报告值与单位，
    # basis_map 记录每列报告基准，basis_warnings 记录低置信度默认身份。
    normalized_df: object = None
    basis_map: dict = field(default_factory=dict)
    basis_warnings: tuple = ()


@dataclass(frozen=True)
class LinkRecord:
    issue_id: str
    event_id: str
    key: dict
    qualified_cells: tuple


def empty_analysis():
    return {'schema': SCHEMA, 'artifacts': {}, 'current': {}, 'commands': {}}
