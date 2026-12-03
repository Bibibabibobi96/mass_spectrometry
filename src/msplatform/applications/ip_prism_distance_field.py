"""Recorded distance geometry and native fixed-axis figures in a Store stage."""
from __future__ import annotations
import csv
from pathlib import Path
import numpy as np
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import file_record
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.visualization.ip_prism_distance_field import (
    _geometry_figure, _field_figure, _lens_slice_plans, _lens_geometry_figure)

def _write_distance_field_figures(run: Path, resolved: dict, output: Path) -> dict:
    """Write English PNG/SVG and source-bound metadata into the analysis run.

    Consumes frozen geometry and native axis CSV only; no solver, GUI, source
    edits, interpolation, smoothing, trajectory filtering or field inference.
    """
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    run = Path(run).resolve()
    resolved_path = run/"inputs/resolved_study.json"
    if not resolved["cases"]:
        raise ValueError("at least one declared distance case required for the comparison figure")
    output.mkdir(parents=True, exist_ok=True)
    cases, sources = [], [file_record(resolved_path)]
    required = {"z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm", "electrode"}
    for case in resolved["cases"]:
        directory = Path(case["directory"])
        geometry_path, axis_path = directory/"geometry.json", directory/"axis_field.csv"
        prepared = load_json_object(geometry_path)
        with axis_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if set(reader.fieldnames or ()) != required:
                raise ValueError("native axis field columns differ")
            rows = [{key: float(value) for key, value in row.items()} for row in reader]
        if len(rows) < 2 or not all(np.isfinite(v) for row in rows for v in row.values()):
            raise ValueError("axis profile needs finite native samples")
        if any(a["z_mm"] <= b["z_mm"] for a, b in zip(rows, rows[1:])):
            raise ValueError("axis samples must follow negative-z flight")
        cases.append(dict(case, prepared=prepared, axis=rows))
        sources.extend((file_record(geometry_path), file_record(axis_path)))
    box = resolved["contract"]["numerics"]["box_mm"]
    pitch = resolved["contract"]["numerics"]["pitch_mm"]
    positive_parts = [p for p in cases[0]["prepared"]["geometry"]["prism_electrodes"][0]["parts"] if p["x"][0] > 0]
    section_x = min(p["x"][0] for p in positive_parts)+pitch[0]
    pixel = min(pitch)
    figures = {"local_geometry_yz_sections": _geometry_figure(cases, box, section_x, pixel),
               "nominal_axis_field_profiles": _field_figure(cases)}
    lens_sections = []
    for index, case in enumerate(cases):
        plans = _lens_slice_plans(case["prepared"])
        for offset in range(0, len(plans), 3):
            group = plans[offset:offset+3]
            figures[f"case_{index:02d}__lens_{group[0]['lens_element_name']}_sections"] = _lens_geometry_figure(case, group)
        lens_sections.extend(dict(case_id=case["case_id"], **{k: v for k, v in p.items() if k not in {"grids", "indices"}}) for p in plans)
    assets = []
    for name, figure in figures.items():
        for extension in ("png", "svg"):
            destination = output/f"{name}.{extension}"
            figure.savefig(destination, dpi=200, facecolor="white")
            assets.append(dict(file_record(destination), path=destination.name))
        plt.close(figure)
    metadata = dict(schema_version=1, role="ip_p1_local_geometry_field_diagnostics", source_run=run.name,
                    sources=sources, generator=file_record(Path(__file__)), figures=assets,
                    frame="MR instrument frame; z acceleration, y slow drift, x transverse", units="mm, V, V/mm",
                    section_x_mm=section_x, geometry_display_pixel_mm=pixel,
                    geometry_scope="Pixel-centre evaluation of actual frozen CSG at the stated off-axis x; no projection or CAD qualification",
                    field_scope="Native fixed-axis potential_vc/field_vc probes; not particle forces",
                    transform="Forward distance_mm = relocated_exit_z_mm - native_probe_z_mm",
                    clipping="Common local PA box for all panels; IP conductors outside it are excluded; negative-x half represented by symmetry",
                    filtering="No axis samples removed; no smoothing, interpolation or extrapolation",
                    geometry_gap_mm=[c["prepared"]["gap_mm"] for c in cases],
                    source_feedback_validated=False, full_analyzer_flight_executed=False, gui_executed=False,
                    dpi=200, geometry_size_inches=[16,5*((len(cases)+1)//2)], field_size_inches=[12,10])
    if lens_sections:
        metadata.update(lens_sections=lens_sections, lens_size_inches=[15, 5],
                        lens_scope="All four canonical rods; XY center plus XZ/YZ center sections. Requested and nearest actual planes retained; crop is rod bounds plus one PA cell, clipped to the field domain. CSG node membership is not native collision validation.")
    metadata_path = output/"figure_metadata.json"
    write_json_atomic(metadata_path, metadata, allow_nan=False)
    return dict(status="success", output_directory=str(output), metadata=file_record(metadata_path), figures=assets)
