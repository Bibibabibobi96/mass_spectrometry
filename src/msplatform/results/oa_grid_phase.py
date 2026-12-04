"""One typed cases table for recorded accelerator grid-phase comparisons."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Mapping
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

FILENAME = 'accelerator_grid_phase_cases.parquet'
KIND = 'oa_accelerator_grid_phase_cases'
_UNITS = {'name': '1', 'phase_mm': 'mm', 'back_margin_mm': 'mm', 'front_margin_mm': 'mm',
    'particles': '1', 'mean_tof_us': 'us', 'std_tof_ns': 'ns', 'direct_fwhm_tof_ns': 'ns',
    'mass_resolution': '1', 'time_focus_vertex_z_mm': 'mm', 'source_mean_ez_v_per_m': 'V/m',
    'paired_tof_delta_mean_ns_vs_expanded_p0000': 'ns',
    'paired_tof_delta_rms_ns_vs_expanded_p0000': 'ns',
    'paired_tof_delta_max_abs_ns_vs_expanded_p0000': 'ns',
    'source_field_relative_rms_vs_expanded_p0000': '1',
    'accelerator_field_relative_rms_vs_expanded_p0000': '1'}


def _schema():
    return pa.schema([pa.field(name, pa.string() if name == 'name' else
        pa.int64() if name == 'particles' else pa.float64(),
        nullable=name == 'time_focus_vertex_z_mm') for name in _UNITS])


def _validate(table):
    names = table['name'].to_pylist()
    if (table.num_rows != 5 or len(set(names)) != 5 or any(not name for name in names)
            or any(table[name].null_count for name in _UNITS if name != 'time_focus_vertex_z_mm')
            or (table['particles'].to_numpy() <= 0).any()):
        raise ValueError('grid-phase cases require five unique nonempty fixed cohorts')
    for name in _UNITS:
        if name != 'name' and not np.isfinite(table[name].drop_null().to_numpy()).all():
            raise ValueError('grid-phase cases must be finite except unavailable focus vertex')


def write_grid_phase_cases(directory: Path, summary: pd.DataFrame) -> dict:
    if list(summary.columns) != list(_UNITS):
        raise ValueError('grid-phase summary columns differ')
    metadata = {'schema_version': 1, 'kind': KIND, 'units': _UNITS}
    table = pa.Table.from_pandas(summary, schema=_schema().with_metadata(
        {b'msplatform': json.dumps(metadata, sort_keys=True).encode()}), preserve_index=False)
    _validate(table)
    path = directory/FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1,
                kind=KIND, status='complete', rows=5)


def read_grid_phase_cases(directory: Path, reference: Mapping) -> pa.Table:
    if (not isinstance(reference, Mapping) or type(reference.get('schema_version')) is not int
            or reference['schema_version'] != 1 or reference.get('kind') != KIND
            or reference.get('status') != 'complete' or reference.get('path') != FILENAME
            or type(reference.get('rows')) is not int or reference['rows'] != 5):
        raise ValueError('invalid grid-phase cases reference')
    record = dict(reference, path=str(directory/FILENAME))
    with guarded_input_records((record,)) as verify_inputs:
        table = pq.read_table(directory/FILENAME)
        verify_inputs()
        metadata = json.loads((table.schema.metadata or {}).get(b'msplatform', b'{}'))
        if (not table.schema.equals(_schema(), check_metadata=False)
                or not isinstance(metadata, dict) or type(metadata.get('schema_version')) is not int
                or metadata != {'schema_version': 1, 'kind': KIND, 'units': _UNITS}):
            raise ValueError('invalid grid-phase cases schema or units')
        _validate(table)
        return table


def read_report_grid_phase_cases(path: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("case_product")
    if (path.name != "accelerator_grid_phase_metrics.json"
            or report.get("role") != "oa_accelerator_grid_phase_diagnostics"
            or type(report.get("schema_version")) is not int or report["schema_version"] != 2
            or not isinstance(product, dict)):
        raise ValueError("Expected published accelerator grid-phase metrics with its case product")
    return read_grid_phase_cases(path.parent, product)
