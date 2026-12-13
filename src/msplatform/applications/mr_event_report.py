"""Interpret and publish recorded MR SIMION event diagnostics."""
from __future__ import annotations

from collections import Counter
import copy
import math
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.mr_observations import read_scientific_events
from msplatform.analysis.mr_event_analysis import summarize_events
from msplatform.contracts.polygon_geometry import polygon_contains, strict_polygon_hole
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.results.mr_event_source import load_particle_source


def _box_contains(point: tuple[float, float, float], box: list[float], tolerance: float) -> bool:
    return all(
        float(box[index]) - tolerance <= point[index] <= float(box[index + 3]) + tolerance
        for index in range(3)
    )


def _strict_box_hole(point: tuple[float, float, float], box: list[float], tolerance: float) -> bool:
    return all(
        float(box[index]) + tolerance < point[index] < float(box[index + 3]) - tolerance
        for index in range(3)
    )


def _extruded_polygon_contains(
    point: tuple[float, float, float], x_range: list[float], polygon: list[list[float]], tolerance: float,
) -> bool:
    return (
        float(x_range[0]) - tolerance <= point[0] <= float(x_range[1]) + tolerance
        and polygon_contains((point[1], point[2]), polygon, tolerance)
    )


def _last_completed_stage(events: list[dict[str, Any]], terminal: dict[str, Any]) -> str | None:
    stage_names = {
        "accelerator_safe_exit": "accelerator_safe_exit",
        "target_k": "target_k",
        "return_p2_entry": "return_p2_entry",
        "return_p2_pass": "return_p2_pass",
        "return_positive_mirror_turn": "return_positive_mirror_turn",
        "detector": "detector",
    }
    candidates: list[tuple[float, str]] = []
    for event in events:
        if float(event["t_us"]) > float(terminal["t_us"]):
            continue
        name = stage_names.get(str(event["kind"]))
        if event["kind"] == "prism_pass" and int(event.get("n", 0)) in (1, 2):
            name = f"p{int(event['n'])}_pass"
        if name is not None:
            candidates.append((float(event["t_us"]), name))
    return max(candidates)[1] if candidates else None


