"""Pure original two-zone OA focus design from explicit component and release contracts."""
from __future__ import annotations

from dataclasses import dataclass
import copy
import json
import math
from typing import Any,Mapping

from msplatform.contracts.particle_physics import speed_m_s_from_kinetic_energy_ev
from msplatform.particle_release.release import validate_release_spec
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import accelerator_state,time_to_plane_s
from msplatform.components.orthogonal_accelerator.focus_campaign import validate_campaign
from msplatform.components.orthogonal_accelerator.two_zone_geometry import validate_geometry_profile,resolve_closed_two_zone_geometry,ClosedTwoZoneGeometry


class FocusDesignError(ValueError):
    """The explicit inputs cannot form one original two-zone focus design."""


_REQUEST_KEYS = {
    "schema_version", "role", "consumer_project_id", "geometry_profile_id",
    "time_focus", "numerics", "acceptance", "simion_projection",
}

def validate_focus_request(value: dict[str, Any]) -> dict[str, Any]:
    if (not isinstance(value, dict) or set(value) != _REQUEST_KEYS
            or value["schema_version"] != 1
            or value["role"] != "orthogonal_accelerator_component_focus_request"
            or not isinstance(value["consumer_project_id"], str)
            or not value["consumer_project_id"]):
        raise FocusDesignError("OA focus request has missing or unknown fields")
    if not isinstance(value["numerics"], dict) or set(value["numerics"]) != {"trajectory_quality", "maximum_step_us", "mesh_mm_per_gu"}:
        raise FocusDesignError("OA focus requires explicit PA mesh numerical input")
    return value

def validate_focus_release(value: dict[str, Any]) -> dict[str, Any]:
    try:
        validate_release_spec(value)
    except ValueError as error:
        raise FocusDesignError('OA focus release specification is invalid') from error
    if value["frame_id"] != "orthogonal_accelerator_exit_origin_v1":
        raise FocusDesignError("OA focus release must use the accelerator exit-origin frame")
    if value["particle_count"] != 100:
        raise FocusDesignError("OA focus requires exactly N=100 release states")
    if value["geometry"]["shape"] != "cylinder":
        raise FocusDesignError("OA focus requires a cylindrical release")
    return value

