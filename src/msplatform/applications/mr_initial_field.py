"""Compile the four guarded paired-mirror response fields.

The caller owns the same-Store source claims and file guards throughout this
pure compilation and subsequent managed action. This module does not publish,
launch, qualify a field, or authorize a particle flight.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.adapters.simion.mr_geometry import assembly_grid_plan, ordinary_pa_file_bytes
from msplatform.applications.mr_geometry_admission import resolve_mr_geometry
from msplatform.adapters.simion.native_system_geometry import build_static_c0_gem
from msplatform.adapters.simion.refine_numerics import native_refine_options, resolve_native_refine_numerics
from msplatform.adapters.simion.two_zone_electrodes import resolve_closed_two_zone_electrodes
from msplatform.applications.mr_exact_k import load_managed_exact_k_operating_point
from msplatform.applications.oa_mr_geometry import resolve_accelerator_iob_origin
from msplatform.assembly.models.mr_static_field import _native_active_box
from msplatform.assembly.models.oa_mr import resolve_oa_mr_direct_pose
from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority
from msplatform.components.multi_reflection_tof.native_field_science import (
    check_mirror_parent_bounds, plan_five_region_mirror_grid,
)
from msplatform.components.multi_reflection_tof.mirror_exact_k import require_same_exact_k_contract
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.contracts.native_grid import _grid_shape, validate_generation_grid_pitch
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record

GEOMETRY_MIRROR_RESPONSE_ROLE = "mr_geometry_mirror_response_field_request"


def _input(value: object, label: str) -> Path:
    record = validate_file_record(value, label)
    path = record_path(record)
    if not Path(record["path"]).is_absolute():
        raise ValueError(f"{label} requires an absolute guarded FileRecord")
    verify_record(label, record)
    return path


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("initial field input must be a JSON object")
    return value


def _box(value: object) -> list[float]:
    if (not isinstance(value, list) or len(value) != 6
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)
            or any(value[i] >= value[i + 3] for i in range(3)) or value[0] != 0):
        raise ValueError("initial field box requires finite increasing bounds and x=0 symmetry")
    return [float(v) for v in value]


def _compile_mirror_request(request: Mapping[str, Any], *, response_group: str | None, numerical_contract: object,
                            exact_k_record: object | None,
                            transport_drive: tuple[Sequence[float], Mapping[int, float], float] | None = None,
                            ) -> dict[str, Any]:
    required = {"schema_version", "role", "physical_model", "oa_component_contract",
                "oa_geometry_profile_id", "composition_plan", "oa_provider_plan",
                "diagnostic_ground_oa_detector", "grid", "surface_allowance_bytes_per_level",
                "resource_budget", "resource_limits", "refine_iteration_budget"}
    if (not isinstance(request, Mapping) or set(request) != required
            or type(request["schema_version"]) is not int or request["schema_version"] != 1
            or request["role"] != "mr_mirror_response_field_request"
            or request["diagnostic_ground_oa_detector"] is not True):
        raise ValueError("mirror response request requires its exact closed diagnostic contract")
    names = ("physical_model", "oa_component_contract", "composition_plan", "oa_provider_plan")
    paths = {name: _input(request[name], name) for name in names}
    model = read_current_physical_model(paths["physical_model"]).document
    numerical_path = _input(numerical_contract, 'numerical_contract')
    numerical_model = read_current_physical_model(numerical_path).document
    numerical = numerical_model["simion"]["numerical_profiles"]["native_static_field"]
    # This operation may replace only the mesh layout, whose pitches and
    # bounds are checked below and whose source bytes are recorded separately.
    downstream = copy.deepcopy(numerical_model)
    original_layout = model["simion"]["numerical_profiles"]["native_static_field"]
    downstream_layout = downstream["simion"]["numerical_profiles"]["native_static_field"]
    if "target_layout" in original_layout:
        downstream_layout["target_layout"] = original_layout["target_layout"]
    else:
        downstream_layout.pop("target_layout", None)
    require_same_exact_k_contract(model, downstream)
    paths['numerical_contract'] = numerical_path
    profile_id = request["oa_geometry_profile_id"]
    if not isinstance(profile_id, str) or not profile_id:
        raise ValueError("initial field requires an explicit OA geometry profile")
    oa = read_accelerator_geometry_authority(model, component_contract_path=paths["oa_component_contract"],
                                              geometry_profile_id=profile_id)
    composition = _json(paths["composition_plan"])
    validate_composition_plan_contract(composition)
    provider = _json(paths["oa_provider_plan"])
    direct = resolve_oa_mr_direct_pose(provider, composition)
    geometry = resolve_mr_geometry(model, accelerator_geometry_authority=oa)
    if resolve_mr_geometry(numerical_model, accelerator_geometry_authority=oa) != geometry:
        raise ValueError('response numerical contract changes the frozen mirror geometry')
    source_design = dict(contract=model, accelerator_requirements=oa["accelerator_requirements"],
                         geometry_profile=oa["geometry_profile"])
    projection = resolve_closed_two_zone_electrodes(oa["accelerator_requirements"],
        geometry_profile_id=profile_id, geometry_profile=oa["geometry_profile"])
    origin = resolve_accelerator_iob_origin(model, provider, composition, accelerator_geometry_authority=oa,
        direct_pose=direct, resolved_geometry=geometry, mr_source_design=source_design,
        electrode_projection=projection)
    electrodes = projection.to_dict()
    detector = geometry["detector"]
    components = [electrodes["grounded_enclosure"], electrodes["repeller"],
                  *electrodes["grid_supports"], *electrodes["rings"]]
    ids = [item["component_electrode_id"] for item in components]
    if len(set(ids)) != len(ids):
        raise ValueError("initial OA geometry has ambiguous electrode identities")
    grid = request["grid"]
    if not isinstance(grid, Mapping) or set(grid) != {"parent", "windows"}:
        raise ValueError("initial field requires explicit parent and ordered windows")
    target = numerical.get("target_layout")
    if (not isinstance(target, dict) or set(target) != {"parent", "windows"}
            or not isinstance(target["windows"], list)):
        raise ValueError("initial windows must match the current frozen numerical layout")
    allowance = request["surface_allowance_bytes_per_level"]
    if type(allowance) is not int or allowance <= 0:
        raise ValueError("initial field requires an explicit positive surface allowance")
    limits, budget = request["resource_limits"], request["resource_budget"]
    iteration_budget = request['refine_iteration_budget']
    if (not isinstance(iteration_budget, Mapping) or set(iteration_budget) != {'maximum_iterations_per_level'}
            or type(iteration_budget['maximum_iterations_per_level']) is not int
            or not 0 < iteration_budget['maximum_iterations_per_level'] <= 2147483647):
        raise ValueError('initial field requires a positive finite Refine iteration budget')
    if (not isinstance(limits, Mapping) or type(limits.get("automatic_retry_count")) is not int
            or limits["automatic_retry_count"] != 0
            or not isinstance(budget, Mapping) or not budget):
        raise ValueError("initial field requires explicit resource budget and zero-retry limits")
    if not isinstance(grid["parent"], Mapping) or set(grid["parent"]) != {"box_mm", "pitch_mm"}:
        raise ValueError("initial parent requires only its explicit box and pitch")
    parent_box = _box(grid["parent"]["box_mm"])
    check_mirror_parent_bounds(geometry, parent_box)
    windows = grid["windows"]
    if isinstance(windows, Mapping) and set(windows) == {"five_region_margin_mm"}:
        widths = target["windows"]
        if len(widths) != 5 or any(not isinstance(w, Mapping) or set(w) != {"pitch_mm"} for w in widths):
            raise ValueError("geometry-derived five regions require five uncropped target grids")
        pitches = [w["pitch_mm"] for w in widths]
        for spacing in (grid["parent"]["pitch_mm"], *pitches):
            validate_generation_grid_pitch(numerical_model, spacing)
        projected = plan_five_region_mirror_grid(
            geometry, parent_box, parent_pitch_mm=grid["parent"]["pitch_mm"],
            local_pitches_mm=pitches, margin_mm=windows["five_region_margin_mm"],
        )
        windows = projected["windows"]
    if not isinstance(windows, list) or len(windows) != len(target["windows"]):
        raise ValueError("initial windows must match the current frozen numerical layout")
    if transport_drive is None:
        analyzer = [0.0] * 20
        position = {'B': 1, 'C': 2, 'D': 3, 'E': 4}[response_group]
        analyzer[position] = analyzer[position + 5] = 10000.0
        oa_drive, detector_drive = dict.fromkeys(ids, 0.0), 0.0
    else:
        analyzer, oa_drive, detector_drive = transport_drive
        if (len(analyzer) != 20 or set(oa_drive) != set(ids)
                or any(type(v) not in (int, float) or not math.isfinite(v)
                       for v in [*analyzer, *oa_drive.values(), detector_drive])):
            raise ValueError("transport field requires finite voltages for every resolved conductor")
    authority = dict(analyzer_electrode_voltages_v=list(analyzer),
        component_voltages_v=[dict(component_namespace="accelerator", component_electrode_id=i, voltage_v=oa_drive[i])
                              for i in ids] + [dict(component_namespace="detector",
                                                    component_electrode_id=detector["id"], voltage_v=detector_drive)],
        boundary_contract=dict(mode="grounded_enclosure", voltage_v=0, box_mm=parent_box),
        assembly=dict(accelerator_resolved_electrodes=electrodes, accelerator_iob_origin_mm=list(origin),
                      accelerator_geometry_authority=oa, detector=detector))
    numerics = resolve_native_refine_numerics(numerical_model)
    labels = [f"window_{i}" for i in range(len(windows))]
    levels: dict[str, dict[str, Any]] = {}
    named: set[str] = set()
    quantum = None
    for label, item, target_item in zip(["parent", *labels], [grid["parent"], *windows],
                                         [target["parent"], *target["windows"]], strict=True):
        if label != "parent":
            if not isinstance(item, Mapping) or set(item) != {"name", "box_mm", "pitch_mm", "active_box_mm", "parent_label"}:
                raise ValueError("initial window requires name, box, pitch, active box and parent")
            if not isinstance(item["name"], str) or not item["name"] or item["name"] in named:
                raise ValueError("initial window names must be distinct and nonempty")
            named.add(item["name"])
        box = _box(item["box_mm"])
        pitch = item["pitch_mm"]
        quantum = validate_generation_grid_pitch(numerical_model, pitch)
        if pitch != target_item.get("pitch_mm") or ("box_mm" in target_item and box != target_item["box_mm"]):
            raise ValueError("initial grid differs from frozen numerical layout")
        boundary = "grounded_enclosure" if label == "parent" else "x_mirror_five_faces"
        level = assembly_grid_plan(box, pitch, boundary, numerics["convergence_v"])
        level.update(numerics, numerical_contract_path=str(paths.get("numerical_contract", paths["physical_model"])),
                     resource_budget=copy.deepcopy(dict(budget)), resource_limits=copy.deepcopy(dict(limits)))
        if label != "parent":
            level.update(name=item["name"], parent_label=item["parent_label"], active_box_mm=copy.deepcopy(item["active_box_mm"]))
        stored = level
        if "stored_xmax_mm" in target_item:
            if label == "parent":
                raise ValueError("initial parent crop is unsupported")
            xmax = target_item["stored_xmax_mm"]
            if isinstance(xmax, bool) or not isinstance(xmax, (int, float)) or not math.isfinite(xmax) or not box[0] < xmax < box[3]:
                raise ValueError("initial stored x maximum is outside its solved domain")
            stored = copy.deepcopy(level)
            stored["box_mm"][3] = xmax
            stored["dimensions"] = _grid_shape(stored["box_mm"], stored["pitch_mm"])
            level["consumer_grid"] = stored
            level["crop"] = dict(method="pa:crop", start_grid=[0, 0, 0],
                width_grid=[n - 1 for n in stored["dimensions"]], persist=False,
                overwrite_private_working_pa=True, refine_after_crop=False,
                consumer_box_mm=stored["box_mm"], consumer_dimensions=stored["dimensions"],
                expected_consumer_pa_bytes=ordinary_pa_file_bytes(stored["dimensions"], stored["pitch_mm"]))
        if label != "parent":
            level["active_box_mm"] = _native_active_box(item["active_box_mm"], dict(
                origin_mm=stored["box_mm"][:3], pitch_mm=stored["pitch_mm"],
                dimensions=stored["dimensions"], symmetry="x"))
        pa_bytes = ordinary_pa_file_bytes(level["dimensions"], level["pitch_mm"])
        retained = ordinary_pa_file_bytes(stored["dimensions"], stored["pitch_mm"])
        level["committed_new_bytes"] = math.ceil(pa_bytes * 1.05) + allowance + 16 * 1024**2
        level["final_retained_estimate_bytes"] = math.ceil(retained * 1.05) + allowance + 16 * 1024**2
        level["capacity_basis"] = dict(pa_node_bytes=pa_bytes, final_pa_bytes=retained,
            fractional_surface_allowance_bytes=allowance, crop_storage="same private PA path")
        level["gem"], level["geometry_report"] = build_static_c0_gem(geometry, authority, level, boundary_mode=boundary)
        levels[label] = level
    order = ["parent"]
    while len(order) < len(levels):
        ready = [label for label in labels if label not in order and levels[label]["parent_label"] in order]
        if not ready:
            raise ValueError("initial window parents are missing or cyclic")
        order.extend(ready)
    for label in labels:
        child, parent = levels[label], levels[levels[label]["parent_label"]]
        bounds = parent.get("consumer_grid", parent)["box_mm"]
        if any(child["box_mm"][i] < bounds[i] or child["box_mm"][i + 3] > bounds[i + 3] for i in range(3)):
            raise ValueError("initial window extends beyond its retained boundary source")
    retained = peak = 0
    for label in order:
        peak = max(peak, retained + levels[label]["committed_new_bytes"])
        retained += levels[label]["final_retained_estimate_bytes"]
    inputs = {k: str(v) for k, v in paths.items()}
    inputs.update(numerical_contract=str(paths.get("numerical_contract", paths["physical_model"])), initial_field_compiler=str(Path(__file__).resolve()))
    records = {k: copy.deepcopy(dict(request[k])) for k in names}
    protected = [str(p) for p in paths.values()]
    if exact_k_record is not None:
        exact_k = _input(exact_k_record, "exact_k_manifest")
        inputs["exact_k_manifest"] = str(exact_k)
        records["exact_k_manifest"] = copy.deepcopy(dict(exact_k_record))
        protected.extend((str(exact_k), str(exact_k.parent)))
    plan = dict(schema_version=1, role="mrtof_mirror_response_basis_plan", operation="refine", run_id=None,
        initial_bare_mirror=False,
        qualification="paired_mirror_response_basis__not_an_operating_point_or_native_qualification",
        project="multi_reflection_tof", inputs=inputs,
        source_records=records,
        protected_paths=[*protected, str(Path(__file__).resolve())],
        candidate_authority=authority,
        resolved_geometry=geometry, levels=levels, window_labels=labels, execution_order=order,
        target_layout=copy.deepcopy(target), committed_new_bytes=peak, final_retained_estimate_bytes=retained,
        refine_iteration_budget=dict(iteration_budget),
        grid_generation=dict(spacing_quantum_mm=quantum), refine_options=native_refine_options(numerics),
        **numerics, diagnostic_ground_oa_detector=True, fly_authorized=False, qualification_passed=False,
        collision_instances=[], collision_qualification="not_produced_by_bare_mirror_compiler", automatic_retry_count=0)
    plan['source_records']['numerical_contract'] = copy.deepcopy(dict(numerical_contract))
    if transport_drive is None:
        plan['response_group'] = response_group
        plan['basis_normalization_v'] = 10000.0
        plan['active_electrode_ids'] = [position + 1, position + 6]
    else:
        plan.update(role="mrtof_geometry_transport_field_plan", diagnostic_ground_oa_detector=False,
                    qualification="assembly_transport_field_plan__not_a_published_field_or_native_qualification")
    return plan


def compile_geometry_transport_field(
    geometry_request: Mapping[str, Any], *, analyzer_voltages_v: Sequence[float],
    oa_voltages_v: Mapping[int, float], detector_voltage_v: float,
) -> dict[str, Any]:
    """Compile one real phase of the mounted assembly, using the diagnostic's grids.

    Pulse timing chooses between separately sealed field phases; neither an
    isolated mirror response nor the diagnostic's grounded OA is a flight field.
    """
    if geometry_request.get("role") != GEOMETRY_MIRROR_RESPONSE_ROLE:
        raise ValueError("transport field requires the current geometry-first request")
    base = dict(geometry_request, role="mr_mirror_response_field_request")
    numerical = base.pop("numerical_contract")
    base.pop("response_groups")
    base.pop("basis_normalization_v")
    budget = base.pop("maximum_committed_new_bytes")
    plan = _compile_mirror_request(
        base, response_group=None, numerical_contract=numerical, exact_k_record=None,
        transport_drive=(analyzer_voltages_v, oa_voltages_v, detector_voltage_v),
    )
    parent = plan["levels"]["parent"]
    report = parent["geometry_report"]
    bounds = parent["box_mm"]
    bodies = [(row["name"], row["box_mm"]) for row in report["oa_bodies"]]
    bodies.append(("detector", report["detector"]["box"]))
    for name, box in bodies:
        if (max(abs(box[0]), abs(box[3])) >= bounds[3]
                or any(box[a] <= bounds[a] or box[a + 3] >= bounds[a + 3] for a in (1, 2))):
            raise ValueError(f"transport conductor {name} touches or exceeds the grounded parent grid")
    if type(budget) is not int or plan["committed_new_bytes"] > budget:
        raise ValueError("transport field exceeds the explicit byte budget")
    return plan


def compile_mirror_response_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve exact-K admission for the existing continuation route."""
    if not isinstance(request, Mapping) or "exact_k_manifest" not in request or "physical_model" not in request:
        raise ValueError("continuation mirror response requires its exact-K source and physical model")
    base = dict(request)
    exact_k = base.pop("exact_k_manifest")
    physical = _input(base["physical_model"], "physical_model")
    model = read_current_physical_model(physical).document
    point = load_managed_exact_k_operating_point(_input(exact_k, "exact_k_manifest"), physical)
    scale = model["simion"]["nonaccelerator_scale"]
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0:
        raise ValueError("initial mirror requires the positive frozen physical voltage scale")
    mirror = [float(v) * float(scale) for v in point.design.electrode_voltages_v]
    if len(mirror) != 5 or any(not math.isfinite(v) for v in mirror):
        raise ValueError("admitted exact-K source must contain five finite mirror voltages")
    return _compile_mirror_responses(base, exact_k_record=exact_k)


