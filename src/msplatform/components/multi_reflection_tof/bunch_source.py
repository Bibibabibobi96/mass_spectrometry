"""Validate declared MR birth cohorts against their ordered source rows."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.particle_count_policy import validate_standard_particle_count
from msplatform.particle_release.cylinder import (
    apply_controlled_position_pair, apply_controlled_slow_energy_pair,
    generate_center_axis_pair_halton_cylinder_phase_space, generate_halton_cylinder_phase_space,
)
from msplatform.components.multi_reflection_tof.bunch_timing import _CLOCK_BASIS
from msplatform.contracts.source_phase_space import (
    finite_source_value, source_vector3, normalize_source_direction,
)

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


def validate_bunch_receipt_identity(receipt: Any) -> None:
    """Check declared source/count/clock identity before admitting its files."""
    if (
        not isinstance(receipt, dict)
        or receipt.get("schema_version") != 1
        or receipt.get("role") != "mrtof_deterministic_ideal_bunch_source"
        or receipt.get("status") != "materialized"
        or receipt.get("sampling_method") not in {
            _SAMPLING_METHOD, _SLOW_ENERGY_SAMPLING_METHOD,
            _SLOW_ENERGY_PAIRS_SAMPLING_METHOD,
            _ABERRATION_SENTINEL_SAMPLING_METHOD,
            _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
            _LEGACY_SAMPLING_METHOD, _FORMAL_VOLUME_SAMPLING_METHOD, _GAUSSIAN_VOLUME_SAMPLING_METHOD,
        }
        or receipt.get("clock_basis") != _CLOCK_BASIS
    ):
        raise ModelContractError("bunch source receipt identity is invalid")
    cohort_role = receipt.get("cohort_role", _CONTROLLED_DIAGNOSTIC_COHORT_ROLE)
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise ModelContractError("bunch source cohort role is invalid")
    if (
        cohort_role == _FORMAL_VOLUME_COHORT_ROLE
        and receipt.get("sampling_method") not in {_FORMAL_VOLUME_SAMPLING_METHOD, _GAUSSIAN_VOLUME_SAMPLING_METHOD}
    ):
        raise ModelContractError("formal volume source has the wrong sampling method")
    species = receipt.get("species")
    if (
        not isinstance(species, dict)
        or finite_source_value(species.get("mass_th"), "bunch source mass") <= 0
        or type(species.get("charge_e")) is not int
        or species["charge_e"] == 0
    ):
        raise ModelContractError("bunch source receipt species is invalid")
    finite_source_value(receipt.get("common_time_of_birth_us"), "bunch source common birth time")
    if type(receipt.get("particle_count")) is not int or type(receipt.get("mother_particle_count")) is not int:
        raise ModelContractError("bunch source receipt has a nonstandard particle count")
    try:
        if receipt.get("sampling_method") == _SLOW_ENERGY_PAIRS_SAMPLING_METHOD:
            validate_positive_particle_count(receipt["particle_count"])
        else:
            validate_standard_particle_count(receipt["particle_count"])
        validate_standard_particle_count(receipt["mother_particle_count"])
    except (TypeError, ValueError) as error:
        raise ModelContractError("bunch source receipt has a nonstandard particle count") from error
    expected = receipt.get("expected_particle_ids")
    count = int(receipt["particle_count"])
    if int(receipt["mother_particle_count"]) < count:
        raise ModelContractError("bunch source mother cohort is smaller than its prefix")
    if expected != list(range(1, count + 1)):
        raise ModelContractError("bunch source receipt has the wrong ordered particle IDs")
    ids = json.dumps(expected, separators=(",", ":")).encode("utf-8")
    if receipt.get("expected_particle_ids_sha256") != hashlib.sha256(ids).hexdigest():
        raise ModelContractError("bunch source ordered-ID identity changed")


def validate_bunch_source_rows(receipt: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """Check actual nominal and diagnostic sentinel states without regenerating births."""
    count = int(receipt["particle_count"])
    expected = receipt["expected_particle_ids"]
    species = receipt["species"]
    cohort_role = receipt.get("cohort_role", _CONTROLLED_DIAGNOSTIC_COHORT_ROLE)
    if len(rows) != count or [int(row["particle_id"]) for row in rows] != expected:
        raise ModelContractError("bunch state table differs from its particle contract")
    nominal_center = receipt.get("nominal_center_state")
    if not isinstance(nominal_center, dict):
        nominal_center = receipt.get("center_particle_state")
    if (
        not isinstance(nominal_center, dict)
        or finite_source_value(nominal_center.get("mass_th"), "nominal center mass") <= 0.0
        or type(nominal_center.get("charge_e")) is not int
        or nominal_center["charge_e"] == 0
        or finite_source_value(nominal_center.get("kinetic_energy_ev"), "nominal center energy") <= 0.0
    ):
        raise ModelContractError("bunch nominal center state is invalid")
    source_vector3(nominal_center.get("position_workbench_mm"), "nominal center position")
    normalize_source_direction(source_vector3(nominal_center.get("direction_workbench"), "nominal center direction"))
    center = receipt.get("center_particle_state")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE and center is not None:
        raise ModelContractError("formal volume source cannot publish a center particle")
    if center is not None and (
        not isinstance(center, dict)
        or center.get("particle_id") != 1
        or int(rows[0]["particle_id"]) != 1
        or float(rows[0]["tob_us"]) != finite_source_value(center.get("tob_us"), "center tob")
        or float(rows[0]["mass_th"]) != finite_source_value(center.get("mass_th"), "center mass")
        or int(rows[0]["charge_e"]) != center.get("charge_e")
        or float(rows[0]["kinetic_energy_ev"]) != finite_source_value(center.get("kinetic_energy_ev"), "center energy")
        or [float(rows[0][key]) for key in ("x_mm", "y_mm", "z_mm")]
        != list(source_vector3(center.get("position_workbench_mm"), "center position"))
        or [float(rows[0][key]) for key in ("direction_x", "direction_y", "direction_z")]
        != list(normalize_source_direction(source_vector3(center.get("direction_workbench"), "center direction")))
    ):
        raise ModelContractError("bunch center particle differs from its state table")
    pair = receipt.get("controlled_focus_pair")
    if receipt.get("sampling_method") in {
        _SAMPLING_METHOD, _ABERRATION_SENTINEL_SAMPLING_METHOD,
        _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
    }:
        if (
            not isinstance(pair, dict)
            or pair.get("coordinate") != "z_mm"
            or pair.get("negative_particle_id") != 2
            or pair.get("positive_particle_id") != 3
            or pair.get("fixed_variables")
            != "position_x_y__kinetic_energy__direction__mass__charge__birth_time"
        ):
            raise ModelContractError("bunch controlled focus pair is missing")
        try:
            span = finite_source_value(pair.get("coordinate_span_mm"), "controlled focus span")
            center_row, negative_row, positive_row = rows[0], rows[1], rows[2]
        except IndexError as error:
            raise ModelContractError("bunch controlled focus pair is incomplete") from error
        fixed_columns = (
            "tob_us", "mass_th", "charge_e", "kinetic_energy_ev", "x_mm", "y_mm",
            "direction_x", "direction_y", "direction_z",
        )
        if (
            span <= 0.0
            or any(negative_row[name] != center_row[name] or positive_row[name] != center_row[name]
                   for name in fixed_columns)
            or not math.isclose(float(positive_row["z_mm"]) - float(negative_row["z_mm"]), span,
                                rel_tol=0.0, abs_tol=1e-12)
            or not math.isclose(
                (float(positive_row["z_mm"]) + float(negative_row["z_mm"])) / 2.0,
                float(center_row["z_mm"]), rel_tol=0.0, abs_tol=1e-12,
            )
        ):
            raise ModelContractError("bunch controlled focus pair differs from its state table")
    if receipt.get("sampling_method") == _SLOW_ENERGY_PAIRS_SAMPLING_METHOD:
        pairs = receipt.get("controlled_slow_energy_pairs")
        if (not isinstance(pairs, list) or not pairs
                or receipt.get("controlled_head_particle_count") != 1 + 2 * len(pairs)
                or receipt["particle_count"] != 1 + 2 * len(pairs)
                or "volume_particle_id_min" in receipt
                or any(receipt.get(key) is not None for key in (
                    "controlled_focus_pair", "controlled_slow_energy_pair",
                    "controlled_transverse_x_pair", "controlled_position_pairs"))):
            raise ModelContractError("bunch controlled slow-energy pairs are invalid")
        previous = 0.0
        for index, pair in enumerate(pairs):
            if not isinstance(pair, dict):
                raise ModelContractError("bunch controlled slow-energy pair must be an object")
            half = finite_source_value(pair.get("half_span_ev_per_charge"), "slow-energy half span")
            span = 2 * half * abs(species["charge_e"])
            if (half <= previous or pair.get("coordinate") != "release_slow_y_kinetic_energy_ev"
                    or pair.get("negative_particle_id") != 2 + 2 * index
                    or pair.get("positive_particle_id") != 3 + 2 * index
                    or pair.get("coordinate_span_ev") != span
                    or pair.get("fixed_variables") != "position__direction__mass__charge__birth_time"
                    or len(rows) < 3 + 2 * index):
                raise ModelContractError("bunch controlled slow-energy pairs differ")
            previous = half
            for row, sign in ((rows[1 + 2 * index], -1), (rows[2 + 2 * index], 1)):
                if (any(row[k] != rows[0][k] for k in (
                        "tob_us", "mass_th", "charge_e", "x_mm", "y_mm", "z_mm",
                        "direction_x", "direction_y", "direction_z"))
                        or not math.isclose(float(row["kinetic_energy_ev"]),
                            float(rows[0]["kinetic_energy_ev"]) + sign * span / 2,
                            rel_tol=0, abs_tol=1e-12)):
                    raise ModelContractError("bunch controlled slow-energy pairs differ from states")
    slow_pair = receipt.get("controlled_slow_energy_pair")
    if receipt.get("sampling_method") in {
        _SLOW_ENERGY_SAMPLING_METHOD, _ABERRATION_SENTINEL_SAMPLING_METHOD,
        _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
    }:
        expected_negative = (
            4 if receipt.get("sampling_method") in {
                _ABERRATION_SENTINEL_SAMPLING_METHOD,
                _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
            } else 2
        )
        expected_positive = expected_negative + 1
        if (
            not isinstance(slow_pair, dict)
            or slow_pair.get("coordinate") != "release_slow_y_kinetic_energy_ev"
            or slow_pair.get("negative_particle_id") != expected_negative
            or slow_pair.get("positive_particle_id") != expected_positive
            or slow_pair.get("fixed_variables")
            != "position__direction__mass__charge__birth_time"
        ):
            raise ModelContractError("bunch controlled slow-energy pair is missing")
        try:
            span = finite_source_value(slow_pair.get("coordinate_span_ev"), "controlled slow-energy span")
            center_row = rows[0]
            negative_row = rows[expected_negative - 1]
            positive_row = rows[expected_positive - 1]
        except IndexError as error:
            raise ModelContractError("bunch controlled slow-energy pair is incomplete") from error
        fixed_columns = (
            "tob_us", "mass_th", "charge_e", "x_mm", "y_mm", "z_mm",
            "direction_x", "direction_y", "direction_z",
        )
        if (
            span <= 0.0
            or any(negative_row[name] != center_row[name] or positive_row[name] != center_row[name]
                   for name in fixed_columns)
            or not math.isclose(
                float(positive_row["kinetic_energy_ev"])
                - float(negative_row["kinetic_energy_ev"]),
                span, rel_tol=0.0, abs_tol=1e-12,
            )
            or not math.isclose(
                (float(positive_row["kinetic_energy_ev"])
                 + float(negative_row["kinetic_energy_ev"])) / 2.0,
                float(center_row["kinetic_energy_ev"]), rel_tol=0.0, abs_tol=1e-12,
            )
        ):
            raise ModelContractError(
                "bunch controlled slow-energy pair differs from its state table"
            )
    x_pair = receipt.get("controlled_transverse_x_pair")
    if receipt.get("sampling_method") in {
        _ABERRATION_SENTINEL_SAMPLING_METHOD,
        _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
    }:
        if (
            not isinstance(x_pair, dict)
            or x_pair.get("coordinate") != "x_mm"
            or x_pair.get("negative_particle_id") != 6
            or x_pair.get("positive_particle_id") != 7
            or x_pair.get("fixed_variables")
            != "position_y_z__kinetic_energy__direction__mass__charge__birth_time"
        ):
            raise ModelContractError("bunch controlled transverse-x pair is missing")
        span = finite_source_value(x_pair.get("coordinate_span_mm"), "controlled transverse-x span")
        center_row, negative_row, positive_row = rows[0], rows[5], rows[6]
        fixed_columns = (
            "tob_us", "mass_th", "charge_e", "kinetic_energy_ev", "y_mm", "z_mm",
            "direction_x", "direction_y", "direction_z",
        )
        if (
            span <= 0.0
            or any(negative_row[name] != center_row[name] or positive_row[name] != center_row[name]
                   for name in fixed_columns)
            or not math.isclose(
                float(positive_row["x_mm"]) - float(negative_row["x_mm"]),
                span, rel_tol=0.0, abs_tol=1e-12,
            )
            or not math.isclose(
                (float(positive_row["x_mm"]) + float(negative_row["x_mm"])) / 2.0,
                float(center_row["x_mm"]), rel_tol=0.0, abs_tol=1e-12,
            )
        ):
            raise ModelContractError(
                "bunch controlled transverse-x pair differs from its state table"
            )
    position_pairs = receipt.get("controlled_position_pairs")
    if receipt.get("sampling_method") == _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD:
        if (
            not isinstance(position_pairs, list)
            or [pair.get("name") for pair in position_pairs if isinstance(pair, dict)]
            != ["local_z", "local_x", "envelope_y", "envelope_x", "envelope_z"]
            or receipt.get("controlled_head_particle_count") != 13
            or receipt.get("volume_particle_id_min") != 14
        ):
            raise ModelContractError("bunch controlled position-pair metadata is invalid")
        center_row = rows[0]
        coordinate_columns = {"x_mm", "y_mm", "z_mm"}
        for controlled_position_pair in position_pairs:
            coordinate = controlled_position_pair.get("coordinate")
            try:
                negative_id = int(controlled_position_pair["negative_particle_id"])
                positive_id = int(controlled_position_pair["positive_particle_id"])
                span = finite_source_value(
                    controlled_position_pair.get("coordinate_span_mm"),
                    "controlled position span",
                )
                negative_row = rows[negative_id - 1]
                positive_row = rows[positive_id - 1]
            except (IndexError, KeyError, TypeError, ValueError) as error:
                raise ModelContractError(
                    "bunch controlled position pair is incomplete"
                ) from error
            fixed_columns = set(center_row) - {"particle_id", coordinate}
            if (
                coordinate not in coordinate_columns
                or span <= 0.0
                or any(
                    negative_row[name] != center_row[name]
                    or positive_row[name] != center_row[name]
                    for name in fixed_columns
                )
                or not math.isclose(
                    float(positive_row[coordinate]) - float(negative_row[coordinate]),
                    span, rel_tol=0.0, abs_tol=1e-12,
                )
                or not math.isclose(
                    (float(positive_row[coordinate]) + float(negative_row[coordinate])) / 2.0,
                    float(center_row[coordinate]), rel_tol=0.0, abs_tol=1e-12,
                )
            ):
                raise ModelContractError(
                    "bunch controlled position pair differs from its state table"
                )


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
        raise ModelContractError(str(error)) from error
    if mother_particle_count < particle_count:
        raise ModelContractError("particle count must be a mother-cohort prefix")
    if any(axis not in (0, 1, 2) for axis in aperture_plane_axes) or len(set(aperture_plane_axes)) != 2:
        raise ModelContractError("aperture plane axes must be two unique axes")
    if acceleration_axis not in (0, 1, 2) or acceleration_axis in aperture_plane_axes:
        raise ModelContractError("acceleration axis must complement the aperture plane")
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise ModelContractError("source cohort role is invalid")
    if kinetic_energy_distribution not in {"uniform", "gaussian"}:
        raise ModelContractError("unsupported kinetic-energy distribution")
    if kinetic_energy_distribution == "gaussian" and (
        cohort_role != _FORMAL_VOLUME_COHORT_ROLE
        or list(nominal_direction_workbench) != [0.0, 1.0, 0.0]
        or angular_full_width_deg != 0.0
    ):
        raise ModelContractError("Gaussian release Ey requires formal volume and zero-angle +y direction")
    if kinetic_energy_distribution == "uniform" and kinetic_energy_sigma_ev is not None:
        raise ModelContractError("uniform energy does not accept sigma")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE and any(value is not None for value in (
        controlled_focus_half_span_mm,
        controlled_slow_energy_half_span_ev_per_charge,
        controlled_slow_energy_half_spans_ev_per_charge,
        controlled_envelope_half_span_fraction,
    )):
        raise ModelContractError("formal volume cohort cannot contain controlled sentinels")
    sampler = (
        generate_halton_cylinder_phase_space
        if cohort_role == _FORMAL_VOLUME_COHORT_ROLE
        else generate_center_axis_pair_halton_cylinder_phase_space
    )
    sampler_arguments = {
        "particle_count": particle_count,
        "center_mm": source_vector3(center_workbench_mm, "source centre"),
        "transverse_axes": aperture_plane_axes,
        "axis": acceleration_axis,
        "radius_mm": finite_source_value(position_radius_mm, "position radius"),
        "height_mm": finite_source_value(acceleration_axis_full_width_mm, "axial full width"),
        "kinetic_energy_center_ev": finite_source_value(kinetic_energy_center_ev, "kinetic-energy centre"),
        "kinetic_energy_full_width_ev": finite_source_value(kinetic_energy_full_width_ev, "kinetic-energy full width"),
        "nominal_direction": source_vector3(nominal_direction_workbench, "nominal direction"),
        "angular_full_width_deg": finite_source_value(angular_full_width_deg, "angular full width"),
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
        raise ModelContractError(str(error)) from error
    mass = finite_source_value(mass_th, "particle mass")
    tob = finite_source_value(common_time_of_birth_us, "common time of birth")
    if mass <= 0 or type(charge_e) is not int or charge_e == 0:
        raise ModelContractError("source species and energy envelope must be physical")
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
            raise ModelContractError("slow-energy span list cannot mix controlled heads")
        spans = [finite_source_value(value, "controlled slow-energy half span") for value in spans]
        if any(value <= 0 for value in spans) or spans != sorted(set(spans)):
            raise ModelContractError("slow-energy half spans must be positive and increasing")
        if len(states) != 1 + 2 * len(spans):
            raise ModelContractError("slow-energy pair-list source must contain only its controlled head")
        for index, span in enumerate(spans):
            try:
                states = apply_controlled_slow_energy_pair(
                    states, charge_state=charge_e, half_span_ev_per_charge=span,
                    negative_particle_id=2 + 2 * index, positive_particle_id=3 + 2 * index,
                )
            except ValueError as error:
                raise ModelContractError(str(error)) from error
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
                    fraction = finite_source_value(
                        controlled_envelope_half_span_fraction,
                        "controlled envelope half-span fraction",
                    )
                    if not 0.0 < fraction <= 1.0:
                        raise ModelContractError(
                            "controlled envelope half-span fraction must be in (0, 1]"
                        )
                    if len(states) < 13:
                        raise ModelContractError(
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
            raise ModelContractError(str(error)) from error
    return states


def bunch_identity(states: Sequence[Mapping[str, Any]], mother_particle_count: int) -> dict[str, Any]:
    """Return the exact ordered state and particle-ID identities."""
    try:
        validate_standard_particle_count(mother_particle_count)
    except ValueError as error:
        raise ModelContractError(str(error)) from error
    if mother_particle_count < len(states):
        raise ModelContractError("mother cohort cannot be smaller than its materialized prefix")
    particle_ids = [int(state["particle_id"]) for state in states]
    if particle_ids != list(range(1, len(states) + 1)):
        raise ModelContractError("bunch particle IDs must be contiguous and one-based")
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
