"""Solver-neutral stationary-field sampling and diagnostic comparison.

The module defines one narrow CSV boundary shared by multipole field solvers.
It neither launches a solver nor applies project acceptance thresholds.
Coordinates use the resolved design's canonical frame and millimetres; field
outputs use volts and volts per metre.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.components.rf_multipole.interface_geometry import transport_observations
from msplatform.contracts import rf_stationary_samples as _contract


_PLAN_KEYS = {
    "schema_version", "role", "coordinate_id", "units",
    "axial_sampling", "cross_section_sampling", "bvp", "potential_reference",
}
_AXIAL_KEYS = {"uniform_range", "uniform_sample_count", "named_plane_ids"}
_CROSS_SECTION_KEYS = {
    "rod_inward_clear_radius_fractions", "azimuth_count",
}
_NAMED_PLANE_PATHS = {
    "source_release_plane": "sampling_observations.release_plane_z_mm",
    "entrance_aperture_plate_upstream_face":
        "interfaces_mm.entrance.aperture_plate_upstream_face_z_mm",
    "entrance_aperture_plate_downstream_face":
        "interfaces_mm.entrance.aperture_plate_downstream_face_z_mm",
    "entrance_connector_upstream_face":
        "interfaces_mm.entrance.connector_upstream_face_z_mm",
    "entrance_connector_downstream_face":
        "interfaces_mm.entrance.connector_downstream_face_z_mm",
    "rod_entrance": "geometry_mm.rod_z_min",
    "rod_exit": "geometry_mm.rod_z_max",
    "exit_aperture_plate_upstream_face":
        "interfaces_mm.exit.aperture_plate_upstream_face_z_mm",
    "exit_aperture_plate_downstream_face":
        "interfaces_mm.exit.aperture_plate_downstream_face_z_mm",
    "exit_aperture_crossing_plane":
        "interfaces_mm.exit.aperture_crossing_plane_z_mm",
    "exit_connector_upstream_face":
        "interfaces_mm.exit.connector_upstream_face_z_mm",
    "exit_connector_downstream_face":
        "interfaces_mm.exit.connector_downstream_face_z_mm",
    "canonical_handoff_plane": "sampling_observations.handoff_plane_z_mm",
    "near_interface_census_plane": "sampling_observations.census_plane_z_mm",
}


def _positive_integer(value: Any, label: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise _contract.StationaryFieldContractError(
            f"{label} must be an integer greater than or equal to {minimum}"
        )
    return value


def _nested_number(
    document: Mapping[str, Any], path: str, label: str
) -> float:
    value: Any = document
    for component in path.split("."):
        value = _contract._require_mapping(value, label).get(component)
    return _contract._finite_number(value, label)


def _validate_resolved_design(
    resolved_design: Mapping[str, Any],
) -> tuple[Mapping[str, Any], float]:
    if resolved_design.get("schema_version") != 3:
        raise _contract.StationaryFieldContractError(
            "resolved design schema_version must be 3"
        )
    if resolved_design.get("role") != "multipole_resolved_design_do_not_edit":
        raise _contract.StationaryFieldContractError(
            "resolved design role is not canonical multipole resolved design"
        )
    units = _contract._require_mapping(resolved_design.get("units"), "resolved units")
    if units.get("length") != "mm":
        raise _contract.StationaryFieldContractError(
            "resolved design length unit must be mm"
        )
    coordinate = _contract._require_mapping(
        resolved_design.get("coordinate"), "resolved coordinate"
    )
    if (
        not isinstance(coordinate.get("coordinate_id"), str)
        or not coordinate["coordinate_id"]
        or coordinate.get("axial_axis") != "+z"
    ):
        raise _contract.StationaryFieldContractError(
            "resolved coordinate must provide coordinate_id and +z axial_axis"
        )
    geometry = _contract._require_mapping(
        resolved_design.get("geometry_mm"), "resolved geometry_mm"
    )
    rod_array = _contract._require_mapping(
        geometry.get("rod_array"), "resolved geometry_mm.rod_array"
    )
    rods = rod_array.get("rods")
    if not isinstance(rods, list) or not rods:
        raise _contract.StationaryFieldContractError(
            "resolved geometry must contain a nonempty round-rod array"
        )
    inward_radii: list[float] = []
    for index, rod_value in enumerate(rods):
        rod = _contract._require_mapping(rod_value, f"rod {index}")
        center_x = _contract._finite_number(rod.get("center_x_mm"), "rod center_x_mm")
        center_y = _contract._finite_number(rod.get("center_y_mm"), "rod center_y_mm")
        radius = _contract._finite_number(rod.get("radius_mm"), "rod radius_mm")
        inward_radius = math.hypot(center_x, center_y) - radius
        if radius <= 0 or inward_radius <= 0:
            raise _contract.StationaryFieldContractError(
                "each rod must have positive radius and inward clear radius"
            )
        inward_radii.append(inward_radius)
    clear_radius = min(inward_radii)
    r0 = _contract._finite_number(
        geometry.get("inscribed_radius_r0"),
        "geometry_mm.inscribed_radius_r0",
    )
    if not math.isclose(clear_radius, r0, rel_tol=1e-12, abs_tol=1e-12):
        raise _contract.StationaryFieldContractError(
            "rod inward clear radius differs from inscribed_radius_r0"
        )
    return coordinate, clear_radius


def validate_stationary_bvp(
    resolved_design: Mapping[str, Any], sampling_plan: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """Bind the supported bare-multipole stationary BVP to frozen science."""
    geometry = _contract._require_mapping(resolved_design.get("geometry_mm"), "resolved geometry_mm")
    enclosure = _contract._require_mapping(geometry.get("enclosure"), "resolved enclosure")
    axial = resolved_design.get("axial_drive", {})
    if enclosure.get("model") != "bare" or axial.get("topology", "none") != "none":
        raise _contract.StationaryFieldContractError(
            "stationary comparison currently requires a bare unsegmented multipole"
        )
    domain = _contract._require_mapping(geometry.get("numerical_domain"), "resolved numerical domain")
    for key in ("radius_mm", "z_min_mm", "z_max_mm"):
        _contract._finite_number(domain.get(key), "numerical_domain." + key)
    bvp = _contract._require_mapping(sampling_plan.get("bvp"), "sampling plan BVP")
    _contract._require_exact_keys(bvp, {"domain", "exterior", "electrode_voltages_v_by_group"}, "sampling plan BVP")
    if (bvp.get("domain") != "resolved_design.geometry_mm.numerical_domain"
            or bvp.get("exterior") != "zero_normal_electric_field"
            or sampling_plan.get("potential_reference") != "zero_mean_conductor_voltage"):
        raise _contract.StationaryFieldContractError("stationary BVP domain, exterior, or potential reference differs")
    rods = _contract._require_mapping(geometry.get("rod_array"), "resolved rod array").get("rods")
    if not isinstance(rods, list) or not rods:
        raise _contract.StationaryFieldContractError("stationary BVP requires the resolved rods")
    groups = {str(row.get("electrode_group")) for row in rods}
    if groups != {"1", "2"}:
        raise _contract.StationaryFieldContractError("stationary BVP requires exactly two conductor groups")
    cases = _contract._require_mapping(bvp.get("electrode_voltages_v_by_group"), "BVP electrode cases")
    _contract._require_exact_keys(cases, set(_contract.FIELD_CASES), "BVP electrode cases")
    result = {}
    for field_case in _contract.FIELD_CASES:
        values = _contract._require_mapping(cases.get(field_case), "BVP " + field_case)
        if set(values) != groups:
            raise _contract.StationaryFieldContractError("BVP conductor groups differ from resolved rods")
        actual = {key: _contract._finite_number(value, "BVP conductor voltage") for key, value in values.items()}
        expected = ({key: 100.0 * (3 - 2 * int(key)) for key in groups} if field_case == "differential"
                    else {key: 0.0 for key in groups})
        if actual != expected:
            raise _contract.StationaryFieldContractError("BVP electrode voltages differ from the finite3D stationary cases")
        result[field_case] = {"domain": json.loads(json.dumps(domain)),
            "exterior": bvp["exterior"], "electrode_voltages_v_by_group": actual}
    drive = resolved_design.get("drive", {})
    if _contract._finite_number(drive.get("common_mode_offset_V", 0.0), "common mode offset") != 0.0:
        raise _contract.StationaryFieldContractError("stationary comparison requires zero static common mode")
    return result


def _validate_sampling_plan(
    sampling_plan: Mapping[str, Any],
    coordinate_id: str,
) -> tuple[int, tuple[str, ...], tuple[float, ...], int]:
    _contract._require_exact_keys(sampling_plan, _PLAN_KEYS, "sampling plan")
    if (
        sampling_plan.get("schema_version") != 1
        or sampling_plan.get("role")
        != "multipole_stationary_field_sampling_plan"
    ):
        raise _contract.StationaryFieldContractError(
            "sampling plan schema_version or role differs"
        )
    if sampling_plan.get("coordinate_id") != coordinate_id:
        raise _contract.StationaryFieldContractError(
            "sampling plan coordinate_id differs from resolved design"
        )
    units = _contract._require_mapping(sampling_plan.get("units"), "sampling plan units")
    _contract._require_exact_keys(units, set(_contract.SAMPLE_UNITS), "sampling plan units")
    if dict(units) != _contract.SAMPLE_UNITS:
        raise _contract.StationaryFieldContractError(
            "sampling plan units must be mm, V, and V/m"
        )
    axial = _contract._require_mapping(
        sampling_plan.get("axial_sampling"), "axial_sampling"
    )
    _contract._require_exact_keys(axial, _AXIAL_KEYS, "axial_sampling")
    if axial.get("uniform_range") != "rod_span":
        raise _contract.StationaryFieldContractError(
            "axial_sampling.uniform_range must be rod_span"
        )
    uniform_count = _positive_integer(
        axial.get("uniform_sample_count"),
        "axial_sampling.uniform_sample_count",
        2,
    )
    plane_values = axial.get("named_plane_ids")
    if not isinstance(plane_values, list) or not plane_values:
        raise _contract.StationaryFieldContractError(
            "axial_sampling.named_plane_ids must be a nonempty list"
        )
    if any(not isinstance(value, str) for value in plane_values):
        raise _contract.StationaryFieldContractError(
            "each named_plane_ids value must be a string"
        )
    plane_ids = tuple(plane_values)
    if len(set(plane_ids)) != len(plane_ids):
        raise _contract.StationaryFieldContractError(
            "axial_sampling.named_plane_ids contains duplicates"
        )
    unknown_planes = sorted(set(plane_ids) - set(_NAMED_PLANE_PATHS))
    if unknown_planes:
        raise _contract.StationaryFieldContractError(
            f"unknown named_plane_ids values: {unknown_planes}"
        )
    cross_section = _contract._require_mapping(
        sampling_plan.get("cross_section_sampling"),
        "cross_section_sampling",
    )
    _contract._require_exact_keys(
        cross_section, _CROSS_SECTION_KEYS, "cross_section_sampling"
    )
    fraction_values = cross_section.get(
        "rod_inward_clear_radius_fractions"
    )
    if not isinstance(fraction_values, list) or not fraction_values:
        raise _contract.StationaryFieldContractError(
            "rod_inward_clear_radius_fractions must be a nonempty list"
        )
    fractions = tuple(
        _contract._finite_number(value, "rod inward clear radius fraction")
        for value in fraction_values
    )
    if any(value < 0 or value >= 1 for value in fractions):
        raise _contract.StationaryFieldContractError(
            "rod inward clear radius fractions must be in [0, 1)"
        )
    if any(
        right <= left for left, right in zip(fractions, fractions[1:])
    ):
        raise _contract.StationaryFieldContractError(
            "rod inward clear radius fractions must be strictly increasing"
        )
    azimuth_count = _positive_integer(
        cross_section.get("azimuth_count"),
        "cross_section_sampling.azimuth_count",
        1,
    )
    ordered_planes = tuple(
        plane_id
        for plane_id in _NAMED_PLANE_PATHS
        if plane_id in set(plane_ids)
    )
    return uniform_count, ordered_planes, fractions, azimuth_count


def _axial_samples(
    resolved_design: Mapping[str, Any],
    uniform_count: int,
    plane_ids: Sequence[str],
) -> list[tuple[str, int, float]]:
    geometry = _contract._require_mapping(
        resolved_design.get("geometry_mm"), "resolved geometry_mm"
    )
    z_min = _contract._finite_number(geometry.get("rod_z_min"), "rod_z_min")
    z_max = _contract._finite_number(geometry.get("rod_z_max"), "rod_z_max")
    if z_max <= z_min:
        raise _contract.StationaryFieldContractError("rod_z_max must exceed rod_z_min")
    values = [
        (
            "rod_span_uniform",
            index,
            z_min + (z_max - z_min) * index / (uniform_count - 1),
        )
        for index in range(uniform_count)
    ]
    resolved_design = dict(resolved_design, sampling_observations=transport_observations(resolved_design))
    for index, plane_id in enumerate(plane_ids):
        values.append(
            (
                plane_id,
                index,
                _nested_number(
                    resolved_design,
                    _NAMED_PLANE_PATHS[plane_id],
                    plane_id,
                ),
            )
        )
    return values


def generate_stationary_field_sample_rows(
    resolved_design: Mapping[str, Any],
    sampling_plan: Mapping[str, Any],
) -> list[dict[str, str | float]]:
    """Generate deterministic field-case sampling rows in the canonical frame.

    The returned five-column rows contain globally unique spatial
    ``sample_id`` values, positions in mm, and no solver settings.  A solver
    exporter evaluates both field cases at these same points.  Every
    transverse point is checked to lie strictly inside the minimum inward
    surface radius of the resolved round-rod array.
    """

    resolved = _contract._require_mapping(resolved_design, "resolved design")
    plan = _contract._require_mapping(sampling_plan, "sampling plan")
    coordinate, clear_radius = _validate_resolved_design(resolved)
    (
        uniform_count,
        plane_ids,
        fractions,
        azimuth_count,
    ) = _validate_sampling_plan(plan, str(coordinate["coordinate_id"]))
    validate_stationary_bvp(resolved, plan)
    axial_samples = _axial_samples(resolved, uniform_count, plane_ids)
    rows: list[dict[str, str | float]] = []
    for region, axial_index, z_mm in axial_samples:
        for radial_index, fraction in enumerate(fractions):
            count = 1 if fraction == 0 else azimuth_count
            for azimuth_index in range(count):
                angle = 2 * math.pi * azimuth_index / count
                radius = clear_radius * fraction
                x_mm = radius * math.cos(angle)
                y_mm = radius * math.sin(angle)
                if not math.hypot(x_mm, y_mm) < clear_radius:
                    raise _contract.StationaryFieldContractError(
                        "generated point is not strictly inside the rod "
                        "inward clear radius"
                    )
                sample_id = (
                    f"{region}__z{axial_index:04d}"
                    f"__r{radial_index:03d}__a{azimuth_index:03d}"
                )
                rows.append(
                    {
                        "sample_id": sample_id,
                        "region": region,
                        "x_mm": x_mm,
                        "y_mm": y_mm,
                        "z_mm": z_mm,
                    }
                )
    return rows


def write_stationary_field_sample_csv(
    rows: Sequence[Mapping[str, str | float]], path: Path
) -> None:
    """Write generated sampling rows with the canonical column order."""

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_contract.SAMPLE_COLUMNS)
        writer.writeheader()
        for row in rows:
            if set(row) != set(_contract.SAMPLE_COLUMNS):
                raise _contract.StationaryFieldContractError(
                    "sample row fields differ from the canonical columns"
                )
            writer.writerow(row)


def build_stationary_sampling_authority(
    resolved_design: Mapping[str, Any], sampling_plan: Mapping[str, Any],
    points: Sequence[Mapping[str, str | float]], *, points_path: Path, source_id: str,
) -> dict[str, Any]:
    """Publish one solver's explicit BVP, frame, reference and point statuses."""
    from msplatform.contracts.rigid_transform import RigidTransform
    if not isinstance(source_id, str) or not source_id.strip():
        raise _contract.StationaryFieldContractError("stationary sampling source_id is required")
    rows = generate_stationary_field_sample_rows(resolved_design, sampling_plan)
    actual = [{key: (float(row[key]) if key.endswith("_mm") else str(row[key])) for key in _contract.SAMPLE_COLUMNS}
              for row in points]
    expected = [{key: (float(row[key]) if key.endswith("_mm") else str(row[key])) for key in _contract.SAMPLE_COLUMNS}
                for row in rows]
    if actual != expected or not points_path.is_file():
        raise _contract.StationaryFieldContractError("stationary points differ from the resolved common sample plan")
    frame_id = str(sampling_plan["coordinate_id"])
    statuses = {field_case: {str(row["sample_id"]): "valid" for row in rows} for field_case in _contract.FIELD_CASES}
    return {"schema_version": 1, "role": "multipole_stationary_field_sampling_authority",
        "source": {"source_id": source_id, "resolved_design_sha256": resolved_design.get("resolved_sha256")},
        "bvp_by_case": validate_stationary_bvp(resolved_design, sampling_plan),
        "potential_reference": sampling_plan["potential_reference"], "frame_id": frame_id,
        "units": dict(_contract.SAMPLE_UNITS), "transform": RigidTransform.identity(frame_id).to_contract(),
        "points_sha256": hashlib.sha256(points_path.read_bytes()).hexdigest().upper(),
        "point_count": len(rows), "points": expected, "status_by_field_case": statuses}


