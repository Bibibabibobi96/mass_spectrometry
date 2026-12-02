"""Diagnose explicitly recorded tracks into independently selected output files."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import re

from msplatform.analysis.particles.rf_phase_differences import analyze_phase_tracks
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record
from msplatform.results.rf_phase_tracks import read_diagnostic_design, read_tracks
from msplatform.visualization.rf_phase_differences import plot_phase_differences


def diagnose_phase(comsol_trajectory: dict, simion_trajectory: dict,
                   resolved_design: dict, interface: dict, *,
                   output_directory: Path, output_label: str) -> dict:
    """Use recorded time/coordinates as supplied; assert no common source or clock."""
    if (not isinstance(output_label, str) or not re.fullmatch(r"[\w.-]+", output_label)
            or output_label in {".", ".."}):
        raise ValueError("RF diagnostic output_label must be a safe single filename label")
    inputs = {name: validate_file_record(value, name) for name, value in (
        ("comsol_trajectory", comsol_trajectory), ("simion_trajectory", simion_trajectory),
        ("resolved", resolved_design), ("interface", interface))}
    for record in inputs.values():
        if not Path(record["path"]).is_absolute():
            raise ValueError("RF diagnostic inputs require explicit absolute FileRecords")
    output = Path(output_directory).resolve()
    prefix = f"transport_no_collision_phase_diagnostics_{output_label}"
    summary_path, figure_path = output/(prefix+".json"), output/(prefix+".png")
    if (summary_path.resolve() == figure_path.resolve() or
            summary_path.exists() and figure_path.exists() and summary_path.samefile(figure_path)):
        raise ValueError("RF phase diagnostic report and figure must be different files")
    for destination in (summary_path, figure_path):
        for record in inputs.values():
            source = record_path(record)
            if (destination == source or destination.exists() and source.exists()
                    and destination.samefile(source)):
                raise ValueError("RF phase diagnostic output aliases a declared input")
    with ExitStack() as stack:
        guards = {name: stack.enter_context(guarded_file_identity(record_path(record),
                    expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
                  for name, record in inputs.items()}
        resolved, contract = read_diagnostic_design(inputs["resolved"], inputs["interface"],
                                                     guards=(guards["resolved"], guards["interface"]))
        analysis = analyze_phase_tracks(read_tracks(inputs["comsol_trajectory"], guard=guards["comsol_trajectory"]),
            read_tracks(inputs["simion_trajectory"], guard=guards["simion_trajectory"]), resolved, contract)
        summary = analysis["summary"]
        summary["analysis_metadata"].update(
            inputs={name: inputs[name] for name in ("comsol_trajectory", "simion_trajectory")},
            diagnostic_design_inputs={name: inputs[name] for name in ("resolved", "interface")},
            design_binding="explicit_frozen_diagnostic_design__not_evidence_of_trajectory_source_design")
        summary_text = json.dumps(summary, indent=2, allow_nan=False)+"\n"
        output.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary_text, encoding="utf-8")
        plot_phase_differences(analysis, resolved, figure_path)
        return dict(summary=summary, summary_record=file_record(summary_path),
                    figure_record=file_record(figure_path))
