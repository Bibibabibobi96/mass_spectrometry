"""Publish diagnostics of recorded RF tracks through the supplied ArtifactStore."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from msplatform.analysis.particles.rf_phase_differences import analyze_phase_tracks
from msplatform.io.manifest_records import file_record
from msplatform.results.rf_phase_tracks import read_diagnostic_design, read_tracks
from msplatform.visualization.rf_phase_differences import plot_phase_differences


def diagnose_phase(request, *, artifact_store, budget_bytes: int) -> dict:
    """Use recorded coordinates/clocks as supplied, without a new solver run."""
    from msplatform.execution.owner import publish_recorded_analysis
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    from msplatform.analysis.particles import rf_phase_differences as science
    from msplatform.results import rf_phase_tracks as records
    from msplatform.visualization import rf_phase_differences as figures
    from msplatform.inputs import rf_phase_diagnostics as author

    if type(request) is not RFPhaseDiagnosticsRequest:
        raise TypeError('expected RFPhaseDiagnosticsRequest')
    inputs = {name: getattr(request, field) for name, field in (
        ('comsol_trajectory', 'comsol_trajectory'), ('simion_trajectory', 'simion_trajectory'),
        ('resolved', 'resolved_design'), ('interface', 'interface'))}
    code = [file_record(Path(module.__file__).resolve(strict=True), 'required_evidence')
            for module in (sys.modules[__name__], science, records, figures, author)]
    (summary_name, figure_name), run_id, published = publish_recorded_analysis(
        artifact_store, budget_bytes=budget_bytes,
        request=dict(schema_version=1, role='rf_phase_diagnostics_request', inputs=inputs, code=code,
                     output_label=request.output_label, solver_execution='none'),
        build=lambda work: _write_phase_outputs(inputs, work, request.output_label))
    return dict(status='succeeded', store_run_id=run_id, store_run_path=str(published),
                summary_record=file_record(published/summary_name), figure_record=file_record(published/figure_name))


def _write_phase_outputs(inputs, output: Path, label: str) -> tuple[str, str]:
    resolved, contract = read_diagnostic_design(inputs['resolved'], inputs['interface'])
    analysis = analyze_phase_tracks(read_tracks(inputs['comsol_trajectory']),
        read_tracks(inputs['simion_trajectory']), resolved, contract)
    summary = analysis['summary']
    summary['analysis_metadata'].update(
        inputs={name: inputs[name] for name in ('comsol_trajectory', 'simion_trajectory')},
        diagnostic_design_inputs={name: inputs[name] for name in ('resolved', 'interface')},
        design_binding='explicit_frozen_diagnostic_design__not_evidence_of_trajectory_source_design')
    prefix = 'transport_no_collision_phase_diagnostics_'+label
    summary_name, figure_name = prefix+'.json', prefix+'.png'
    (output/summary_name).write_text(json.dumps(summary, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    plot_phase_differences(analysis, resolved, output/figure_name)
    return summary_name, figure_name