def _number(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise FocusDesignError(f"{label} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise FocusDesignError(f"{label} must be finite") from error
    if not math.isfinite(result):
        raise FocusDesignError(f"{label} must be finite")
    return result

def _place_release_at_first_gap_center(request: dict[str, Any], release: dict[str, Any], *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    """Provider owns the axial source position; consumers supply only its envelope."""
    resolved = json.loads(json.dumps(release))
    profile = geometry_profile
    resolved["geometry"]["center_mm"][2] = float(profile["gap_2_mm"]) + float(profile["gap_1_mm"]) / 2.0
    return resolved

def _operating_point(request: dict[str, Any], release: dict[str, Any], *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    """Derive the profile-sized Fast-Adjust voltage vector."""
    focus = request["time_focus"]
    if not isinstance(focus, dict) or set(focus) != {
        "final_energy_per_charge_v", "focus_plane_offset_from_exit_mm",
        "gap1_voltage_drop_bounds_v",
    }:
        raise FocusDesignError("OA focus time_focus is invalid")
    energy = _number(focus["final_energy_per_charge_v"], "final_energy_per_charge_v")
    offset = _number(focus["focus_plane_offset_from_exit_mm"], "focus_plane_offset_from_exit_mm")
    bounds = focus["gap1_voltage_drop_bounds_v"]
    if energy <= 0.0 or offset > 0.0 or not isinstance(bounds, list) or len(bounds) != 2:
        raise FocusDesignError("OA focus time_focus bounds are invalid")
    lower, upper = (_number(value, "gap1 voltage-drop bound") for value in bounds)
    if not 0.0 < lower < upper:
        raise FocusDesignError("OA focus time_focus voltage bounds are invalid")
    profile = geometry_profile
    gap1, gap2 = float(profile["gap_1_mm"]), float(profile["gap_2_mm"])
    ring_count = int(profile["ring_count"])
    center_z = _number(release["geometry"]["center_mm"][2], "release centre z")
    release_position = gap1 + gap2 - center_z
    if not 0.0 < release_position < gap1:
        raise FocusDesignError("release centre is outside provider first acceleration gap")
    target = -offset

    def state_for(drop: float):
        repeller = energy + drop * release_position / gap1
        grid1 = repeller - drop
        return accelerator_state(repeller, grid1, gap1, gap2, exit_v=0.0,
                                 release_position_mm=release_position,
                                 require_downstream_focus=False, zero_tolerance_mm=0.0)

    # A small deterministic bracket scan avoids assuming the caller's old
    # voltage point.  The first physical root is the only candidate in this
    # design; no trial PA or flight is needed to derive it.
    previous_drop, previous_value = lower, state_for(lower).first_order_focus_drift_mm - target
    root: float | None = lower if previous_value == 0.0 else None
    if root is None:
        for index in range(1, 201):
            candidate = lower + (upper - lower) * index / 200.0
            value = state_for(candidate).first_order_focus_drift_mm - target
            if value == 0.0 or previous_value * value < 0.0:
                left, right = previous_drop, candidate
                for _ in range(100):
                    middle = (left + right) / 2.0
                    middle_value = state_for(middle).first_order_focus_drift_mm - target
                    if abs(middle_value) <= 1.0e-10:
                        left = right = middle
                        break
                    if previous_value * middle_value <= 0.0:
                        right = middle
                    else:
                        left, previous_value = middle, middle_value
                root = (left + right) / 2.0
                break
            previous_drop, previous_value = candidate, value
    if root is None:
        raise FocusDesignError("provider time-focus voltage root is not bracketed")
    state = state_for(root)
    voltages = [0.0, state.repeller_relative_v, state.intermediate_relative_v, 0.0]
    voltages.extend(
        state.intermediate_relative_v * index / (ring_count + 1)
        for index in range(ring_count, 0, -1)
    )
    sampling, species, geometry = release["sampling"], release["species"], release["geometry"]
    transverse_speed = speed_m_s_from_kinetic_energy_ev(
        _number(species["mass_amu"], "release mass"),
        _number(sampling["kinetic_energy"]["center_ev"], "release kinetic energy"),
    ) * _number(sampling["nominal_direction"][1], "release nominal y direction")
    transit_s = time_to_plane_s(
        state.nominal_energy_per_charge_v,
        _number(species["mass_amu"], "release mass") / abs(_number(species["charge_state"], "release charge state")),
        state.intermediate_relative_v, state.field1_v_per_mm, state.field2_v_per_mm, -offset,
    )
    instance_center_y = _number(geometry["center_mm"][1], "release centre y") + transverse_speed * transit_s * 500.0
    return {"acceleration_direction": "-z", "focus_plane_offset_from_exit_mm": offset,
            "electrode_voltages_v": voltages, "instance_center_y_mm": instance_center_y,
            "finite_3d_gain_correction_v": 0.0}


def design_focus(request: dict[str, Any], release: dict[str, Any], *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    request=validate_focus_request(copy.deepcopy(request))
    release=validate_focus_release(copy.deepcopy(release))
    profile=dict(validate_geometry_profile(geometry_profile))
    resolved=_place_release_at_first_gap_center(request,release,geometry_profile=profile)
    campaign=dict(schema_version=1,role='orthogonal_accelerator_component_focus_campaign',
        geometry_profile_id=request['geometry_profile_id'],release_spec=resolved,
        operating_point=_operating_point(request,resolved,geometry_profile=profile),
        numerics={key:request['numerics'][key] for key in ('trajectory_quality','maximum_step_us')},
        acceptance=request['acceptance'],simion_projection=request['simion_projection'])
    validate_campaign(campaign,geometry_profile=profile)
    return dict(schema_version=1,role='orthogonal_accelerator_focus_design',status='derived',
        consumer_project_id=request['consumer_project_id'],campaign=campaign,
        mesh_mm_per_gu=copy.deepcopy(request['numerics']['mesh_mm_per_gu']),
        release_cache_effect='run_only_unless_the_provider_plan_changes_from_the_release_cylinder_envelope_or_first_gap_placement')



class ComponentFocusPAPlanError(ValueError):
    """Raised when the focus campaign cannot define one numerical PA."""

def _positive(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise ComponentFocusPAPlanError(f"{label} must be positive")
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ComponentFocusPAPlanError(f"{label} must be positive") from error
    if not math.isfinite(result) or result <= 0.0:
        raise ComponentFocusPAPlanError(f"{label} must be positive")
    return result

def _ceil_mesh(value: float, mesh: float) -> float:
    return math.ceil((value - 1e-12) / mesh) * mesh

def validate_focus_seed(campaign: dict[str, Any], layout: dict[str, Any]) -> dict[str, float]:
    """Bind the exit-frame source and profile-sized PA voltages to the 1-D seed."""
    geometry = campaign["release_spec"]["geometry"]
    source_center = float(geometry["center_mm"][2])
    source_half_height = float(geometry["height_mm"]) / 2.0
    gap_1, gap_2 = float(layout["gap_1_mm"]), float(layout["gap_2_mm"])
    if not gap_2 < source_center - source_half_height < source_center + source_half_height < gap_2 + gap_1:
        raise ComponentFocusPAPlanError("campaign source cylinder is outside provider first acceleration gap")
    release_position = gap_1 + gap_2 - source_center
    voltages = [float(value) for value in campaign["operating_point"]["electrode_voltages_v"]]
    ring_count = int(layout["ring_count"])
    if len(voltages) != 4 + ring_count:
        raise ComponentFocusPAPlanError("campaign voltage count differs from the geometry profile")
    # The authored finite-3D gain correction shifts repeller and grid1
    # together.  Validate the unchanged one-dimensional seed before that
    # explicit correction; keep the actual applied voltages for the model and
    # for the separate ring-interpolation check below.
    correction = float(campaign["operating_point"]["finite_3d_gain_correction_v"])
    state = accelerator_state(
        voltages[1] - correction, voltages[2] - correction, gap_1, gap_2,
        exit_v=voltages[3], release_position_mm=release_position,
    )
    expected_focus = -float(campaign["operating_point"]["focus_plane_offset_from_exit_mm"])
    # The operating seed is deliberately published to 0.1 microvolt precision.
    # That finite decimal form moves an exit-plane first-order root by about
    # 4e-9 mm, so retain it while rejecting material focus-plane drift.
    if not math.isclose(state.first_order_focus_drift_mm, expected_focus, rel_tol=0.0, abs_tol=1.0e-8):
        raise ComponentFocusPAPlanError("campaign first-gap voltages do not reproduce the declared time-focus plane")
    for index, voltage in enumerate(voltages[4:], 1):
        expected_ring = voltages[2] + (voltages[3] - voltages[2]) * index / (ring_count + 1)
        if not math.isclose(voltage, expected_ring, rel_tol=0.0, abs_tol=1.0e-9):
            raise ComponentFocusPAPlanError("campaign second-region rings do not linearly interpolate grid1 to exit")
    return {"source_center_exit_mm": source_center, "release_position_from_repeller_mm": release_position,
            "first_order_focus_drift_mm": state.first_order_focus_drift_mm,
            "nominal_energy_per_charge_v": state.nominal_energy_per_charge_v}


@dataclass(frozen=True)
class PreparedFocusGeometry:
    geometry: ClosedTwoZoneGeometry
    requirements: Mapping[str,Any]
    numerical_domain: Mapping[str,Any]
    theory_seed: Mapping[str,float]
    electrode_count: int


def prepare_focus_geometry(campaign: Mapping[str,Any], *, geometry_profile: Mapping[str,float|int], mesh_mm_per_gu: list[float]) -> PreparedFocusGeometry:
    """Resolve the same physical two-zone source, seed and numerical envelope before native projection."""
    campaign = validate_campaign(copy.deepcopy(dict(campaign)), geometry_profile=geometry_profile)
    projection = campaign["simion_projection"]
    required = {
        "source_frame", "workbench_mapping", "local_pa_span_mm", "iob_origin_rule",
        "local_exit_z_mm", "semantics", "focus_plane_padding_mm", "positive_z_enclosure_padding_mm",
    }
    if set(projection) != required:
        raise ComponentFocusPAPlanError("component focus projection must declare both numerical paddings")
    span = projection["local_pa_span_mm"]
    if not isinstance(span, list) or len(span) != 3:
        raise ComponentFocusPAPlanError("component focus transverse PA span is invalid")
    mesh = mesh_mm_per_gu
    if not isinstance(mesh, list) or len(mesh) != 3:
        raise ComponentFocusPAPlanError("component focus PA mesh is invalid")
    declared_spans = [_positive(value, "PA span") for value in span]
    mesh_xyz = [_positive(value, "PA mesh") for value in mesh]
    profile = geometry_profile
    # The provider derives transverse PA extents from its closed grounded shell,
    # retaining one mesh cell on either side.  Consumers cannot waste cache
    # capacity by prescribing a larger numerical aperture.
    spans = [
        _ceil_mesh(float(profile["guard_outer_width_x_mm"]) + 2.0 * mesh_xyz[0], mesh_xyz[0]),
        _ceil_mesh(float(profile["guard_outer_height_y_mm"]) + 2.0 * mesh_xyz[1], mesh_xyz[1]),
        declared_spans[2],
    ]
    focus_padding = _positive(projection["focus_plane_padding_mm"], "focus-plane padding")
    enclosure_padding = _positive(projection["positive_z_enclosure_padding_mm"], "positive-z enclosure padding")
    focus_offset = float(campaign["operating_point"]["focus_plane_offset_from_exit_mm"])
    if not math.isfinite(focus_offset) or focus_offset > 0.0:
        raise ComponentFocusPAPlanError("focus plane must be at or downstream of the exit")
    local_exit = focus_padding - focus_offset
    declared_exit = _positive(projection["local_exit_z_mm"], "declared local exit")
    if not math.isclose(declared_exit, local_exit, rel_tol=0.0, abs_tol=1e-9):
        raise ComponentFocusPAPlanError("declared local exit differs from focus-plane-derived placement")
    # Read the provider-owned profile once: neither the consumer campaign nor
    # the numerical plan may carry a duplicate physical repeller position.
    repeller_to_exit_mm = float(profile["gap_1_mm"]) + float(profile["gap_2_mm"])
    release_geometry = campaign["release_spec"]["geometry"]
    source_radius = float(release_geometry["radius_mm"])
    source_height = float(release_geometry["height_mm"])
    qualified_radius = float(profile["qualified_source_envelope_radius_mm"])
    qualified_height = float(profile["qualified_source_envelope_height_mm"])
    if source_radius > qualified_radius or source_height > qualified_height:
        raise ComponentFocusPAPlanError(
            "campaign source exceeds the geometry profile's qualified source envelope"
        )
    # The PA is a hardware asset, not a source-specific artifact.  Compile and
    # cache it against the profile's qualified envelope so a smaller release or
    # a changed source position does not create an identical new PA family.
    requirements = {
        "schema_version": 1,
        "role": "orthogonal_accelerator_two_zone_requirements",
        "variant_id": "two_zone", "acceleration_direction": "-z",
        "source_cylinder": {"radius_mm": qualified_radius, "height_mm": qualified_height},
        "focus": {"mode": "two_zone_time_focus", "focus_plane": "component_focus_plane"},
        "compaction": {"axes": ["y", "z"], "objective": "minimize_subject_to_focus"},
        "local_pa": {"span_mm": [spans[0], spans[1], 1.0], "mesh_mm_per_gu": mesh_xyz,
                     "exit_z_mm": local_exit, "margin_z_mm": enclosure_padding},
        "placement": {"focus_y_mm": 0.0, "global_repeller_z_mm": repeller_to_exit_mm,
                      "global_exit_z_mm": 0.0},
    }
    # This derives the sealed enclosure length directly from the provider
    # profile. It avoids compiling any placeholder PA domain (such as 1000 mm)
    # whose size could otherwise leak into identity or build evidence.
    static_axial_length = sum(float(profile[key]) for key in (
        "gap_1_mm", "gap_2_mm", "repeller_thickness_z_mm", "rear_gap_mm", "guard_wall_thickness_mm"
    ))
    minimum_z = static_axial_length + local_exit + enclosure_padding
    resolved_span_z = _ceil_mesh(minimum_z, mesh_xyz[2])
    requirements["local_pa"]["span_mm"][2] = resolved_span_z
    declared_span_z = declared_spans[2]
    if not math.isclose(declared_span_z, resolved_span_z, rel_tol=0.0, abs_tol=1e-9):
        raise ComponentFocusPAPlanError("declared PA z span differs from focus-plane-derived numerical domain")
    geometry = resolve_closed_two_zone_geometry(requirements, geometry_profile_id=campaign["geometry_profile_id"], geometry_profile=profile)
    focus_local = local_exit + focus_offset
    if focus_local < focus_padding - 1e-9 or focus_local <= 0.0:
        raise ComponentFocusPAPlanError("derived focus plane is outside the PA")
    theory_seed = validate_focus_seed(campaign, dict(gap_1_mm=geometry.gap_1_mm,gap_2_mm=geometry.gap_2_mm,ring_count=len(geometry.rings)))
    electrode_count = 4 + int(profile["ring_count"])
    physical_span = [spans[0], spans[1], resolved_span_z]
    domain=dict(span_mm=physical_span,mesh_mm_per_gu=mesh_xyz,
        focus_plane_local_z_mm=focus_local,focus_plane_padding_mm=focus_padding,
        positive_z_enclosure_padding_mm=enclosure_padding,local_exit_z_mm=local_exit)
    return PreparedFocusGeometry(geometry,requirements,domain,theory_seed,electrode_count)



def focus_observation_planes(campaign,domain):
    offset=campaign['operating_point']['focus_plane_offset_from_exit_mm']
    if not math.isclose(domain['focus_plane_local_z_mm']-domain['local_exit_z_mm'],offset,rel_tol=0.,abs_tol=1e-9):
        raise ValueError('focus author plane differs from its compiled plan')
    return dict(frame_id='orthogonal_accelerator_exit_origin_v1',component_id='oa',exit_z_mm=0.,
        focus_z_mm=float(offset),direction='negative_z')



def authenticated_focus_model_facts(campaign,profile,model_document,*,campaign_record,model_sha256,composition,clock):
    """Project explicit physical model facts after caller-owned source/model authentication."""
    point=campaign['operating_point'];release=campaign['release_spec']
    gap1=float(profile['gap_1_mm']);gap2=float(profile['gap_2_mm'])
    release_from_repeller=gap1+gap2-float(release['geometry']['center_mm'][2])
    groups=model_document['drive']['groups']['oa']
    names=['repeller','intermediate_grid_1','exit_grid',
           *(f'ring_{index:04d}' for index in range(1,int(profile['ring_count'])+1))]
    if any(name not in groups or groups[name].get('kind')!='static' for name in names):
        raise ValueError('focus model lacks its explicit static electrode drive')
    voltages=[float(groups[name]['voltage_v']) for name in names]
    return dict(schema_version=1,role='oa_focus_authenticated_model_facts',
        campaign_sha256=campaign_record['sha256'],model_sha256=model_sha256,
        geometry=dict(acceleration_direction='-z',gap_1_mm=gap1,gap_2_mm=gap2,
            repeller_to_exit_mm=gap1+gap2,release_position_in_gap_1_mm=release_from_repeller,
            ring_count=int(profile['ring_count']),aperture_height_y_mm=float(profile['aperture_height_y_mm']),
            geometry_profile_id=campaign['geometry_profile_id']),
        composition=copy.deepcopy(composition),drive=copy.deepcopy(model_document['drive']),
        clock=copy.deepcopy(clock),release_spec=copy.deepcopy(release),
        endpoint_voltages_v=voltages[:3],ring_voltages_v=voltages[3:],
        instance_center_y_mm=float(point['instance_center_y_mm']))
