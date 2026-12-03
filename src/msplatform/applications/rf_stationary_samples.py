"""Offline RF sample validation/comparison using the same typed result contracts."""
from __future__ import annotations
from pathlib import Path
from msplatform.components.rf_multipole import stationary_field_sampling as sampling
from msplatform.contracts import rf_stationary_samples as sample_contract
from msplatform.results import rf_stationary_samples as sample_results
from msplatform.io.strict_json import load_json_object
from msplatform.execution.recorded_file_removal import write_json_atomic


def validate_samples(input_path:Path, *, authority_path:Path|None=None)->dict:
    """Cold-read exactly two field cases and optionally bind every authorized point."""
    records=sample_results.load_stationary_field_output_csv(input_path)
    if authority_path is not None:
        sample_contract._validate_stationary_records_authority(load_json_object(authority_path),records)
    return dict(schema_version=1,role='multipole_stationary_field_sample_validation',status='PASS',
        field_cases=list(sample_contract.FIELD_CASES),point_count=len({row.sample_id for row in records}),row_count=len(records))


def write_validation(authority_path:Path,samples_path:Path,output_path:Path)->Path:
    """Publish the sole typed sample table after complete native authority checks."""
    table = output_path.parent/'stationary_field_samples.parquet'
    index = sample_results.write_stationary_field_product({None:samples_path},load_json_object(authority_path),table)
    write_json_atomic(output_path,index)
    return table


def compare_samples(reference: Path, candidate: Path, *, comparison_authority: Path | None=None) -> dict:
    if comparison_authority is None:
        return sampling.compare_stationary_field_outputs(sample_results.load_stationary_field_output_csv(reference), sample_results.load_stationary_field_output_csv(candidate))
    import pandas as pd
    from types import SimpleNamespace
    from msplatform.analysis.field_comparison import compare_static_field_samples, validate_static_comparison_authority
    from msplatform.contracts.rigid_transform import RigidTransform
    from msplatform.io.strict_json import load_json_object
    authority = load_json_object(comparison_authority)
    if set(authority) != {'schema_version', 'role', 'coordinate_tolerance_mm', *sample_contract.FIELD_CASES}:
        raise sample_contract.StationaryFieldContractError('multipole comparison authority fields differ')
    if type(authority['schema_version']) is not int or authority['schema_version'] != 1 or authority['role'] != 'multipole_static_field_comparison_authority':
        raise sample_contract.StationaryFieldContractError('multipole comparison authority version or role differs')
    for field_case in sample_contract.FIELD_CASES:
        case = authority[field_case]
        validate_static_comparison_authority(dict(schema_version=authority['schema_version'], role='static_field_comparison_authority', coordinate_tolerance_mm=authority['coordinate_tolerance_mm'], **case))

    def read_table(path):
        if path.suffix.lower() in {'.json','.parquet'}:
            return pd.DataFrame.from_records(sample_results.load_stationary_field_output_rows(path), columns=sample_contract.FIELD_OUTPUT_COLUMNS)
        return pd.read_csv(path, float_precision='round_trip', keep_default_na=False, dtype={'sample_id': str, 'region': str, 'field_case': str})
    tables = [read_table(path) for path in (reference, candidate)]
    for table in tables:
        identities = [SimpleNamespace(sample_id=row['sample_id'], region=row['region'], field_case=row['field_case'], x_mm=float(row['x_mm']), y_mm=float(row['y_mm']), z_mm=float(row['z_mm'])) for row in table.to_dict('records')]
        sample_contract._validate_paired_field_cases(identities)
    generic = {}
    for field_case in sample_contract.FIELD_CASES:
        frames = []
        for label, table in zip(('reference', 'candidate'), tables, strict=True):
            frame = table[table['field_case'] == field_case].copy().rename(columns={'sample_id': 'point_id'})
            states = authority[field_case][label]['status_by_point_id']
            frame['status'] = [states[str(point)] for point in frame['point_id']]
            frames.append(frame)
        values = authority[field_case]
        generic[field_case] = compare_static_field_samples(*frames, reference_metadata=values['reference']['metadata'], candidate_metadata=values['candidate']['metadata'], reference_transform=RigidTransform.from_contract(values['reference']['transform']), candidate_transform=RigidTransform.from_contract(values['candidate']['transform']), coordinate_tolerance_mm=authority['coordinate_tolerance_mm'])
    return dict(schema_version=1, role='multipole_static_field_comparison', status='DESCRIPTIVE_ONLY', field_cases=generic)
