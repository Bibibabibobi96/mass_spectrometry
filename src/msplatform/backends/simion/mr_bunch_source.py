"""Deterministic MR-TOF bunch states and detector-blind accelerator timing.

This module contains no solver calls and chooses no physical widths.  Callers
must supply the complete source envelope and the trajectory step used by the
pilot flight.  The generated particle order is prefix-stable, so the standard
N=100 cohort is the exact leading prefix of the N=1000 mother cohort.
"""
from __future__ import annotations

import argparse
import hashlib
import csv
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.io.file_identity import file_sha256
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.particle_count_policy import (
    validate_standard_particle_count,
)
from msplatform.particle_release.cylinder import (
    apply_controlled_position_pair,
    apply_controlled_slow_energy_pair,
    generate_center_axis_pair_halton_cylinder_phase_space,
    generate_halton_cylinder_phase_space,
)
from msplatform.adapters.simion import particle_source_wire
from msplatform.contracts import source_phase_space
from msplatform.components.multi_reflection_tof.candidate_contract import (
    CandidateContractError,
    derive_two_zone_placement,
    load_contract,
)


_CLOCK_BASIS = "ion_time_of_flight_us_from_common_tob_zero_release"
_SAMPLING_METHOD = "center_z_pair_then_halton_position_energy_angle_v1"
_SLOW_ENERGY_SAMPLING_METHOD = "center_slow_energy_pair_then_halton_position_energy_angle_v1"
_SLOW_ENERGY_PAIRS_SAMPLING_METHOD = "center_slow_energy_pairs_then_halton_position_energy_angle_v1"
_ABERRATION_SENTINEL_SAMPLING_METHOD = (
    "center_z_slow_energy_x_pairs_then_halton_position_energy_angle_v1"
)
_EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD = (
    "center_local_and_envelope_position_slow_energy_pairs_then_halton_v1"
)
_LEGACY_SAMPLING_METHOD = "center_first_halton_position_energy_angle_v1"
_FORMAL_VOLUME_SAMPLING_METHOD = "halton_volume_position_energy_angle_v1"
_GAUSSIAN_VOLUME_SAMPLING_METHOD = "halton_volume_position_gaussian_release_ey_v1"
_CONTROLLED_DIAGNOSTIC_COHORT_ROLE = "controlled_diagnostic"
_FORMAL_VOLUME_COHORT_ROLE = "formal_volume"
_SOURCE_DEFINITION_ROLE = "mrtof_ideal_bunch_source_definition"
_CURRENT_SOURCE_DEFINITION_SCHEMA = 4
_COORDINATE_SEMANTICS = {
    "x": "transverse_mirror_focusing",
    "y": "slow_drift_positive_stripe_function_argument",
    "z": "fast_reflection_and_acceleration_axis",
    "workbench_from_project": "identity",
}




def _load_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CandidateContractError(f"{label} is unreadable") from error
    if not isinstance(value, dict):
        raise CandidateContractError(f"{label} must be an object")
    return value









