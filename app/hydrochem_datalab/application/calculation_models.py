"""Batch 3 values. No authority is granted by a detached UI object."""
from dataclasses import dataclass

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


@dataclass(frozen=True)
class LinkRecord:
    issue_id: str
    event_id: str
    key: dict
    qualified_cells: tuple


def empty_analysis():
    return {'schema': SCHEMA, 'artifacts': {}, 'current': {}, 'commands': {}}
