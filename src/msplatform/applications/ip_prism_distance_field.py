"""Recorded distance geometry and native fixed-axis figures in a Store stage."""
from __future__ import annotations
import csv
from pathlib import Path
import numpy as np
from msplatform.components.ion_processor.assembly_geometry import (
    transformed_shape_bounds, transformed_shape_mask, transformed_electrode_mask,
)
from msplatform.components.ion_processor.section_geometry import transformed_section_shapes
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import file_record
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.visualization.ip_prism_distance_field import (
    _geometry_figure, _field_figure, _lens_geometry_figure)

def _node_plan(name: str, fixed: int, requested: float, axes: tuple, low: np.ndarray,
               high: np.ndarray, box: np.ndarray, pitch: np.ndarray, dimensions: list) -> dict:
    index = int(np.rint((requested-box[fixed])/pitch[fixed]))
    if index < 0 or index >= dimensions[fixed]:
        raise ValueError("requested mesh plane outside PA")
    grids, indices = [], []
    for axis in axes:
        ii = np.arange(dimensions[axis])
        values = box[axis]+pitch[axis]*ii
        if axis == 0:
            ii = np.concatenate((ii[:0:-1], ii))
            values = np.concatenate((-values[:0:-1], values))
        keep = (values >= low[axis]) & (values <= high[axis])
        if not keep.any():
            raise ValueError("display crop contains no PA nodes")
        grids.append(values[keep]); indices.append(ii[keep])
    return dict(name=name, fixed_axis=fixed, requested_mm=float(requested),
                actual_mm=float(box[fixed]+index*pitch[fixed]), fixed_index=index,
                axes=axes, grids=grids, indices=indices,
                display_bounds_mm=[float(low[a]) for a in axes]+[float(high[a]) for a in axes])

def _lens_slice_plans(prepared: dict) -> list[dict]:
    """Three nearest-node views per finite lens; crop margin is one actual cell."""
    checks = prepared["geometry_checks"]
    box, pitch = np.array(checks["box_mm"], float), np.array(checks["pitch_mm"], float)
    groups = {}
    for electrode in prepared["geometry"].get("lens_electrodes", []):
        groups.setdefault(electrode["element_name"], []).append(electrode)
    plans = []
    for name, electrodes in groups.items():
        if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
            raise ValueError("lens element name must be a path-safe identifier")
        spec = electrodes[0]["specification"]
        if any(e["specification"] != spec for e in electrodes):
            raise ValueError("lens element must share one frozen specification")
        bounds = np.array([transformed_shape_bounds(s) for e in electrodes for s in e["solids"]])
        low = np.maximum(bounds[:, :3].min(0)-pitch, [-box[3], box[1], box[2]])
        high = np.minimum(bounds[:, 3:].max(0)+pitch, box[3:])
        pairs = "; ".join(f"{pair} rods {next(e['voltage_v'] for e in electrodes if e['pair'] == pair):+g} V"
                          for pair in ("x", "y"))
        for view, fixed, axes in (("xy_center", 2, (0, 1)), ("xz_center_y", 1, (0, 2)), ("yz_center_x", 0, (1, 2))):
            plan = _node_plan(f"lens_{name}_{view}", fixed, spec["center_mm"][fixed], axes,
                              low, high, box, pitch, checks["grid_dimensions"])
            plan.update(lens_element_name=name, lens_description=f"{name}: finite quadrupole rods; {pairs}")
            plans.append(plan)
    return plans

def _polygon_mask(part: dict, x: float, points: np.ndarray, shape: tuple) -> np.ndarray:
    from matplotlib.path import Path as PlotPath
    if not part["x"][0] <= x <= part["x"][1]:
        return np.zeros(shape, bool)
    return PlotPath(part["polygon_yz_mm"]).contains_points(points).reshape(shape)