def deterministic_ideal_bunch_states(
    *,
    particle_count: int,
    mother_particle_count: int,
    center_workbench_mm: Sequence[float],
    aperture_plane_axes: tuple[int, int],
    acceleration_axis: int,
    position_radius_mm: float,
    acceleration_axis_full_width_mm: float,
    controlled_focus_half_span_mm: float | None = None,
    controlled_slow_energy_half_span_ev_per_charge: float | None = None,
    controlled_slow_energy_half_spans_ev_per_charge: Sequence[float] | None = None,
    controlled_envelope_half_span_fraction: float | None = None,
    kinetic_energy_center_ev: float,
    kinetic_energy_full_width_ev: float,
    nominal_direction_workbench: Sequence[float],
    angular_full_width_deg: float,
    mass_th: float,
    charge_e: int,
    common_time_of_birth_us: float = 0.0,
    cohort_role: str = _CONTROLLED_DIAGNOSTIC_COHORT_ROLE,
    kinetic_energy_distribution: str = "uniform",
    kinetic_energy_sigma_ev: float | None = None,
) -> list[dict[str, Any]]:
    """Return an explicit, byte-stable ideal cohort with a centre-first prefix.

    Widths are full widths except an explicit Gaussian energy sigma in eV.
    Formal volume samples have no forced centre. Diagnostic cohorts retain
    their centre and controlled pairs; no solver RNG participates.
    """
    try:
        if controlled_slow_energy_half_spans_ev_per_charge is not None:
            validate_positive_particle_count(particle_count)
        else:
            validate_standard_particle_count(particle_count)
        validate_standard_particle_count(mother_particle_count)
    except ValueError as error:
        raise CandidateContractError(str(error)) from error
    if mother_particle_count < particle_count:
        raise CandidateContractError("particle count must be a mother-cohort prefix")
    if any(axis not in (0, 1, 2) for axis in aperture_plane_axes) or len(set(aperture_plane_axes)) != 2:
        raise CandidateContractError("aperture plane axes must be two unique axes")
    if acceleration_axis not in (0, 1, 2) or acceleration_axis in aperture_plane_axes:
        raise CandidateContractError("acceleration axis must complement the aperture plane")
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise CandidateContractError("source cohort role is invalid")
    if kinetic_energy_distribution not in {"uniform", "gaussian"}:
        raise CandidateContractError("unsupported kinetic-energy distribution")
    if kinetic_energy_distribution == "gaussian" and (
        cohort_role != _FORMAL_VOLUME_COHORT_ROLE
        or list(nominal_direction_workbench) != [0.0, 1.0, 0.0]
        or angular_full_width_deg != 0.0
    ):
        raise CandidateContractError("Gaussian release Ey requires formal volume and zero-angle +y direction")
    if kinetic_energy_distribution == "uniform" and kinetic_energy_sigma_ev is not None:
        raise CandidateContractError("uniform energy does not accept sigma")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE and any(value is not None for value in (
        controlled_focus_half_span_mm,
        controlled_slow_energy_half_span_ev_per_charge,
        controlled_slow_energy_half_spans_ev_per_charge,
        controlled_envelope_half_span_fraction,
    )):
        raise CandidateContractError("formal volume cohort cannot contain controlled sentinels")
    sampler = (
        generate_halton_cylinder_phase_space
        if cohort_role == _FORMAL_VOLUME_COHORT_ROLE
        else generate_center_axis_pair_halton_cylinder_phase_space
    )
    sampler_arguments = {
        "particle_count": particle_count,
        "center_mm": source_phase_space.source_vector3(center_workbench_mm, "source centre"),
        "transverse_axes": aperture_plane_axes,
        "axis": acceleration_axis,
        "radius_mm": source_phase_space.finite_source_value(position_radius_mm, "position radius"),
        "height_mm": source_phase_space.finite_source_value(acceleration_axis_full_width_mm, "axial full width"),
        "kinetic_energy_center_ev": source_phase_space.finite_source_value(kinetic_energy_center_ev, "kinetic-energy centre"),
        "kinetic_energy_full_width_ev": source_phase_space.finite_source_value(kinetic_energy_full_width_ev, "kinetic-energy full width"),
        "nominal_direction": source_phase_space.source_vector3(nominal_direction_workbench, "nominal direction"),
        "angular_full_width_deg": source_phase_space.finite_source_value(angular_full_width_deg, "angular full width"),
    }
    if cohort_role == _CONTROLLED_DIAGNOSTIC_COHORT_ROLE:
        sampler_arguments.update({
            "controlled_axis": 2,
            "controlled_axis_half_span_mm": controlled_focus_half_span_mm,
        })
    else:
        sampler_arguments.update({
            "kinetic_energy_distribution": kinetic_energy_distribution,
            "kinetic_energy_sigma_ev": kinetic_energy_sigma_ev,
        })
    try:
        samples = sampler(**sampler_arguments)
    except ValueError as error:
        raise CandidateContractError(str(error)) from error
    mass = source_phase_space.finite_source_value(mass_th, "particle mass")
    tob = source_phase_space.finite_source_value(common_time_of_birth_us, "common time of birth")
    if mass <= 0 or type(charge_e) is not int or charge_e == 0:
        raise CandidateContractError("source species and energy envelope must be physical")
    states = [{
        "particle_id": sample["particle_id"],
        "tob_us": tob,
        "mass_th": mass,
        "charge_e": charge_e,
        "kinetic_energy_ev": sample["kinetic_energy_ev"],
        "position_workbench_mm": sample["position_mm"],
        "direction_workbench": sample["direction"],
    } for sample in samples]
    if controlled_slow_energy_half_spans_ev_per_charge is not None:
        spans = controlled_slow_energy_half_spans_ev_per_charge
        if (not isinstance(spans, (list, tuple)) or not spans
                or controlled_slow_energy_half_span_ev_per_charge is not None
                or controlled_focus_half_span_mm is not None
                or controlled_envelope_half_span_fraction is not None):
            raise CandidateContractError("slow-energy span list cannot mix controlled heads")
        spans = [source_phase_space.finite_source_value(value, "controlled slow-energy half span") for value in spans]
        if any(value <= 0 for value in spans) or spans != sorted(set(spans)):
            raise CandidateContractError("slow-energy half spans must be positive and increasing")
        if len(states) != 1 + 2 * len(spans):
            raise CandidateContractError("slow-energy pair-list source must contain only its controlled head")
        for index, span in enumerate(spans):
            try:
                states = apply_controlled_slow_energy_pair(
                    states, charge_state=charge_e, half_span_ev_per_charge=span,
                    negative_particle_id=2 + 2 * index, positive_particle_id=3 + 2 * index,
                )
            except ValueError as error:
                raise CandidateContractError(str(error)) from error
    if controlled_slow_energy_half_span_ev_per_charge is not None:
        try:
            combined = controlled_focus_half_span_mm is not None
            states = apply_controlled_slow_energy_pair(
                states,
                charge_state=charge_e,
                half_span_ev_per_charge=controlled_slow_energy_half_span_ev_per_charge,
                negative_particle_id=4 if combined else 2,
                positive_particle_id=5 if combined else 3,
            )
            if combined:
                states = apply_controlled_position_pair(
                    states,
                    controlled_axis=0,
                    half_span_mm=controlled_focus_half_span_mm,
                    negative_particle_id=6,
                    positive_particle_id=7,
                    position_key="position_workbench_mm",
                )
                if controlled_envelope_half_span_fraction is not None:
                    fraction = source_phase_space.finite_source_value(
                        controlled_envelope_half_span_fraction,
                        "controlled envelope half-span fraction",
                    )
                    if not 0.0 < fraction <= 1.0:
                        raise CandidateContractError(
                            "controlled envelope half-span fraction must be in (0, 1]"
                        )
                    if len(states) < 13:
                        raise CandidateContractError(
                            "extended aberration sentinels require at least thirteen particles"
                        )
                    envelope_pairs = (
                        (acceleration_axis, acceleration_axis_full_width_mm / 2.0, 8, 9),
                        (aperture_plane_axes[0], position_radius_mm, 10, 11),
                        (aperture_plane_axes[1], position_radius_mm, 12, 13),
                    )
                    for axis, half_span, negative_id, positive_id in envelope_pairs:
                        states = apply_controlled_position_pair(
                            states,
                            controlled_axis=axis,
                            half_span_mm=half_span * fraction,
                            negative_particle_id=negative_id,
                            positive_particle_id=positive_id,
                            position_key="position_workbench_mm",
                        )
        except ValueError as error:
            raise CandidateContractError(str(error)) from error
    return states