def collision_diagnostics(
    events: list[dict[str, Any]], collision_geometry: dict[str, Any] | None,
) -> dict[str, Any]:
    """Estimate legacy collisions from frozen solids, not native terminal provenance."""
    empty = {
        "collision_component_histogram": {}, "electrode_id_histogram": {},
        "collision_particles": [], "dominant_collision_component": None,
    }
    if not isinstance(collision_geometry, dict):
        return empty
    mesh = float(collision_geometry.get("mesh_mm_per_gu", 0.25))
    tolerance = mesh + 1.0e-9
    solids: list[dict[str, Any]] = []

    def add_box(component: str, electrode_id: int, box: list[float], holes: list[list[float]] | None = None) -> None:
        solids.append({"component": component, "electrode_id": electrode_id, "box": box,
                       "box_holes": [] if holes is None else holes})

    def add_polygon(component: str, electrode_id: int, x_range: list[float], polygon: list[list[float]],
                    box_holes: list[list[float]] | None = None, polygon_holes: list[list[list[float]]] | None = None,
                    extruded_holes: list[dict[str, Any]] | None = None) -> None:
        solids.append({"component": component, "electrode_id": electrode_id, "x": x_range,
                       "polygon": polygon, "box_holes": [] if box_holes is None else box_holes,
                       "polygon_holes": [] if polygon_holes is None else polygon_holes,
                       "extruded_holes": [] if extruded_holes is None else extruded_holes})

    def primitive_contains(point: tuple[float, float, float], shape: dict[str, Any], margin: float) -> bool:
        # Match the normalized IP GEM union-minus-cutouts, including finite
        # cylinder end caps. Negative margin selects a strict interior hole.
        if shape["shape"] == "box":
            box = shape["min_mm"] + shape["max_mm"]
            return (_box_contains(point, box, margin) if margin >= 0 else
                    _strict_box_hole(point, box, -margin))
        if shape["shape"] != "cylinder3d":
            raise ValueError("unsupported normalized IP collision primitive")
        start, end = shape["endpoints_mm"]
        axis = [end[a] - start[a] for a in range(3)]
        length = math.sqrt(sum(v * v for v in axis))
        along = sum((point[a] - start[a]) * axis[a] for a in range(3)) / length
        radial = math.sqrt(sum((point[a] - start[a] - along * axis[a] / length) ** 2 for a in range(3)))
        return -margin < along < length + margin and radial < float(shape["radius_mm"]) + margin

    for shield in collision_geometry.get("prism_ground_shields", []):
        component = ("p2_central_prism_ground_shield" if int(shield["id"]) == 20
                     else "p1_accelerator_exit_ground_shield")
        for section in shield["body_sections"]:
            add_polygon(component, int(shield["id"]), section["x"], section["polygon_yz_mm"],
                        shield.get("rectangular_slots_mm", []), [shield["prism_clearance_polygon_yz_mm"]])
    for body in collision_geometry.get("central_ground_electrodes", []):
        add_polygon("central_ion_foil_2_ground", 15, body["x"], body["polygon_yz_mm"],
                    collision_geometry.get("central_ground_slots", []))
    for stripe in collision_geometry.get("stripe_electrodes", []):
        electrode_id = int(stripe["id"])
        component = "stripe_set_1" if electrode_id in (11, 12) else "stripe_set_2"
        for key in ("polygon_yz_mm", "terminal_polygon_yz_mm"):
            add_polygon(component, electrode_id, stripe["x"], stripe[key], [collision_geometry["stripe_slot"]])
    for shield in collision_geometry.get("mirror_ground_shields", []):
        if "polygon_yz_mm" in shield:
            add_polygon("mirror_inner_ground_shields", 15, shield["x"], shield["polygon_yz_mm"],
                        extruded_holes=shield["holes"])
        else:
            add_box("mirror_inner_ground_shields", 15, shield["box"], [collision_geometry["mirror_inner_shield_slot"]])
    for mirror in collision_geometry.get("mirror_electrodes", []):
        if "polygon_yz_mm" in mirror:
            add_polygon("mirror_electrodes", int(mirror["id"]), mirror["x"], mirror["polygon_yz_mm"],
                        extruded_holes=mirror["holes"])
        else:
            add_box("mirror_electrodes", int(mirror["id"]), mirror["box"], [collision_geometry["mirror_slot"]])
    for closure in collision_geometry.get("mirror_e_closures", []):
        if "polygon_yz_mm" in closure:
            add_polygon("mirror_outer_e_closures", int(closure["id"]), closure["x"], closure["polygon_yz_mm"],
                        extruded_holes=closure["holes"])
        else:
            add_box("mirror_outer_e_closures", int(closure["id"]), closure["box"])
    for prism in collision_geometry.get("prism_electrodes", []):
        for part in prism["parts"]:
            add_polygon(f"p{int(prism['id']) - 15}_prism_electrode", int(prism["id"]),
                        part["x"], part["polygon_yz_mm"])
    for electrode in collision_geometry.get("ion_processor_electrodes", []):
        for shape in electrode["solids"]:
            solids.append({"component": "ion_processor_" + electrode["name"],
                           "electrode_id": int(electrode["electrode_id"]), "primitive": shape,
                           "primitive_holes": electrode["cutouts"], "box_holes": []})
    if "detector" in collision_geometry:
        detector = collision_geometry["detector"]
        add_box("detector", int(detector["id"]), detector["box"])

    by_ion: dict[int, list[dict[str, Any]]] = {}
    for event in events:
        by_ion.setdefault(int(event["ion"]), []).append(event)
    particles = []
    for terminal in events:
        if terminal["kind"] != "terminal" or int(terminal["splat"]) != -1:
            continue
        point = (float(terminal["x_mm"]), float(terminal["y_mm"]), float(terminal["z_mm"]))
        matches = []
        for solid in solids:
            occupied = (primitive_contains(point, solid["primitive"], tolerance) if "primitive" in solid else
                        _box_contains(point, solid["box"], tolerance) if "box" in solid else
                        _extruded_polygon_contains(point, solid["x"], solid["polygon"], tolerance))
            if not occupied or any(_strict_box_hole(point, hole, tolerance) for hole in solid["box_holes"]):
                continue
            if any(primitive_contains(point, hole, -tolerance) for hole in solid.get("primitive_holes", [])):
                continue
            if any(
                float(solid["x"][0]) + tolerance < point[0] < float(solid["x"][1]) - tolerance
                and strict_polygon_hole((point[1], point[2]), hole, tolerance)
                   for hole in solid.get("polygon_holes", [])):
                continue
            if any(hole["x"][0] + tolerance < point[0] < hole["x"][1] - tolerance
                   and strict_polygon_hole((point[1], point[2]), hole["polygon_yz_mm"], tolerance)
                   for hole in solid.get("extruded_holes", [])):
                continue
            matches.append(solid)
        identities = sorted({(item["component"], int(item["electrode_id"])) for item in matches})
        match = matches[0] if len(identities) == 1 else None
        particles.append({
            "ion": int(terminal["ion"]),
            "component": match["component"] if match else "unclassified",
            "electrode_id": match["electrode_id"] if match else None,
            "candidate_components": [
                {"component": component, "electrode_id": electrode_id}
                for component, electrode_id in sorted({
                    (item["component"], int(item["electrode_id"])) for item in matches
                })
            ],
            "x_mm": point[0], "y_mm": point[1], "z_mm": point[2],
            "last_completed_stage": _last_completed_stage(by_ion[int(terminal["ion"])], terminal),
        })
    component_counts = Counter(item["component"] for item in particles)
    electrode_counts = Counter(str(item["electrode_id"]) for item in particles if item["electrode_id"] is not None)
    dominant = component_counts.most_common(1)[0][0] if component_counts else None
    return {
        "collision_component_histogram": dict(sorted(component_counts.items())),
        "electrode_id_histogram": dict(sorted(electrode_counts.items(), key=lambda item: int(item[0]))),
        "collision_particles": sorted(particles, key=lambda item: item["ion"]),
        "dominant_collision_component": dominant,
    }