def _section(geometry: dict, x: float, box: list, pixel_mm: float) -> tuple[np.ndarray, list]:
    """Evaluate CSG at pixel centres; resolution is a declared display control."""
    ny, nz = [int(np.ceil((box[a+3]-box[a])/pixel_mm)) for a in (1, 2)]
    ys = box[1] + (np.arange(ny)+0.5)*(box[4]-box[1])/ny
    zs = box[2] + (np.arange(nz)+0.5)*(box[5]-box[2])/nz
    image = np.zeros((ny, nz), np.uint8)
    for electrode in geometry["ion_processor_electrodes"]+geometry.get("lens_electrodes", []):
        for solid in electrode["solids"]:
            bounds = transformed_shape_bounds(solid)
            if not bounds[0] <= x <= bounds[3]:
                continue
            yi = np.flatnonzero((ys >= bounds[1]) & (ys <= bounds[4]))
            zi = np.flatnonzero((zs >= bounds[2]) & (zs <= bounds[5]))
            if not len(yi) or not len(zi):
                continue
            y, z = np.meshgrid(ys[yi], zs[zi], indexing="ij")
            mask = transformed_shape_mask(solid, np.broadcast_arrays(x, y, z))
            for hole in electrode["cutouts"]:
                mask &= ~transformed_shape_mask(hole, np.broadcast_arrays(x, y, z))
            region = image[np.ix_(yi, zi)]
            category = (5 if electrode["pair"] == "x" else 6) if electrode.get("namespace") == "quadrupole_lens" else (2 if electrode["electrode_id"] == 14 else 1)
            region[mask] = category
            image[np.ix_(yi, zi)] = region
    y, z = np.meshgrid(ys, zs, indexing="ij")
    points = np.column_stack((y.ravel(), z.ravel()))
    for shield in geometry["prism_ground_shields"]:
        mask = np.zeros(image.shape, bool)
        for body in shield["body_sections"]:
            mask |= _polygon_mask(body, x, points, image.shape)
        mask &= ~_polygon_mask(dict(x=shield["x"], polygon_yz_mm=shield["prism_clearance_polygon_yz_mm"]), x, points, image.shape)
        for slot in shield["rectangular_slots_mm"]:
            mask &= ~transformed_shape_mask(dict(shape="box", min_mm=slot[:3], max_mm=slot[3:]), np.broadcast_arrays(x, y, z))
        image[mask] = 3
    for electrode in geometry["prism_electrodes"]:
        for part in electrode["parts"]:
            image[_polygon_mask(part, x, points, image.shape)] = 4
    return image, [box[2], box[5], box[1], box[4]]

def _drawing_case(case):
    return dict(case_id=case["case_id"], distance_mm=case["distance_mm"], axis=case["axis"],
                has_lens=bool(case["prepared"]["geometry"].get("lens_electrodes")),
                exit_z_mm=case["prepared"]["exit_z_mm"])


def _geometry_view(case, section_x, box, pixel):
    prepared=case["prepared"]
    image,extent=_section(prepared["geometry"],section_x,box,pixel)
    return dict(_drawing_case(case),section_image=image,section_extent=extent,
        nominal_y_mm=prepared["geometry_checks"]["nominal_y_mm"],
        shield_front_z_mm=prepared["geometry"]["prism_ground_shields"][0]["extension_to_accelerator_exit"]["resolved_end_z_mm"],
        projected_near_z_mm=prepared["projected_near_z_mm"])


def _lens_section_views(prepared, plans):
    views=[]
    for plan in plans:
        h,v=np.meshgrid(*plan["grids"],indexing="xy")
        xyz=[None]*3
        xyz[plan["fixed_axis"]]=np.full(h.shape,plan["actual_mm"])
        for axis,values in zip(plan["axes"],(h,v)):
            xyz[axis]=values
        rods=[]
        for rod in prepared["geometry"]["lens_electrodes"]:
            if rod["element_name"]!=plan["lens_element_name"]:
                continue
            sections=[section for solid in rod["solids"] for section in
                transformed_section_shapes(solid,plan["fixed_axis"],plan["actual_mm"],plan["axes"])]
            rods.append(dict(pair=rod["pair"],name=rod["name"],voltage_v=rod["voltage_v"],
                mask=transformed_electrode_mask([rod],xyz),sections=sections))
        views.append(dict(plan,horizontal_mm=h,vertical_mm=v,rods=rods))
    return views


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
    figures = {"local_geometry_yz_sections": _geometry_figure([_geometry_view(c, section_x, box, pixel) for c in cases], box, section_x, pixel),
               "nominal_axis_field_profiles": _field_figure([_drawing_case(c) for c in cases])}
    lens_sections = []
    for index, case in enumerate(cases):
        plans = _lens_slice_plans(case["prepared"])
        for offset in range(0, len(plans), 3):
            group = plans[offset:offset+3]
            figures[f"case_{index:02d}__lens_{group[0]['lens_element_name']}_sections"] = _lens_geometry_figure(_drawing_case(case), _lens_section_views(case["prepared"], group))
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