def materialize_bunch_source_from_definition(
    *,
    definition_path: Path,
    state_table_path: Path,
    fly2_path: Path,
    receipt_path: Path,
    geometry_contract_path: Path | None = None,
    accelerator_provider_receipt_path: Path | None = None,
) -> dict[str, Any]:
    """Materialize a cohort only from one complete frozen source definition."""
    definition = _load_object(definition_path, "bunch source definition")
    schema_version = definition.get("schema_version")
    if (
        schema_version not in (1, 2, 3, _CURRENT_SOURCE_DEFINITION_SCHEMA)
        or definition.get("role") != _SOURCE_DEFINITION_ROLE
        or definition.get("status") != "frozen"
    ):
        raise CandidateContractError("bunch source definition identity is invalid")
    required = (
        "source_profile_id", "frame_id", "particle_count", "mother_particle_count",
        "aperture_plane_axes", "acceleration_axis",
        "position_radius_mm", "acceleration_axis_full_width_mm",
        "kinetic_energy_center_ev", "kinetic_energy_full_width_ev",
        "nominal_direction_workbench", "angular_full_width_deg",
        "mass_th", "charge_e", "common_time_of_birth_us",
    )
    if schema_version in (1, 2):
        required = (*required, "center_workbench_mm")
    elif schema_version == 3:
        required = (
            *required,
            "center_rule",
            "center_offset_workbench_mm",
            "field_cache_dependency",
        )
    else:
        required = (
            *required,
            "center_rule",
            "source_y_offset_mm",
            "field_cache_dependency",
            "cohort_role",
        )
    missing = [name for name in required if name not in definition]
    if missing:
        raise CandidateContractError(
            "bunch source definition is incomplete: " + ", ".join(missing)
        )
    geometry_binding: dict[str, Any] | None = None
    resolved_center = source_phase_space.source_vector3(
        definition["center_workbench_mm"], "source centre"
    ) if schema_version in (1, 2) else None
    if schema_version in (2, 3, _CURRENT_SOURCE_DEFINITION_SCHEMA):
        if geometry_contract_path is None:
            raise CandidateContractError(
                "schema-2 bunch source definition requires its geometry contract"
            )
        geometry_contract = load_contract(geometry_contract_path)
        frame = geometry_contract["coordinate_system"]
        transform = frame.get("simion_workbench_from_project")
        if (
            definition.get("frame_id") != frame.get("frame_id")
            or definition.get("coordinate_semantics") != _COORDINATE_SEMANTICS
            or not isinstance(transform, dict)
            or transform.get("rotation") != [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
            or transform.get("translation_mm") != [0, 0, 0]
        ):
            raise CandidateContractError(
                "bunch source coordinates must use the identity project/workbench x-y-z frame"
            )
        placement = derive_two_zone_placement(geometry_contract)
        release = source_phase_space.finite_source_value(
            geometry_contract["accelerator"].get("release_position_in_gap_1_mm"),
            "accelerator release position",
        )
        expected_center = (
            0.0,
            placement.focus_y_mm,
            placement.repeller_z_mm - release,
        )
        geometry_sha = file_sha256(geometry_contract_path).lower()
        if schema_version == 2:
            actual_center = resolved_center
            if any(
                not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-12)
                for actual, expected in zip(actual_center, expected_center, strict=True)
            ):
                raise CandidateContractError(
                    "bunch source centre differs from the resolved accelerator release position"
                )
            authority = definition.get("center_authority")
            if (
                not isinstance(authority, dict)
                or authority.get("method")
                != "derived_two_zone_placement_repeller_minus_gap1_release"
                or str(authority.get("geometry_contract_sha256", "")).lower() != geometry_sha
            ):
                raise CandidateContractError("bunch source centre authority is invalid")
        elif schema_version == 3:
            if (
                definition.get("center_rule")
                != "resolved_accelerator_release_position"
                or definition.get("field_cache_dependency") != "none"
            ):
                raise CandidateContractError(
                    "schema-3 source placement must be resolved at run time and field-cache independent"
                )
            offset = source_phase_space.source_vector3(
                definition["center_offset_workbench_mm"], "source centre offset"
            )
            resolved_center = tuple(
                expected + delta
                for expected, delta in zip(expected_center, offset, strict=True)
            )
        else:
            if (
                definition.get("center_rule")
                != "resolved_provider_accelerator_release_position"
                or definition.get("field_cache_dependency") != "none"
            ):
                raise CandidateContractError(
                    "schema-4 source placement must use the provider release position and remain field-cache independent"
                )
            if accelerator_provider_receipt_path is None:
                raise CandidateContractError(
                    "schema-4 bunch source definition requires its accelerator provider receipt"
                )
            provider = _load_object(
                accelerator_provider_receipt_path, "accelerator provider receipt"
            )
            projection = provider.get("mrtof_projection")
            provider_geometry = (
                projection.get("geometry") if isinstance(projection, dict) else None
            )
            if (
                provider.get("role") != "orthogonal_accelerator_mrtof_runtime_receipt"
                or provider.get("status") != "published_standalone_response_bank"
                or not isinstance(provider_geometry, dict)
                or provider_geometry.get("acceleration_direction") != "-z"
            ):
                raise CandidateContractError(
                    "accelerator provider receipt lacks a published MR geometry projection"
                )
            source_y_offset = source_phase_space.finite_source_value(
                definition["source_y_offset_mm"], "source y offset"
            )
            release = source_phase_space.finite_source_value(
                provider_geometry.get("release_position_in_gap_1_mm"),
                "provider accelerator release position",
            )
            repeller_to_exit = source_phase_space.finite_source_value(
                provider_geometry.get("repeller_to_exit_mm"),
                "provider accelerator repeller-to-exit distance",
            )
            resolved_center = (
                0.0,
                placement.focus_y_mm + source_y_offset,
                repeller_to_exit - release,
            )
            provider_binding = {
                "path": str(accelerator_provider_receipt_path.resolve()),
                "bytes": accelerator_provider_receipt_path.stat().st_size,
                "sha256": file_sha256(accelerator_provider_receipt_path).lower(),
                "derived_release_z_mm": resolved_center[2],
            }
        geometry_binding = {
            "path": str(geometry_contract_path.resolve()),
            "bytes": geometry_contract_path.stat().st_size,
            "sha256": geometry_sha,
            "derived_center_workbench_mm": list(resolved_center),
        }
    assert resolved_center is not None
    cohort_role = (
        definition["cohort_role"]
        if schema_version == _CURRENT_SOURCE_DEFINITION_SCHEMA
        else _CONTROLLED_DIAGNOSTIC_COHORT_ROLE
    )
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise CandidateContractError("source cohort role is invalid")
    controlled_focus_half_span_mm = definition.get("controlled_focus_half_span_mm")
    controlled_focus_fraction = definition.get(
        "controlled_focus_half_span_fraction_of_radius"
    )
    if controlled_focus_fraction is not None:
        if controlled_focus_half_span_mm is not None:
            raise CandidateContractError(
                "controlled focus span must use one absolute or relative definition"
            )
        controlled_focus_fraction = source_phase_space.finite_source_value(
            controlled_focus_fraction, "controlled focus half-span fraction"
        )
        if not 0.0 < controlled_focus_fraction <= 1.0:
            raise CandidateContractError(
                "controlled focus half-span fraction must be in (0, 1]"
            )
        controlled_focus_half_span_mm = (
            source_phase_space.finite_source_value(definition["position_radius_mm"], "position radius")
            * controlled_focus_fraction
        )
    controlled_slow_energy_half_span = definition.get(
        "controlled_slow_energy_half_span_ev_per_charge"
    )
    controlled_slow_energy_half_spans = definition.get(
        "controlled_slow_energy_half_spans_ev_per_charge"
    )
    if (controlled_slow_energy_half_spans is not None
            and definition.get("controlled_envelope_half_span_fraction") is not None):
        raise CandidateContractError("slow-energy span list cannot mix controlled heads")
    if controlled_slow_energy_half_span is not None:
        controlled_slow_energy_half_span = source_phase_space.finite_source_value(
            controlled_slow_energy_half_span,
            "controlled slow-energy half span per charge",
        )
        if controlled_slow_energy_half_span <= 0.0:
            raise CandidateContractError(
                "controlled slow-energy half span per charge must be positive"
            )
        if controlled_focus_half_span_mm is not None and definition["particle_count"] < 7:
            raise CandidateContractError("combined aberration sentinels require at least seven particles")
    combined_sentinels = (
        controlled_focus_half_span_mm is not None
        and controlled_slow_energy_half_span is not None
    )
    controlled_envelope_fraction = None
    if combined_sentinels:
        controlled_envelope_fraction = source_phase_space.finite_source_value(
            definition.get("controlled_envelope_half_span_fraction", 1.0),
            "controlled envelope half-span fraction",
        )
        if not 0.0 < controlled_envelope_fraction <= 1.0:
            raise CandidateContractError(
                "controlled envelope half-span fraction must be in (0, 1]"
            )
        if definition["particle_count"] < 13:
            raise CandidateContractError(
                "extended aberration sentinels require at least thirteen particles"
            )
    states = deterministic_ideal_bunch_states(
        particle_count=definition["particle_count"],
        mother_particle_count=definition["mother_particle_count"],
        center_workbench_mm=resolved_center,
        aperture_plane_axes=tuple(definition["aperture_plane_axes"]),
        acceleration_axis=definition["acceleration_axis"],
        position_radius_mm=definition["position_radius_mm"],
        acceleration_axis_full_width_mm=definition["acceleration_axis_full_width_mm"],
        controlled_focus_half_span_mm=controlled_focus_half_span_mm,
        controlled_slow_energy_half_span_ev_per_charge=controlled_slow_energy_half_span,
        controlled_slow_energy_half_spans_ev_per_charge=controlled_slow_energy_half_spans,
        controlled_envelope_half_span_fraction=controlled_envelope_fraction,
        kinetic_energy_center_ev=definition["kinetic_energy_center_ev"],
        kinetic_energy_full_width_ev=definition["kinetic_energy_full_width_ev"],
        nominal_direction_workbench=definition["nominal_direction_workbench"],
        angular_full_width_deg=definition["angular_full_width_deg"],
        mass_th=definition["mass_th"],
        charge_e=definition["charge_e"],
        common_time_of_birth_us=definition["common_time_of_birth_us"],
        cohort_role=cohort_role,
        kinetic_energy_distribution=definition.get("kinetic_energy_distribution", "uniform"),
        kinetic_energy_sigma_ev=definition.get("kinetic_energy_sigma_ev"),
    )
    nominal_center_state = {
        "tob_us": source_phase_space.finite_source_value(definition["common_time_of_birth_us"], "common time of birth"),
        "mass_th": source_phase_space.finite_source_value(definition["mass_th"], "particle mass"),
        "charge_e": definition["charge_e"],
        "kinetic_energy_ev": source_phase_space.finite_source_value(definition["kinetic_energy_center_ev"], "kinetic-energy centre"),
        "position_workbench_mm": list(resolved_center),
        "direction_workbench": list(source_phase_space.normalize_source_direction(source_phase_space.source_vector3(
            definition["nominal_direction_workbench"], "nominal direction",
        ))),
    }
    receipt = materialize_bunch_source(
        states=states,
        mother_particle_count=definition["mother_particle_count"],
        source_profile_id=definition["source_profile_id"],
        frame_id=definition["frame_id"],
        state_table_path=state_table_path,
        fly2_path=fly2_path,
        receipt_path=receipt_path,
        controlled_focus_pair=(
            None
            if cohort_role == _FORMAL_VOLUME_COHORT_ROLE
            or controlled_slow_energy_half_spans is not None
            or (controlled_slow_energy_half_span is not None
            and controlled_focus_half_span_mm is None)
            else {
            "coordinate": "z_mm",
            "negative_particle_id": 2,
            "positive_particle_id": 3,
            "coordinate_span_mm": 2.0 * (
                source_phase_space.finite_source_value(controlled_focus_half_span_mm, "controlled focus half span")
                if controlled_focus_half_span_mm is not None
                else (
                    source_phase_space.finite_source_value(definition["acceleration_axis_full_width_mm"], "axial full width") / 2.0
                    if int(definition["acceleration_axis"]) == 2
                    else source_phase_space.finite_source_value(definition["position_radius_mm"], "position radius")
                )
            ),
            "fixed_variables": "position_x_y__kinetic_energy__direction__mass__charge__birth_time",
            }
        ),
        controlled_slow_energy_pair=(
            {
                "coordinate": "release_slow_y_kinetic_energy_ev",
                "negative_particle_id": 4 if combined_sentinels else 2,
                "positive_particle_id": 5 if combined_sentinels else 3,
                "half_span_ev_per_charge": controlled_slow_energy_half_span,
                "coordinate_span_ev": (
                    2.0 * controlled_slow_energy_half_span * abs(int(definition["charge_e"]))
                ),
                "fixed_variables": "position__direction__mass__charge__birth_time",
            }
            if controlled_slow_energy_half_span is not None else None
        ),
        controlled_slow_energy_pairs=(
            [{"coordinate": "release_slow_y_kinetic_energy_ev",
              "negative_particle_id": 2 + 2 * index, "positive_particle_id": 3 + 2 * index,
              "half_span_ev_per_charge": float(span),
              "coordinate_span_ev": 2 * float(span) * abs(definition["charge_e"]),
              "fixed_variables": "position__direction__mass__charge__birth_time"}
             for index, span in enumerate(controlled_slow_energy_half_spans)]
            if controlled_slow_energy_half_spans is not None else None
        ),
        controlled_transverse_x_pair=(
            {
                "coordinate": "x_mm",
                "negative_particle_id": 6,
                "positive_particle_id": 7,
                "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
                "fixed_variables": "position_y_z__kinetic_energy__direction__mass__charge__birth_time",
            }
            if combined_sentinels else None
        ),
        controlled_position_pairs=(
            [
                {
                    "name": "local_z",
                    "coordinate": "z_mm",
                    "negative_particle_id": 2,
                    "positive_particle_id": 3,
                    "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
                    "fixed_variables": "all_except_z_mm",
                    "scope": "local",
                },
                {
                    "name": "local_x",
                    "coordinate": "x_mm",
                    "negative_particle_id": 6,
                    "positive_particle_id": 7,
                    "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
                    "fixed_variables": "all_except_x_mm",
                    "scope": "local",
                },
                {
                    "name": "envelope_y",
                    "coordinate": "y_mm",
                    "negative_particle_id": 8,
                    "positive_particle_id": 9,
                    "coordinate_span_mm": (
                        source_phase_space.finite_source_value(definition["acceleration_axis_full_width_mm"], "axial full width")
                        * controlled_envelope_fraction
                    ),
                    "fixed_variables": "all_except_y_mm",
                    "scope": "envelope",
                },
                {
                    "name": "envelope_x",
                    "coordinate": "x_mm",
                    "negative_particle_id": 10,
                    "positive_particle_id": 11,
                    "coordinate_span_mm": (
                        2.0 * source_phase_space.finite_source_value(definition["position_radius_mm"], "position radius")
                        * controlled_envelope_fraction
                    ),
                    "fixed_variables": "all_except_x_mm",
                    "scope": "envelope",
                },
                {
                    "name": "envelope_z",
                    "coordinate": "z_mm",
                    "negative_particle_id": 12,
                    "positive_particle_id": 13,
                    "coordinate_span_mm": (
                        2.0 * source_phase_space.finite_source_value(definition["position_radius_mm"], "position radius")
                        * controlled_envelope_fraction
                    ),
                    "fixed_variables": "all_except_z_mm",
                    "scope": "envelope",
                },
            ]
            if combined_sentinels else None
        ),
        controlled_head_particle_count=13 if combined_sentinels else None,
        cohort_role=cohort_role,
        nominal_center_state=nominal_center_state,
    )
    receipt["definition"] = {
        "path": str(definition_path.resolve()),
        "bytes": definition_path.stat().st_size,
        "sha256": file_sha256(definition_path).lower(),
    }
    if definition.get("kinetic_energy_distribution") == "gaussian":
        receipt["sampling_method"] = _GAUSSIAN_VOLUME_SAMPLING_METHOD
        receipt["release_energy_distribution"] = {
            "kind": "gaussian", "component": "Ey", "unit": "eV",
            "center_ev": nominal_center_state["kinetic_energy_ev"],
            "sigma_ev": definition["kinetic_energy_sigma_ev"],
            "nonpositive_policy": "fail_without_clipping_or_resampling",
            "latent_sequence": "halton_base7_inverse_standard_normal_v1",
            "latent_index_start": 1,
            "mother_particle_count": definition["mother_particle_count"],
        }
        receipt["latent_mother_sequence"] = {
            "method": "halton_position_base2_3_5_energy_base7_v1",
            "index_start": 1, "mother_particle_count": definition["mother_particle_count"],
            "position_energy_correlation": "no_intentional_correlation__distinct_halton_dimensions",
            "nominal_center_state": nominal_center_state,
            "aperture_plane_axes": definition["aperture_plane_axes"],
            "cylinder_axis": definition["acceleration_axis"],
            "radius_mm": definition["position_radius_mm"],
            "height_mm": definition["acceleration_axis_full_width_mm"],
        }
    if geometry_binding is not None:
        receipt["geometry_contract"] = geometry_binding
        if schema_version == 2:
            receipt["center_authority"] = dict(definition["center_authority"])
        elif schema_version == 3:
            receipt["center_rule"] = definition["center_rule"]
            receipt["center_offset_workbench_mm"] = list(
                source_phase_space.source_vector3(definition["center_offset_workbench_mm"], "source centre offset")
            )
            receipt["field_cache_dependency"] = "none"
        else:
            receipt["center_rule"] = definition["center_rule"]
            receipt["source_y_offset_mm"] = source_phase_space.finite_source_value(
                definition["source_y_offset_mm"], "source y offset"
            )
            receipt["field_cache_dependency"] = "none"
            receipt["accelerator_provider_receipt"] = provider_binding
    receipt_path.write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n",
    )
    return receipt