def _collision_geometry_projection(resolved: dict[str, Any]) -> dict[str, Any]:
    """Preserve the frozen v1 coordinate-estimate input, not the live solver mesh."""
    keys = (
        "mirror_electrodes", "mirror_slot", "mirror_inner_shield_slot",
        "mirror_ground_shields", "mirror_e_closures", "stripe_electrodes",
        "stripe_slot", "central_ground_electrodes", "central_ground_slots",
        "prism_electrodes", "prism_ground_shields",
    )
    return {
        "schema_version": 1,
        "mesh_mm_per_gu": 0.25,
        **{key: copy.deepcopy(resolved[key]) for key in keys},
        **{key: copy.deepcopy(resolved[key]) for key in ("ion_processor_electrodes", "detector") if key in resolved},
    }


def write_recorded_event_report(log_path: Path, output_path: Path, *, input_manifest: Path, source_key: str,
                                scientific_event_output: dict[str, Any] | None = None) -> dict[str, Any]:
    """Analyze declared scientific data using the native event reader."""
    source = load_particle_source(input_manifest, source_key)
    input_paths = (log_path, *source["input_paths"])
    if scientific_event_output is not None and "events_path" in scientific_event_output:
        input_paths = (*input_paths, Path(scientific_event_output["events_path"]))
    output_path = output_path.resolve()
    existing_output = output_path.exists()
    for path in input_paths:
        if output_path == path.resolve() or (existing_output and output_path.samefile(path)):
            raise ValueError(f"report output aliases a recorded input: {path}")

    events, completions, log_sha256 = read_scientific_events(log_path, scientific_event_output=scientific_event_output)
    reported_splat_count = completions[0].splats if len(completions) == 1 else None
    summary = summarize_events(events, source["target_k"], reported_splat_count,
                               expected_particle_ids=source["expected_particle_ids"], completion_count=len(completions),
                               kinetic_energy_ev=source["axial_kinetic_energy_ev"],
                               mass_th=(float(source["species"]["mass_th"]) if source["species"] else None),
                               charge_e=(float(source["species"]["charge_e"]) if source["species"] else None))
    summary["source"] = source["provenance"]
    summary["log_sha256"] = log_sha256
    write_json_atomic(output_path, summary)
    return summary