def compile_geometry_mirror_responses(request: Mapping[str, Any]) -> dict[str, Any]:
    """Compile isolated mirror drives from geometry before any operating point exists."""
    if not isinstance(request, Mapping) or request.get("role") != GEOMETRY_MIRROR_RESPONSE_ROLE:
        raise ValueError("expected a geometry-first mirror response request")
    return _compile_mirror_responses(dict(request, role="mr_mirror_response_field_request"), exact_k_record=None)


def _compile_mirror_responses(request: Mapping[str, Any], *, exact_k_record: object | None) -> dict[str, Any]:
    if (not isinstance(request, Mapping) or request.get('role') != 'mr_mirror_response_field_request'
            or request.get('response_groups') != ['B', 'C', 'D', 'E']
            or type(request.get('basis_normalization_v')) not in (int, float)
            or request['basis_normalization_v'] != 10000.0 or 'numerical_contract' not in request
            or type(request.get('maximum_committed_new_bytes')) is not int
            or request['maximum_committed_new_bytes'] <= 0):
        raise ValueError('response request requires the ordered B/C/D/E groups and 10000 V normalization')
    base = dict(request)
    numerical_contract = base.pop('numerical_contract')
    base.pop('response_groups')
    base.pop('basis_normalization_v')
    maximum = base.pop('maximum_committed_new_bytes')
    plans = {group: _compile_mirror_request(base, response_group=group, numerical_contract=numerical_contract,
                                            exact_k_record=exact_k_record)
             for group in ('B', 'C', 'D', 'E')}
    total = sum(plan['committed_new_bytes'] for plan in plans.values())
    if total > maximum:
        raise ValueError('four mirror response plans exceed the explicit aggregate byte budget')
    return dict(schema_version=1, role='mrtof_paired_mirror_response_plan_set', plans=plans,
                committed_new_bytes=total, maximum_committed_new_bytes=maximum,
                final_retained_estimate_bytes=sum(plan['final_retained_estimate_bytes'] for plan in plans.values()),
                basis_normalization_v=10000.0, fly_authorized=False, qualification_passed=False)