def bunch_identity(states: Sequence[Mapping[str, Any]], mother_particle_count: int) -> dict[str, Any]:
    """Return the exact ordered state and particle-ID identities."""
    try:
        validate_standard_particle_count(mother_particle_count)
    except ValueError as error:
        raise CandidateContractError(str(error)) from error
    if mother_particle_count < len(states):
        raise CandidateContractError("mother cohort cannot be smaller than its materialized prefix")
    particle_ids = [int(state["particle_id"]) for state in states]
    if particle_ids != list(range(1, len(states) + 1)):
        raise CandidateContractError("bunch particle IDs must be contiguous and one-based")
    canonical = json.dumps(list(states), sort_keys=True, separators=(",", ":"), allow_nan=False)
    ids = json.dumps(particle_ids, separators=(",", ":"))
    return {
        "sampling_method": _SAMPLING_METHOD,
        "particle_count": len(states),
        "mother_particle_count": mother_particle_count,
        "prefix_rule": "ordered_first_n_states_of_one_mother_cohort",
        "clock_basis": _CLOCK_BASIS,
        "expected_particle_ids": particle_ids,
        "expected_particle_ids_sha256": hashlib.sha256(ids.encode("utf-8")).hexdigest(),
        "particle_states_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }




def materialize_bunch_source(
    *,
    states: Sequence[Mapping[str, Any]],
    mother_particle_count: int,
    source_profile_id: str,
    frame_id: str,
    state_table_path: Path,
    fly2_path: Path,
    receipt_path: Path,
    controlled_focus_pair: Mapping[str, Any] | None = None,
    controlled_slow_energy_pair: Mapping[str, Any] | None = None,
    controlled_slow_energy_pairs: Sequence[Mapping[str, Any]] | None = None,
    controlled_transverse_x_pair: Mapping[str, Any] | None = None,
    controlled_position_pairs: Sequence[Mapping[str, Any]] | None = None,
    controlled_head_particle_count: int | None = None,
    cohort_role: str = _CONTROLLED_DIAGNOSTIC_COHORT_ROLE,
    nominal_center_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write one explicit cohort as a prefix-comparable CSV and Fly2 pair."""
    if not source_profile_id or not frame_id:
        raise CandidateContractError("source profile and frame identities are required")
    if not states:
        raise CandidateContractError("bunch source must contain at least one state")
    masses = {source_phase_space.finite_source_value(state["mass_th"], "state mass") for state in states}
    charges = {state.get("charge_e") for state in states}
    birth_times = {source_phase_space.finite_source_value(state["tob_us"], "state tob") for state in states}
    if len(masses) != 1 or len(charges) != 1 or len(birth_times) != 1:
        raise CandidateContractError("bunch source must use one species and one common birth time")
    charge = next(iter(charges))
    if type(charge) is not int or charge == 0:
        raise CandidateContractError("bunch source charge must be a nonzero integer")
    identity = bunch_identity(states, mother_particle_count)
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise CandidateContractError("source cohort role is invalid")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE:
        if any(value is not None for value in (
            controlled_focus_pair, controlled_slow_energy_pair,
            controlled_slow_energy_pairs,
            controlled_transverse_x_pair, controlled_position_pairs,
        )):
            raise CandidateContractError("formal volume cohort cannot contain controlled sentinels")
        identity["sampling_method"] = _FORMAL_VOLUME_SAMPLING_METHOD
    elif controlled_slow_energy_pairs is not None:
        if any(value is not None for value in (
            controlled_focus_pair, controlled_slow_energy_pair,
            controlled_transverse_x_pair, controlled_position_pairs,
        )) or not controlled_slow_energy_pairs:
            raise CandidateContractError("slow-energy pair list cannot mix controlled heads")
        identity["sampling_method"] = _SLOW_ENERGY_PAIRS_SAMPLING_METHOD
    elif controlled_position_pairs is not None:
        if controlled_transverse_x_pair is None:
            raise CandidateContractError("extended sentinels require the local x sentinel")
        identity["sampling_method"] = _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD
    elif controlled_transverse_x_pair is not None:
        if controlled_focus_pair is None or controlled_slow_energy_pair is None:
            raise CandidateContractError("transverse sentinel requires the z and slow-energy sentinels")
        identity["sampling_method"] = _ABERRATION_SENTINEL_SAMPLING_METHOD
    elif controlled_slow_energy_pair is not None:
        identity["sampling_method"] = _SLOW_ENERGY_SAMPLING_METHOD
    elif controlled_focus_pair is None:
        identity["sampling_method"] = _LEGACY_SAMPLING_METHOD
    columns = (
        "particle_id", "tob_us", "mass_th", "charge_e", "kinetic_energy_ev",
        "x_mm", "y_mm", "z_mm", "direction_x", "direction_y", "direction_z",
    )
    state_table_path.parent.mkdir(parents=True, exist_ok=True)
    with state_table_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        for state in states:
            position = source_phase_space.source_vector3(state["position_workbench_mm"], "state position")
            direction = source_phase_space.normalize_source_direction(source_phase_space.source_vector3(state["direction_workbench"], "state direction"))
            writer.writerow((
                int(state["particle_id"]),
                f"{source_phase_space.finite_source_value(state['tob_us'], 'state tob'):.17g}",
                f"{source_phase_space.finite_source_value(state['mass_th'], 'state mass'):.17g}",
                int(state["charge_e"]),
                f"{source_phase_space.finite_source_value(state['kinetic_energy_ev'], 'state energy'):.17g}",
                *(f"{value:.17g}" for value in position),
                *(f"{value:.17g}" for value in direction),
            ))
    fly2_path.parent.mkdir(parents=True, exist_ok=True)
    fly2_path.write_text(particle_source_wire.render_bunch_fly2(states), encoding="utf-8", newline="\n")
    receipt = {
        "schema_version": 1,
        "role": "mrtof_deterministic_ideal_bunch_source",
        "status": "materialized",
        "source_profile_id": source_profile_id,
        "frame_id": frame_id,
        "species": {"mass_th": next(iter(masses)), "charge_e": charge},
        "common_time_of_birth_us": next(iter(birth_times)),
        "cohort_role": cohort_role,
        "nominal_center_state": dict(nominal_center_state or states[0]),
        **identity,
        "state_table": {
            "path": str(state_table_path.resolve()),
            "bytes": state_table_path.stat().st_size,
            "sha256": file_sha256(state_table_path).lower(),
        },
        "fly2": {
            "path": str(fly2_path.resolve()),
            "bytes": fly2_path.stat().st_size,
            "sha256": file_sha256(fly2_path).lower(),
        },
    }
    if cohort_role == _CONTROLLED_DIAGNOSTIC_COHORT_ROLE:
        receipt["center_particle_state"] = dict(states[0])
    if controlled_focus_pair is not None:
        receipt["controlled_focus_pair"] = dict(controlled_focus_pair)
    if controlled_slow_energy_pair is not None:
        receipt["controlled_slow_energy_pair"] = dict(controlled_slow_energy_pair)
    if controlled_slow_energy_pairs is not None:
        receipt["controlled_slow_energy_pairs"] = [dict(pair) for pair in controlled_slow_energy_pairs]
        receipt["controlled_head_particle_count"] = 1 + 2 * len(controlled_slow_energy_pairs)
        if receipt["controlled_head_particle_count"] != len(states):
            raise CandidateContractError("slow-energy pair-list source must contain only its controlled head")
    if controlled_transverse_x_pair is not None:
        receipt["controlled_transverse_x_pair"] = dict(controlled_transverse_x_pair)
    if controlled_position_pairs is not None:
        receipt["controlled_position_pairs"] = [
            dict(pair) for pair in controlled_position_pairs
        ]
        if controlled_head_particle_count is None or controlled_head_particle_count < 1:
            raise CandidateContractError("controlled head particle count is invalid")
        receipt["controlled_head_particle_count"] = controlled_head_particle_count
        receipt["volume_particle_id_min"] = controlled_head_particle_count + 1
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n",
    )
    return receipt
















def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    materialize = subparsers.add_parser("materialize-source")
    materialize.add_argument("--definition", required=True, type=Path)
    materialize.add_argument("--state-table", required=True, type=Path)
    materialize.add_argument("--fly2", required=True, type=Path)
    materialize.add_argument("--receipt", required=True, type=Path)
    materialize.add_argument("--geometry-contract", type=Path)
    materialize.add_argument("--accelerator-provider-receipt", type=Path)
    arguments = parser.parse_args()
    if arguments.command == "materialize-source":
        result = materialize_bunch_source_from_definition(
            definition_path=arguments.definition,
            state_table_path=arguments.state_table,
            fly2_path=arguments.fly2,
            receipt_path=arguments.receipt,
            geometry_contract_path=arguments.geometry_contract,
            accelerator_provider_receipt_path=arguments.accelerator_provider_receipt,
        )
        print(
            "MRTOF_BUNCH_SOURCE_MATERIALIZE=PASS "
            f"N={result['particle_count']} SHA256={result['particle_states_sha256']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