def build_multipole_comparison_authority(
    reference: Mapping[str, Any], candidate: Mapping[str, Any], *, coordinate_tolerance_mm: float,
) -> dict[str, Any]:
    """Compile the existing generic comparison authority from managed exports."""
    tolerance = _contract._finite_number(coordinate_tolerance_mm, "comparison coordinate tolerance")
    if tolerance < 0:
        raise _contract.StationaryFieldContractError("comparison coordinate tolerance must be nonnegative")
    for authority in (reference, candidate):
        if (not isinstance(authority, Mapping)
                or authority.get("role") != "multipole_stationary_field_sampling_authority"
                or authority.get("schema_version") != 1):
            raise _contract.StationaryFieldContractError("managed sampling authority is required")
    if (reference["source"].get("source_id") == candidate["source"].get("source_id")
            or reference["source"].get("resolved_design_sha256") != candidate["source"].get("resolved_design_sha256")):
        raise _contract.StationaryFieldContractError("comparison requires independent sources for the same resolved scene")
    for key in ("points_sha256", "point_count", "points", "frame_id", "units", "transform",
                "potential_reference", "bvp_by_case", "status_by_field_case"):
        if reference[key] != candidate[key]:
            raise _contract.StationaryFieldContractError("managed sampling authorities differ in "+key)
    def side(authority, field_case):
        return {"metadata": {"source": dict(authority["source"]),
            "bvp": authority["bvp_by_case"][field_case], "frame_id": authority["frame_id"],
            "units": authority["units"], "potential_reference": authority["potential_reference"]},
            "transform": authority["transform"],
            "status_by_point_id": authority["status_by_field_case"][field_case]}
    return {"schema_version": 1, "role": "multipole_static_field_comparison_authority",
        "coordinate_tolerance_mm": tolerance,
        **{field_case: {"reference": side(reference, field_case), "candidate": side(candidate, field_case)}
           for field_case in _contract.FIELD_CASES}}


