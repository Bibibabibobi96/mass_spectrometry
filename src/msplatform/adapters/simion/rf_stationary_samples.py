"""SIMION stationary sample transport; scientific voltage cases are admitted by the caller."""
from __future__ import annotations
from pathlib import Path
from typing import Any,Mapping,Sequence
from msplatform.contracts import rf_stationary_samples as sample_contract
from msplatform.execution.run_paths import project_run_path

def sample_stationary_cases(session: Any, *, controller_record: Mapping[str, Any], sampler: Mapping[str, Any], points: Mapping[str, Any], authority: Mapping[str, Any], origin_mm: Sequence[float], cell_mm: Sequence[float], electrode_ids_by_group: Mapping[str, Sequence[int]], voltage_vectors: Mapping[str, Mapping[str, float]], limits: Mapping[str, Any]) -> dict[str, Path]:
    """Sample the two admitted voltage vectors with the existing no-save Lua operation."""
    case_outputs = {}
    for field_case in sample_contract.FIELD_CASES:
        output = session.native_work_directory() / f'stationary_field_samples__{field_case}.csv'
        voltages = []
        for group, ids in electrode_ids_by_group.items():
            value = voltage_vectors[field_case][group]
            voltages.extend((f'{electrode_id}={value:.17g}' for electrode_id in sorted(ids)))
        arguments = ['--nogui', '--noprompt', 'lua', project_run_path(sampler['path'], session.artifact_run_dir, session.run_dir), controller_record['path'], project_run_path(points['path'], session.artifact_run_dir, session.run_dir), project_run_path(output, session.artifact_run_dir, session.run_dir), field_case, ','.join((format(value, '.17g') for value in origin_mm)), ','.join((format(value, '.17g') for value in cell_mm)), *voltages]
        session.run_process('sample_' + field_case, executable=session.context.tools['simion'], arguments=arguments, role='SIMION', stage='inspect', limits=limits, immutable_input_records=[controller_record, sampler, points, authority], run_in_native_work=True)
        if not session.writers_stopped:
            raise ValueError("SIMION stationary sample writer has not stopped")
        case_outputs[field_case] = output
    return case_outputs
