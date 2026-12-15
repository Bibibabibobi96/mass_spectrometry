"""Pure SIMION dual-cone geometry and source-free model projections."""
from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping

from msplatform.io.file_identity import canonical_json_sha256
from msplatform.contracts.clock import validate_drive_clock
from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS, device_placement, compile_geometry_grid, render_gem
from msplatform.adapters.simion.prepared_model import RF_PHYSICS


def _snapshot(value):
    return json.loads(json.dumps(value, allow_nan=False))



def _identity(document):
    value = _snapshot(document)
    return dict(value, identity_sha256=canonical_json_sha256(value))



def _graph(ids):
    return dict(
        expected_operation_ids=ids,
        operation_dependencies={name: [ids[i - 1]] for i, name in enumerate(ids) if i},
        native_status="not_executed",
        canonical_iob_role="implemented_pending_native_validation",
    )



def plan_geometry_stage(*, resolved: Mapping, numerics: Mapping, placement=None) -> dict:
    """Geometry has no gas/SDS/source/trajectory dependency or sampled particle."""
    grid = compile_geometry_grid(dict(resolved), dict(numerics))
    # Retain only the actual geometry authority; unrelated trajectory or Refine
    # choices are not part of the geometry identity or a required input section.
    selected = dict(
        pa={name: copy.deepcopy(numerics["pa"][name]) for name in ("cell_mm_xyz", "grid_points_xyz", "surface_enhancement", "symmetry")},
        workbench=copy.deepcopy(numerics["workbench"]),
        role=numerics["role"],
        schema_version=numerics["schema_version"],
    )
    if selected["pa"]["symmetry"] != "planar_no_mirror" or selected["workbench"]["pa_instance_count"] != 1:
        raise ValueError("this actual dual-cone geometry has one nonmirrored planar PA instance")
    if selected["pa"]["surface_enhancement"] != "fractional":
        raise ValueError("dual-cone geometry requires its actual fractional surface")
    projection = _identity(
        dict(
            schema_version=1,
            role="dual_cone_simion_geometry_projection",
            resolved=_snapshot(resolved),
            numerics=selected,
            grid=grid,
            gem=render_gem(dict(resolved), dict(numerics)),
            electrode_ids=list(ELECTRODE_IDS),
        )
    )
    return dict(
        **({"placement": device_placement(resolved, numerics, placement).to_contract()} if placement is not None else {}),
        projection=projection,
        **_graph(["build_geometry", "build_geometry_model", "verify_geometry_model"]),
        sampled_particles=0,
        refine_calls=0,
        fly_calls=0,
    )



def require_geometry_projection(value: Mapping) -> dict:
    if not isinstance(value, Mapping) or value.get("role") != "dual_cone_simion_geometry_projection":
        raise ValueError("dual-cone geometry projection role differs")
    expected = plan_geometry_stage(resolved=value["resolved"], numerics=value["numerics"])["projection"]
    if dict(value) != expected:
        raise ValueError("dual-cone geometry projection identity differs")
    return expected



def plan_model_stage(geometry: Mapping, *, electric_field: Mapping, clock: Mapping, physics: Mapping, placement=None) -> dict:
    """Project an admitted drive into a source-free SIMION model."""
    geometry = require_geometry_projection(geometry)
    if dict(physics) != RF_PHYSICS:
        raise ValueError("dual-cone model requires explicit external linear electrostatic/native boundary physics")
    validate_drive_clock(clock)
    if clock['phase_reference_instrument_time_us'] != 0.:
        raise ValueError('this SIMION model adapter supports phase reference instrument time 0 only')
    rows = []
    static = electric_field["static_electrodes_v"]
    for eid, name in zip(ELECTRODE_IDS[:3], ("first_cone", "second_cone", "downstream_aperture_plate"), strict=True):
        rows.append(
            dict(
                kind="static",
                instance_id="dual_cone",
                electrode_group_id=name,
                native_targets=[dict(domain="dual_cone", electrode_id=eid)],
                voltage_v=static[name],
            )
        )
    for name, expected in (("stage_1", {"1": 11, "2": 12}), ("stage_2", {"1": 21, "2": 22})):
        stage = electric_field[name]
        if dict(stage["electrode_group_ids"]) != expected:
            raise ValueError("dual-cone physical drive native IDs differ")
        # Map the existing opposed physical groups to the SAME canonical
        # model_drive/rf_drive consumer schema; no waveform algorithm is copied.
        for group, eid in expected.items():
            sign = 1 if group == "1" else -1
            rows.append(
                dict(
                    kind="rf",
                    instance_id="dual_cone",
                    electrode_group_id=name + "_group_" + group,
                    native_targets=[dict(domain="dual_cone", electrode_id=eid)],
                    waveform=stage["waveform"],
                    frequency_hz=stage["frequency_hz"],
                    phase_rad=stage["phase_rad"],
                    rf_amplitude_v=stage["rf_amplitude_v_zero_to_peak_per_group"],
                    dc_v=sign * stage["dc_amplitude_v_per_group"],
                    common_mode_v=stage["common_mode_offset_v"],
                    polarity=sign,
                )
            )
    projection = _identity(
        dict(
            schema_version=1,
            role="dual_cone_prepared_model_projection",
            **({"placement": device_placement(geometry["resolved"], geometry["numerics"], placement).to_contract()} if placement is not None else {}),
            geometry=geometry,
            electric_field=_snapshot(electric_field),
            native_drive_rows=rows,
            clock=_snapshot(clock),
            physics=_snapshot(physics),
            field_status="not_solved",
            source_status="not_requested",
        )
    )
    return dict(
        projection=projection,
        **_graph(["materialize_geometry", "build_model", "verify_model"]),
        sampled_particles=0,
        refine_calls=0,
        fly_calls=0,
    )