def _safe_normalized_rms(
    difference_rms: float, reference_rms: float
) -> float | None:
    if reference_rms <= 0:
        return None
    ratio = difference_rms / reference_rms
    return ratio if math.isfinite(ratio) else None


def _scalar_metrics(
    reference: Sequence[float],
    candidate: Sequence[float],
    unit_suffix: str,
) -> dict[str, float | None]:
    differences = [
        candidate_value - reference_value
        for reference_value, candidate_value in zip(reference, candidate)
    ]
    difference_rms = math.sqrt(
        math.fsum(value * value for value in differences) / len(differences)
    )
    reference_rms = math.sqrt(
        math.fsum(value * value for value in reference) / len(reference)
    )
    return {
        f"rms_absolute_difference_{unit_suffix}": difference_rms,
        f"maximum_absolute_difference_{unit_suffix}": max(
            abs(value) for value in differences
        ),
        f"reference_rms_{unit_suffix}": reference_rms,
        "reference_normalized_rms": _safe_normalized_rms(
            difference_rms, reference_rms
        ),
    }


def _vector_metrics(
    reference: Sequence[tuple[float, float, float]],
    candidate: Sequence[tuple[float, float, float]],
) -> dict[str, float | None]:
    difference_norms = [
        math.sqrt(
            math.fsum(
                (candidate_component - reference_component) ** 2
                for reference_component, candidate_component in zip(
                    reference_vector, candidate_vector
                )
            )
        )
        for reference_vector, candidate_vector in zip(reference, candidate)
    ]
    reference_norms = [
        math.sqrt(math.fsum(component * component for component in vector))
        for vector in reference
    ]
    difference_rms = math.sqrt(
        math.fsum(value * value for value in difference_norms)
        / len(difference_norms)
    )
    reference_rms = math.sqrt(
        math.fsum(value * value for value in reference_norms)
        / len(reference_norms)
    )
    return {
        "rms_difference_norm_V_per_m": difference_rms,
        "maximum_difference_norm_V_per_m": max(difference_norms),
        "reference_rms_norm_V_per_m": reference_rms,
        "reference_normalized_rms": _safe_normalized_rms(
            difference_rms, reference_rms
        ),
    }


