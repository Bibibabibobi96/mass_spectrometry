"""Pure explicit pair registration, aperture and electrostatic/clock boundary agreement."""
import copy
import math
from typing import Any, Mapping
from msplatform.contracts.machine_contracts import ContractError,validate_schema
from msplatform.io.file_identity import canonical_json_sha256 as _canonical_sha256
from msplatform.assembly.port_mating import _dot,_norm,_subtract,_matrix_vector,_validate_rotation


def validate_selected_geometry_connections(plan, components, sources, poses):
    """Dispatch extra mechanical checks only for an actual selected connection."""
    selected = set(plan["scope"]["instance_ids"])
    selected_edges = set(plan["scope"]["connection_ids"])
    interfaces = plan["components"]
    links = {}
    for edge in plan["composition"]["connections"]:
        if edge["connection_id"] not in selected_edges:
            continue
        source, target = edge["upstream"], edge["downstream"]
        oa, mr = source["instance_id"], target["instance_id"]
        if (oa in selected and mr in selected and source["port_id"] == "axial_exit"
                and target["port_id"] == "accelerator_entry"
                and interfaces[oa]["component_id"] == "orthogonal_accelerator"
                and interfaces[mr]["component_id"] == "multi_reflection_tof"):
            if mr in links:
                raise ValueError("MR accelerator connection is ambiguous")
            links[mr] = oa
    if links:
        from .models.oa_mr import validate_oa_mr_mechanical_links

        validate_oa_mr_mechanical_links(links, interfaces, components, sources, poses)

def resolve_rf_ip_connection(plan: Mapping) -> tuple[str, str]:
    """Return the two physical instances of the selected continuous RF-IP assembly."""
    names = plan["scope"]["instance_ids"]
    kinds = {plan["components"][name]["component_id"]: name for name in names}
    if len(names) != 2 or set(kinds) != {"rf_multipole_ion_optics", "ion_processor"}:
        raise ValueError("IP geometry requires exactly one complete RF and one IP")
    rf, ip = kinds["rf_multipole_ion_optics"], kinds["ion_processor"]
    edges = plan["composition"]["connections"]
    if (len(edges) != 1
            or edges[0]["upstream"] != dict(instance_id=rf, port_id="mechanical_exit")
            or edges[0]["downstream"] != dict(instance_id=ip, port_id="guide_inlet")
            or edges[0]["coupling_mode"] != "monolithic_joint_solve"):
        raise ValueError("RF-IP requires the actual continuous mechanical connection")
    return rf, ip


def resolve_rf_oa_connection(plan: Mapping) -> tuple[str, str]:
    """Return the selected RF–OA pair with its actual continuous side-entry connection."""
    names = plan["scope"]["instance_ids"]
    kinds = {plan["components"][name]["component_id"]: name for name in names}
    if len(names) != 2 or set(kinds) != {"rf_multipole_ion_optics", "orthogonal_accelerator"}:
        raise ValueError("joint geometry requires exactly one RF and one OA")
    rf, oa = kinds["rf_multipole_ion_optics"], kinds["orthogonal_accelerator"]
    edges = plan["composition"]["connections"]
    if (len(edges) != 1
            or edges[0]["upstream"] != dict(instance_id=rf, port_id="mechanical_exit")
            or edges[0]["downstream"] != dict(instance_id=oa, port_id="side_entry")
            or edges[0]["coupling_mode"] != "monolithic_joint_solve"):
        raise ValueError("RF–OA requires its explicit mechanical exit to side-entry connection")
    return rf, oa


def _validate_transition_aperture(
    aperture: dict[str, Any],
    downstream_normal: list[float],
    angular_tolerance: float,
) -> float:
    width_axis = aperture["width_axis_downstream_frame"]
    height_axis = aperture["height_axis_downstream_frame"]
    for label, axis in (("width", width_axis), ("height", height_axis)):
        if abs(_norm(axis) - 1.0) > angular_tolerance:
            raise ContractError(f"transition aperture {label} axis is not a unit vector")
        if abs(_dot(axis, downstream_normal)) > angular_tolerance:
            raise ContractError(
                f"transition aperture {label} axis is not in the downstream mating plane"
            )
    if abs(_dot(width_axis, height_axis)) > angular_tolerance:
        raise ContractError("transition aperture in-plane axes are not orthogonal")
    return 0.5 * min(aperture["full_width_mm"], aperture["full_height_mm"])