def require_model_projection(value: Mapping) -> dict:
    if (
        not isinstance(value, Mapping)
        or value.get("role") != "dual_cone_prepared_model_projection"
        or value.get("field_status") != "not_solved"
        or value.get("source_status") != "not_requested"
    ):
        raise ValueError("dual-cone prepared model is not a source-free unsolved model")
    expected = plan_model_stage(
        value["geometry"], electric_field=value["electric_field"], clock=value["clock"], physics=value["physics"],
        placement=value.get("placement")
    )["projection"]
    if dict(value) != expected:
        raise ValueError("dual-cone prepared model identity differs")
    return expected



def render_model_stage_configuration(model: Mapping) -> str:
    """Project to the EXISTING source-free model_drive Lua consumer input."""
    from msplatform.adapters.simion.lua_serialization import lua_value

    document = require_model_projection(model)
    value = dict(
        schema_version=1,
        role="simion_model_drive",
        model_identity_sha256=document["identity_sha256"],
        clock=document["clock"],
        groups=document["native_drive_rows"],
    )
    return "return " + lua_value(value) + "\n"



def require_spatial_identity(spatial, model):
    """Verify the recorded native seven-electrode operator against its exact model."""
    if (
        not isinstance(spatial, dict)
        or spatial.get("role") != "dual_cone_fractional_spatial_identity"
        or spatial.get("electrode_ids") != list(ELECTRODE_IDS)
        or spatial.get("grid") != model["geometry"]["grid"]
        or spatial.get("geometry_identity_sha256") != model["geometry"]["identity_sha256"]
        or spatial.get("physics") != model["physics"]
        or _identity({key: value for key, value in spatial.items() if key != "identity_sha256"}) != spatial
    ):
        raise ValueError("saved basis spatial identity is incomplete or inconsistent")
    return spatial


def transport_refinement(numerics: Mapping) -> dict:
    """Resolve the selected explicit numerical policy before creating outputs."""
    pa = numerics["pa"]
    policy = pa["refine_policy"]
    if policy == "simion_refine_without_convergence_argument":
        if "convergence_v" in pa:
            raise ValueError("vendor-default refinement cannot carry a convergence override")
        return {"refine_policy": policy}
    if policy == "explicit_convergence":
        value = pa["convergence_v"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("explicit convergence_v must be positive and finite")
        return {"refine_policy": policy, "convergence_v": value}
    raise ValueError("unsupported explicit dual-cone refine_policy")



def _record_identity(record):
    from msplatform.io.manifest_records import validate_file_record

    value = validate_file_record(record, "dual-cone basis authority")
    if value["exists"] is not True or value["bytes"] <= 0:
        raise ValueError("basis authority must be an existing nonempty record")
    return dict(bytes=value["bytes"], sha256=value["sha256"].upper())


def plan_tracing_dependencies(collision_sds_records: Mapping) -> dict:
    """Project the official SDS inputs and native tracing operation sequence."""
    from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES

    if set(collision_sds_records) != set(SDS_FILES):
        raise ValueError("tracing requires the exact official five-file SDS closure")
    return dict(
        **_graph(["build_tracing_model", "verify_tracing_model", "fly"]),
        sds_source_identities={name: _record_identity(collision_sds_records[name]) for name in SDS_FILES},
    )



def require_field_numerics(model: Mapping, numerics: Mapping) -> dict:
    """Refine controls cannot silently redefine an already published raw domain."""
    geometry = model["geometry"]["numerics"]
    for name in ("cell_mm_xyz", "grid_points_xyz", "surface_enhancement", "symmetry"):
        if name in numerics["pa"] and numerics["pa"][name] != geometry["pa"][name]:
            raise ValueError("field numerics cannot redefine selected geometry " + name)
    if "workbench" in numerics and numerics["workbench"] != geometry["workbench"]:
        raise ValueError("field numerics cannot redefine selected geometry workbench")
    return transport_refinement(numerics)



def plan_fields_stage(
    model: Mapping, *, numerics: Mapping, raw_records: Mapping, implementation_records: Mapping, reused_spatial_identity: Mapping | None = None
) -> dict:
    """Bind only the source-independent spatial operator, not RF/gas/flight."""
    model = require_model_projection(model)
    if set(raw_records) != {"raw_geometry", "fractional_surface", "surface_witnesses"}:
        raise ValueError("field solve requires exact raw/surface/witness records")
    if set(implementation_records) != {"simion", "refiner", "auditor"}:
        raise ValueError("field solve requires actual tool/refiner/auditor identities")
    identity = _identity(
        dict(
            schema_version=1,
            role="dual_cone_fractional_spatial_identity",
            geometry_identity_sha256=model["geometry"]["identity_sha256"],
            electrode_ids=list(ELECTRODE_IDS),
            grid=model["geometry"]["grid"],
            physics=model["physics"],
            raw_geometry={name: _record_identity(row) for name, row in raw_records.items()},
            refinement=require_field_numerics(model, numerics),
            implementation={name: _record_identity(row) for name, row in implementation_records.items()},
        )
    )
    reuse_requested = reused_spatial_identity is not None
    if reuse_requested and reused_spatial_identity != identity:
        raise ValueError("saved basis differs from the selected actual spatial operator")
    ids = ["audit_fields"] if reuse_requested else ["materialize_geometry", "refine_fields", "audit_fields"]
    return dict(
        spatial_identity=identity,
        **_graph(ids),
        reuse_requested=reuse_requested,
        source_status="not_requested",
        sampled_particles=0,
        fly_calls=0,
    )
