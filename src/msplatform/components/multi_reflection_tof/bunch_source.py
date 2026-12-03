"""Validate declared MR birth cohorts against their ordered source rows."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.particle_count_policy import validate_standard_particle_count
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
        raise CandidateContractError("bunch source receipt identity is invalid")
    cohort_role = receipt.get("cohort_role", _CONTROLLED_DIAGNOSTIC_COHORT_ROLE)
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise CandidateContractError("bunch source cohort role is invalid")
    if (
        cohort_role == _FORMAL_VOLUME_COHORT_ROLE
        and receipt.get("sampling_method") not in {_FORMAL_VOLUME_SAMPLING_METHOD, _GAUSSIAN_VOLUME_SAMPLING_METHOD}
    ):
        raise CandidateContractError("formal volume source has the wrong sampling method")
    species = receipt.get("species")
    if (
        not isinstance(species, dict)
        or finite_source_value(species.get("mass_th"), "bunch source mass") <= 0
        or type(species.get("charge_e")) is not int
        or species["charge_e"] == 0
    ):
        raise CandidateContractError("bunch source receipt species is invalid")
    finite_source_value(receipt.get("common_time_of_birth_us"), "bunch source common birth time")
    if type(receipt.get("particle_count")) is not int or type(receipt.get("mother_particle_count")) is not int:
        raise CandidateContractError("bunch source receipt has a nonstandard particle count")
    try:
        if receipt.get("sampling_method") == _SLOW_ENERGY_PAIRS_SAMPLING_METHOD:
            validate_positive_particle_count(receipt["particle_count"])
        else:
            validate_standard_particle_count(receipt["particle_count"])
        validate_standard_particle_count(receipt["mother_particle_count"])
    except (TypeError, ValueError) as error:
        raise CandidateContractError("bunch source receipt has a nonstandard particle count") from error
    expected = receipt.get("expected_particle_ids")
    count = int(receipt["particle_count"])
    if int(receipt["mother_particle_count"]) < count:
        raise CandidateContractError("bunch source mother cohort is smaller than its prefix")
    if expected != list(range(1, count + 1)):
        raise CandidateContractError("bunch source receipt has the wrong ordered particle IDs")
    ids = json.dumps(expected, separators=(",", ":")).encode("utf-8")
    if receipt.get("expected_particle_ids_sha256") != hashlib.sha256(ids).hexdigest():
        raise CandidateContractError("bunch source ordered-ID identity changed")

def validate_bunch_source_rows(receipt: Mapping[str, Any], rows: Sequence[Mapping[str, str]]) -> None:
    """Check actual nominal and diagnostic sentinel states without regenerating births."""
    count = int(receipt["particle_count"])
    expected = receipt["expected_particle_ids"]
    species = receipt["species"]
    cohort_role = receipt.get("cohort_role", _CONTROLLED_DIAGNOSTIC_COHORT_ROLE)
    if len(rows) != count or [int(row["particle_id"]) for row in rows] != expected:
        raise CandidateContractError("bunch state table differs from its particle contract")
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
        raise CandidateContractError("bunch nominal center state is invalid")
    source_vector3(nominal_center.get("position_workbench_mm"), "nominal center position")
    normalize_source_direction(source_vector3(nominal_center.get("direction_workbench"), "nominal center direction"))
    center = receipt.get("center_particle_state")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE and center is not None:
        raise CandidateContractError("formal volume source cannot publish a center particle")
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
        raise CandidateContractError("bunch center particle differs from its state table")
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
            raise CandidateContractError("bunch controlled focus pair is missing")
        try:
            span = finite_source_value(pair.get("coordinate_span_mm"), "controlled focus span")
            center_row, negative_row, positive_row = rows[0], rows[1], rows[2]
        except IndexError as error:
            raise CandidateContractError("bunch controlled focus pair is incomplete") from error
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
            raise CandidateContractError("bunch controlled focus pair differs from its state table")
    if receipt.get("sampling_method") == _SLOW_ENERGY_PAIRS_SAMPLING_METHOD:
        pairs = receipt.get("controlled_slow_energy_pairs")
        if (not isinstance(pairs, list) or not pairs
                or receipt.get("controlled_head_particle_count") != 1 + 2 * len(pairs)
                or receipt["particle_count"] != 1 + 2 * len(pairs)
                or "volume_particle_id_min" in receipt
                or any(receipt.get(key) is not None for key in (
                    "controlled_focus_pair", "controlled_slow_energy_pair",
                    "controlled_transverse_x_pair", "controlled_position_pairs"))):
            raise CandidateContractError("bunch controlled slow-energy pairs are invalid")
        previous = 0.0
        for index, pair in enumerate(pairs):
            if not isinstance(pair, dict):
                raise CandidateContractError("bunch controlled slow-energy pair must be an object")
            half = finite_source_value(pair.get("half_span_ev_per_charge"), "slow-energy half span")
            span = 2 * half * abs(species["charge_e"])
            if (half <= previous or pair.get("coordinate") != "release_slow_y_kinetic_energy_ev"
                    or pair.get("negative_particle_id") != 2 + 2 * index
                    or pair.get("positive_particle_id") != 3 + 2 * index
                    or pair.get("coordinate_span_ev") != span
                    or pair.get("fixed_variables") != "position__direction__mass__charge__birth_time"
                    or len(rows) < 3 + 2 * index):
                raise CandidateContractError("bunch controlled slow-energy pairs differ")
            previous = half
            for row, sign in ((rows[1 + 2 * index], -1), (rows[2 + 2 * index], 1)):
                if (any(row[k] != rows[0][k] for k in (
                        "tob_us", "mass_th", "charge_e", "x_mm", "y_mm", "z_mm",
                        "direction_x", "direction_y", "direction_z"))
                        or not math.isclose(float(row["kinetic_energy_ev"]),
                            float(rows[0]["kinetic_energy_ev"]) + sign * span / 2,
                            rel_tol=0, abs_tol=1e-12)):
                    raise CandidateContractError("bunch controlled slow-energy pairs differ from states")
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
            raise CandidateContractError("bunch controlled slow-energy pair is missing")
        try:
            span = finite_source_value(slow_pair.get("coordinate_span_ev"), "controlled slow-energy span")
            center_row = rows[0]
            negative_row = rows[expected_negative - 1]
            positive_row = rows[expected_positive - 1]
        except IndexError as error:
            raise CandidateContractError("bunch controlled slow-energy pair is incomplete") from error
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
            raise CandidateContractError(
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
            raise CandidateContractError("bunch controlled transverse-x pair is missing")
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
            raise CandidateContractError(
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
            raise CandidateContractError("bunch controlled position-pair metadata is invalid")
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
                raise CandidateContractError(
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
                raise CandidateContractError(
                    "bunch controlled position pair differs from its state table"
                )