def _validate_field_ownership(
    segments: list[dict[str, Any]], length_mm: float, tolerance_mm: float, mode: str
) -> None:
    if length_mm <= tolerance_mm:
        if segments:
            raise ContractError("zero-length connection cannot own a finite field segment")
        return
    if not segments:
        raise ContractError("field responsibility leaves the connection undefined")
    cursor = 0.0
    for segment in segments:
        start = segment["start_mm"]
        end = segment["end_mm"]
        if end <= start:
            raise ContractError("field ownership segment must have positive length")
        if abs(start - cursor) > tolerance_mm:
            relation = "overlap" if start < cursor else "gap"
            raise ContractError(f"field responsibility has a {relation}")
        cursor = end
    if abs(cursor - length_mm) > tolerance_mm:
        raise ContractError("field responsibility does not cover connector length")
    if mode in {"field_overlap", "monolithic_joint_solve"} and not any(
        segment["owner"] == "assembly" for segment in segments
    ):
        raise ContractError(f"{mode} requires assembly-owned field region")

def resolve_port_connection(profile,upstream_port,downstream_port,*,source_records):
    """Apply the original pair physical constraints to explicitly captured current sources."""
    validate_schema(profile,'connection_profile_v3.schema.json')
    validate_schema(upstream_port,'component_port_v4.schema.json')
    validate_schema(downstream_port,'component_port_v4.schema.json')
    upstream_ref = profile["upstream"]
    downstream_ref = profile["downstream"]
    for port, reference, direction, label in (
        (upstream_port, upstream_ref, "provided", "upstream"),
        (downstream_port, downstream_ref, "required", "downstream"),
    ):
        if port["direction"] != direction:
            raise ContractError(f"{label} port direction must be {direction}")
        if (
            port["component_id"] != reference["component_id"]
            or port["port_id"] != reference["port_id"]
        ):
            raise ContractError(f"{label} port identity differs from explicit selection")

    if upstream_port["state_contract"] != downstream_port["state_contract"]:
        raise ContractError("component particle-state contracts are incompatible")
    if (
        upstream_port["coordinate_frame"]["length_unit"]
        != downstream_port["coordinate_frame"]["length_unit"]
    ):
        raise ContractError("component port length units are incompatible")
    if upstream_port["clock"]["time_unit"] != downstream_port["clock"]["time_unit"]:
        raise ContractError("component port time units are incompatible")

    registration = profile["spatial_registration"]
    rotation = registration["rotation_upstream_to_downstream"]
    position_tolerance = registration["position_tolerance_mm"]
    angular_tolerance = registration["angular_tolerance_rad"]
    _validate_rotation(rotation, angular_tolerance)

    upstream_surface = upstream_port["mating_surface"]
    downstream_surface = downstream_port["mating_surface"]
    upstream_normal = upstream_surface["outward_normal"]
    downstream_normal = downstream_surface["outward_normal"]
    if abs(_norm(upstream_normal) - 1.0) > angular_tolerance:
        raise ContractError("upstream port normal is not a unit vector")
    if abs(_norm(downstream_normal) - 1.0) > angular_tolerance:
        raise ContractError("downstream port normal is not a unit vector")

    transformed_center = _matrix_vector(rotation, upstream_surface["center_mm"])
    transformed_center = [
        value + offset
        for value, offset in zip(
            transformed_center, registration["translation_mm"], strict=True
        )
    ]
    transformed_normal = _matrix_vector(rotation, upstream_normal)
    if _dot(transformed_normal, downstream_normal) > -math.cos(angular_tolerance):
        raise ContractError("mating surface normals are not opposed")

    separation = _subtract(downstream_surface["center_mm"], transformed_center)
    measured_gap = _dot(separation, transformed_normal)
    transverse = _subtract(
        separation, [measured_gap * component for component in transformed_normal]
    )
    if measured_gap < -position_tolerance:
        raise ContractError("downstream mating surface lies behind upstream port")
    if abs(measured_gap - registration["expected_gap_mm"]) > position_tolerance:
        raise ContractError("mating surface gap differs from connection profile")
    if _norm(transverse) > position_tolerance:
        raise ContractError("mating surface centers have transverse misalignment")
    if (
        abs(profile["connector"]["length_mm"] - measured_gap)
        > position_tolerance
    ):
        raise ContractError("connector length differs from mating surface gap")
    direct_mating = (
        registration["expected_gap_mm"] == 0.0
        and profile["connector"]["length_mm"] == 0.0
    )
    actual_gap = 0.0 if direct_mating else measured_gap

    transition_aperture = profile["transition_aperture"]
    transition_clear_radius = _validate_transition_aperture(
        transition_aperture,
        downstream_normal,
        angular_tolerance,
    )
    effective_radius = min(
        upstream_surface["aperture_radius_mm"],
        downstream_surface["aperture_radius_mm"],
        transition_clear_radius,
    )
    if effective_radius + position_tolerance < profile["minimum_clear_radius_mm"]:
        raise ContractError("connection aperture is below the required clear radius")

    potential = profile["potential_alignment"]
    actual_step = downstream_surface["potential_V"] - upstream_surface["potential_V"]
    if potential["mode"] == "continuous":
        if abs(actual_step) > potential["tolerance_V"]:
            raise ContractError("undeclared potential step between component ports")
    elif abs(actual_step - potential["declared_step_V"]) > potential["tolerance_V"]:
        raise ContractError("actual potential step differs from declared step")

    clock = profile["clock_alignment"]
    same_origin = upstream_port["clock"]["origin_id"] == downstream_port["clock"]["origin_id"]
    if clock["mode"] == "same_origin":
        if not same_origin or abs(clock["offset_s"]) > 0:
            raise ContractError("same_origin clock alignment is inconsistent")
    elif same_origin and abs(clock["offset_s"]) > 0:
        raise ContractError("declared clock offset conflicts with identical origins")

    _validate_field_ownership(
        profile["field_ownership_segments"],
        profile["connector"]["length_mm"],
        position_tolerance,
        profile["coupling_mode"],
    )
    segments = profile["field_ownership_segments"]
    if segments:
        if (
            upstream_port["field_boundary"]["field_reaches_surface"]
            and segments[0]["owner"] not in {"upstream", "assembly"}
        ):
            raise ContractError("upstream field responsibility is missing at its port")
        if (
            downstream_port["field_boundary"]["field_reaches_surface"]
            and segments[-1]["owner"] not in {"downstream", "assembly"}
        ):
            raise ContractError("downstream field responsibility is missing at its port")

    resolved = {
        "schema_version": 3,
        "role": "validated_port_connection",
        "assembly_definition_id": profile["assembly_definition_id"],
        "selection": {
            "upstream_component_id": upstream_ref["component_id"],
            "upstream_port_id": upstream_ref["port_id"],
            "downstream_component_id": downstream_ref["component_id"],
            "downstream_port_id": downstream_ref["port_id"],
            "connection_profile_id": profile["connection_profile_id"],
        },
        "sources": {"profile_sha256":_canonical_sha256(profile),**copy.deepcopy(source_records)},
        "coupling_mode": profile["coupling_mode"],
        "spatial_registration": {
            **copy.deepcopy(registration),
            "actual_gap_mm": actual_gap,
            "transformed_upstream_normal": transformed_normal,
        },
        "connector": copy.deepcopy(profile["connector"]),
        "port_geometry": {
            "upstream": {
                "coordinate_frame": copy.deepcopy(upstream_port["coordinate_frame"]),
                "mating_surface": copy.deepcopy(upstream_surface),
                "clock": copy.deepcopy(upstream_port["clock"]),
            },
            "downstream": {
                "coordinate_frame": copy.deepcopy(downstream_port["coordinate_frame"]),
                "mating_surface": copy.deepcopy(downstream_surface),
                "clock": copy.deepcopy(downstream_port["clock"]),
            },
        },
        "transition_aperture": {
            "shape": transition_aperture["shape"],
            "coordinate_frame_id": downstream_port["coordinate_frame"]["frame_id"],
            "center_mm": copy.deepcopy(downstream_surface["center_mm"]),
            "surface_normal": copy.deepcopy(downstream_normal),
            "full_width_mm": transition_aperture["full_width_mm"],
            "full_height_mm": transition_aperture["full_height_mm"],
            "width_axis": copy.deepcopy(
                transition_aperture["width_axis_downstream_frame"]
            ),
            "height_axis": copy.deepcopy(
                transition_aperture["height_axis_downstream_frame"]
            ),
        },
        "effective_clear_radius_mm": effective_radius,
        "potential_alignment": {
            **copy.deepcopy(potential),
            "actual_step_V": actual_step,
        },
        "clock_alignment": copy.deepcopy(clock),
        "field_ownership_segments": copy.deepcopy(profile["field_ownership_segments"]),
        "compatibility": {
            "status": "pass",
            "checks": [
                "explicit_selection",
                "state_contract",
                "coordinate_units",
                "mating_normals",
                "surface_gap",
                "transition_aperture_geometry",
                "clear_aperture",
                "potential_alignment",
                "clock_alignment",
                "field_responsibility",
            ],
        },
    }
    validate_schema(resolved, "port_connection_validation.schema.json")
    return resolved