def _field_case_metrics(
    reference_case: Sequence[_contract.StationaryFieldRecord],
    candidate_case: Sequence[_contract.StationaryFieldRecord],
) -> dict[str, Any]:
    """Calculate one field case without applying an acceptance threshold."""

    reference_vectors = [
        (record.Ex_V_per_m, record.Ey_V_per_m, record.Ez_V_per_m)
        for record in reference_case
    ]
    candidate_vectors = [
        (record.Ex_V_per_m, record.Ey_V_per_m, record.Ez_V_per_m)
        for record in candidate_case
    ]
    components: dict[str, Any] = {}
    for name in ("Ex", "Ey", "Ez"):
        attribute = f"{name}_V_per_m"
        components[name] = _scalar_metrics(
            [getattr(record, attribute) for record in reference_case],
            [getattr(record, attribute) for record in candidate_case],
            "V_per_m",
        )
    return {
        "sample_count": len(reference_case),
        "potential": _scalar_metrics(
            [record.potential_V for record in reference_case],
            [record.potential_V for record in candidate_case],
            "V",
        ),
        "field_vector": _vector_metrics(reference_vectors, candidate_vectors),
        "field_components": components,
    }


def compare_stationary_field_outputs(
    reference: Sequence[_contract.StationaryFieldRecord],
    candidate: Sequence[_contract.StationaryFieldRecord],
) -> dict[str, Any]:
    """Compare two outputs at exactly matching identities and coordinates.

    Metrics are reported independently for differential and static cases.
    The result is always diagnostic-only and applies no PASS threshold.
    """

    reference_by_id = {
        (record.field_case, record.sample_id): record for record in reference
    }
    candidate_by_id = {
        (record.field_case, record.sample_id): record for record in candidate
    }
    if len(reference_by_id) != len(reference) or len(candidate_by_id) != len(
        candidate
    ):
        raise _contract.StationaryFieldContractError(
            "comparison inputs contain duplicate (field_case, sample_id) keys"
        )
    if set(reference_by_id) != set(candidate_by_id):
        raise _contract.StationaryFieldContractError(
            "comparison inputs contain different (field_case, sample_id) sets"
        )
    for key in sorted(reference_by_id):
        reference_record = reference_by_id[key]
        candidate_record = candidate_by_id[key]
        if (
            reference_record.field_case != candidate_record.field_case
            or reference_record.region != candidate_record.region
        ):
            raise _contract.StationaryFieldContractError(
                f"comparison identity differs for {key}"
            )
        reference_coordinates = (
            reference_record.x_mm,
            reference_record.y_mm,
            reference_record.z_mm,
        )
        candidate_coordinates = (
            candidate_record.x_mm,
            candidate_record.y_mm,
            candidate_record.z_mm,
        )
        if reference_coordinates != candidate_coordinates:
            raise _contract.StationaryFieldContractError(
                f"comparison coordinates differ for {key}"
            )
    field_cases: dict[str, Any] = {}
    for field_case in _contract.FIELD_CASES:
        ids = sorted(
            key for key in reference_by_id if key[0] == field_case
        )
        if not ids:
            raise _contract.StationaryFieldContractError(
                f"comparison input has no {field_case} records"
            )
        reference_case = [reference_by_id[key] for key in ids]
        candidate_case = [candidate_by_id[key] for key in ids]
        regions = sorted({record.region for record in reference_case})
        region_metrics = {}
        for region in regions:
            reference_region = [
                record for record in reference_case if record.region == region
            ]
            candidate_region = [
                record for record in candidate_case if record.region == region
            ]
            region_metrics[region] = _field_case_metrics(
                reference_region, candidate_region
            )
        field_cases[field_case] = {
            **_field_case_metrics(reference_case, candidate_case),
            "regions": region_metrics,
        }
    return {
        "schema_version": 1,
        "role": "multipole_stationary_field_comparison",
        "status": "INCONCLUSIVE_DIAGNOSTIC_ONLY",
        "acceptance_thresholds_applied": False,
        "total_sample_count": len(reference),
        "field_cases": field_cases,
    }
