"""Detector-blind axial residual comparison; no research authorization or file IO."""

from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, TYPE_CHECKING
import hashlib
import json
import numpy as np
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts
from msplatform.io.file_identity import canonical_json_sha256

if TYPE_CHECKING:
    from msplatform.results.oa_pre_pulse_source import FrozenPrePulseSource

_DEGREES = (1, 2, 3)
_ROLES = ("development", "validation", "optimization", "locked_test")
DEFAULT_ROLE_UPPER_BOUNDS = (("development", 0.50), ("validation", 0.70), ("optimization", 0.85), ("locked_test", 1.0))
TRIPLET_GAPS_MM = (0.0, 51.2, 102.4)


@dataclass(frozen=True)
class ConnectorResidualSource:
    source: FrozenPrePulseSource
    state_record: Mapping
    evidence_record: Mapping
    mother_count: int
    screened_count: int
    checkpoint_kind: str
    screened_id_sha256: str | None = None


def _fit_polynomial(z_mm: np.ndarray, vz_m_per_s: np.ndarray, degree: int) -> tuple[np.ndarray, float, float]:
    if degree not in _DEGREES or z_mm.size <= degree + 1:
        raise ValueError("axial polynomial fit is underdetermined")
    center = float(np.mean(z_mm))
    scale = float(np.std(z_mm))
    if not np.isfinite(scale) or scale <= np.finfo(float).eps:
        raise ValueError("axial coordinate has zero scale")
    features = np.vander((z_mm - center) / scale, N=degree + 1, increasing=True)
    coefficients, _, rank, _ = np.linalg.lstsq(features, vz_m_per_s, rcond=None)
    if rank != features.shape[1]:
        raise ValueError("axial polynomial fit is rank deficient")
    return coefficients, center, scale


def _predict_polynomial(z_mm: np.ndarray, fit: tuple[np.ndarray, float, float]) -> np.ndarray:
    coefficients, center, scale = fit
    features = np.vander((z_mm - center) / scale, N=coefficients.size, increasing=True)
    return features @ coefficients


def _select_model(
    z_development: np.ndarray,
    vz_development: np.ndarray,
    z_validation: np.ndarray,
    vz_validation: np.ndarray,
) -> tuple[int, tuple[np.ndarray, float, float], dict[str, float]]:
    scores: dict[str, float] = {}
    fits: dict[int, tuple[np.ndarray, float, float]] = {}
    for degree in _DEGREES:
        fit = _fit_polynomial(z_development, vz_development, degree)
        fits[degree] = fit
        residual = vz_validation - _predict_polynomial(z_validation, fit)
        scores[str(degree)] = float(np.mean(residual * residual))
    selected = min(_DEGREES, key=lambda degree: (scores[str(degree)], degree))
    return selected, fits[selected], scores


def _roles_by_id(
    ids: Iterable[int],
    *,
    salt: str,
    role_upper_bounds: tuple[tuple[str, float], ...],
) -> dict[int, str]:
    return {
        item.particle_id: item.role
        for item in assign_detector_blind_cohorts(
            ids,
            salt=salt,
            role_upper_bounds=role_upper_bounds,
        )
    }


def _arm_model(
    source: FrozenPrePulseSource,
    *,
    salt: str,
    role_upper_bounds: tuple[tuple[str, float], ...] = DEFAULT_ROLE_UPPER_BOUNDS,
) -> tuple[dict[int, str], int, tuple[np.ndarray, float, float], dict[str, float]]:
    roles = _roles_by_id(source.particle_ids, salt=salt, role_upper_bounds=role_upper_bounds)
    z_mm = source.state[:, 2]
    vz_m_per_s = source.state[:, 5]
    masks = {
        role: np.asarray([roles[int(identifier)] == role for identifier in source.particle_ids]) for role in _ROLES
    }
    if masks["development"].sum() < 8 or masks["validation"].sum() < 4:
        raise ValueError("source lacks sufficient detector-blind model-selection rows")
    degree, fit, scores = _select_model(
        z_mm[masks["development"]],
        vz_m_per_s[masks["development"]],
        z_mm[masks["validation"]],
        vz_m_per_s[masks["validation"]],
    )
    return roles, degree, fit, scores


def _locked_residuals(
    source: FrozenPrePulseSource,
    roles: dict[int, str],
    fit: tuple[np.ndarray, float, float],
    ids: list[int],
) -> np.ndarray:
    by_id = {int(identifier): index for index, identifier in enumerate(source.particle_ids)}
    if any(roles[identifier] != "locked_test" or identifier not in by_id for identifier in ids):
        raise ValueError("paired comparison IDs must be common locked-test source IDs")
    indices = np.asarray([by_id[identifier] for identifier in ids], dtype=int)
    return source.state[indices, 5] - _predict_polynomial(source.state[indices, 2], fit)


def _bootstrap_mean_difference(values: np.ndarray, *, replicates: int, seed: int) -> dict[str, float]:
    if replicates < 1 or values.size < 1:
        raise ValueError("bootstrap requires positive replicates and paired values")
    generator = np.random.default_rng(seed)
    indices = generator.integers(0, values.size, size=(replicates, values.size))
    samples = np.mean(values[indices], axis=1)
    return {
        "point_estimate": float(np.mean(values)),
        "lower_95": float(np.quantile(samples, 0.025)),
        "upper_95": float(np.quantile(samples, 0.975)),
    }


def compare_connector_residuals(
    *,
    first: ConnectorResidualSource,
    second: ConnectorResidualSource,
    cohort_salt: str,
    bootstrap_replicates: int,
    bootstrap_seed: int,
    role_upper_bounds: tuple[tuple[str, float], ...] = DEFAULT_ROLE_UPPER_BOUNDS,
) -> dict[str, Any]:
    """Return paired locked-test axial residual diagnostics for two connector gaps."""

    if first.mother_count != second.mother_count:
        raise ValueError("connector-gap comparison requires one shared mother count")
    if first.checkpoint_kind != second.checkpoint_kind:
        raise ValueError("connector-gap comparison cannot mix pre-pulse source modes")
    if (
        first.screened_id_sha256 is not None
        and second.screened_id_sha256 is not None
        and first.screened_id_sha256 != second.screened_id_sha256
    ):
        raise ValueError("connector-gap arms do not share one screened particle-ID cohort")
    first_roles, first_degree, first_fit, first_scores = _arm_model(
        first.source,
        salt=cohort_salt,
        role_upper_bounds=role_upper_bounds,
    )
    second_roles, second_degree, second_fit, second_scores = _arm_model(
        second.source,
        salt=cohort_salt,
        role_upper_bounds=role_upper_bounds,
    )
    common_locked_ids = sorted(
        set(first_roles).intersection(second_roles)
        & {identifier for identifier, role in first_roles.items() if role == "locked_test"}
        & {identifier for identifier, role in second_roles.items() if role == "locked_test"}
    )
    if len(common_locked_ids) < 32:
        raise ValueError("fewer than 32 common locked-test IDs cannot support the diagnostic")
    first_residual = _locked_residuals(first.source, first_roles, first_fit, common_locked_ids)
    second_residual = _locked_residuals(second.source, second_roles, second_fit, common_locked_ids)
    squared_difference = second_residual * second_residual - first_residual * first_residual
    paired = _bootstrap_mean_difference(squared_difference, replicates=bootstrap_replicates, seed=bootstrap_seed)
    first_mse = float(np.mean(first_residual * first_residual))
    second_mse = float(np.mean(second_residual * second_residual))
    return {
        "schema_version": 2,
        "role": "oa_connector_residual_pair",
        "research_authorization": False,
        "qualification": "DETECTOR_BLIND_SOURCE_ONLY",
        "claim_limit": "Paired OA-pre-pulse phase-space diagnostic only; no detector, peak-width, transmission, optimization or formal claim.",
        "cohort": {
            "salt": cohort_salt,
            "role_upper_bounds": dict(role_upper_bounds),
            "mother_count": first.mother_count,
            "common_locked_test_count": len(common_locked_ids),
            "common_locked_test_id_sha256": hashlib.sha256(
                json.dumps(common_locked_ids, separators=(",", ":")).encode("utf-8")
            )
            .hexdigest()
            .upper(),
        },
        "arms": [
            {
                "state_table": dict(item.state_record),
                "evidence_receipt": dict(item.evidence_record),
                "checkpoint": {"kind": item.checkpoint_kind, "instrument_time_us": item.source.instrument_time_us},
                "census": {
                    "mother_count": item.mother_count,
                    "screened_count": item.screened_count,
                    "screened_particle_id_sha256": item.screened_id_sha256,
                    "observed_pre_pulse_count": int(item.source.particle_ids.size),
                    "unobserved_or_lost_count": item.mother_count - int(item.source.particle_ids.size),
                },
                "selected_polynomial_degree": degree,
                "validation_mse_m2_per_s2": scores,
            }
            for item, degree, scores in ((first, first_degree, first_scores), (second, second_degree, second_scores))
        ],
        "paired_locked_axial_residual": {
            "first_rms_m_per_s": float(np.sqrt(first_mse)),
            "second_rms_m_per_s": float(np.sqrt(second_mse)),
            "second_minus_first_mse_m2_per_s2": paired,
            "relative_mse_change": float(second_mse / first_mse - 1.0) if first_mse > 0.0 else None,
        },
        "claims_supported": [
            (
                "The two arms use PRE_PULSE_EQUIVALENT OA-pre-pulse time-series states and deterministic ID roles."
                if first.checkpoint_kind == "pulse_disabled_time_series"
                else "The two arms use integration-fixed OA-pre-pulse states and deterministic ID roles."
            ),
            "The reported residual difference is evaluated only on common locked-test source IDs while each arm retains its full mother-cohort loss census.",
        ],
        "claims_prohibited": [
            "A common-ID residual statistic proves a peak-width, resolution, transmission, or connector-gap optimum.",
            "Observed residual change has a detector-level or engineering interpretation without the subsequent locked particle campaign.",
        ],
    }


def _arm_record(gap_mm: float, source: ConnectorResidualSource, identity: dict[str, Any]) -> dict[str, Any]:
    mode_equivalence = identity.get("mode_equivalence")
    return {
        "gap_mm": gap_mm,
        "checkpoint_kind": source.checkpoint_kind,
        "source_mode": (
            "PRE_PULSE_EQUIVALENT_TIME_SERIES"
            if source.checkpoint_kind == "pulse_disabled_time_series"
            else "INTEGRATION_FIXED_PULSE"
        ),
        "state_table": dict(source.state_record),
        "evidence_receipt": dict(source.evidence_record),
        "census": {
            "mother_count": source.mother_count,
            "screened_count": source.screened_count,
            "observed_pre_pulse_count": int(source.source.particle_ids.size),
            "unobserved_or_lost_count": source.mother_count - int(source.source.particle_ids.size),
        },
        "archived_identity_sha256": canonical_json_sha256(identity["identity"]),
        **({"mode_equivalence": mode_equivalence} if mode_equivalence is not None else {}),
    }


def compare_connector_residual_triplet(
    loaded,
    *,
    required_checkpoint_kind,
    cohort_salt,
    bootstrap_replicates,
    bootstrap_seed,
    role_upper_bounds=DEFAULT_ROLE_UPPER_BOUNDS,
    failures=(),
):
    failures = list(failures)
    loaded = sorted(loaded, key=lambda item: item[0])
    if len(loaded) != 3:
        failures.append("three source arms are required")
    if any(item[1].checkpoint_kind != required_checkpoint_kind for item in loaded):
        failures.append("triplet arms must use the required uniform checkpoint kind")
    if len(loaded) == 3:
        if tuple(item[0] for item in loaded) != TRIPLET_GAPS_MM:
            failures.append("arms must be exactly the 0, 51.2, and 102.4 mm sequence")
        if len({item[1].mother_count for item in loaded}) != 1 or loaded[0][1].mother_count != 5000:
            failures.append("all arms must retain the same N=5000 mother cohort")
        if any(item[2]["identity"] != loaded[0][2]["identity"] for item in loaded[1:]):
            failures.append("triplet arms do not share the frozen source, geometry, design, and numerical identity")
    comparisons = []
    if not failures:
        for first, second in zip(loaded, loaded[1:]):
            try:
                value = compare_connector_residuals(
                    first=first[1],
                    second=second[1],
                    cohort_salt=cohort_salt,
                    bootstrap_replicates=bootstrap_replicates,
                    bootstrap_seed=bootstrap_seed,
                    role_upper_bounds=role_upper_bounds,
                )
                comparisons.append(dict(from_gap_mm=first[0], to_gap_mm=second[0], result=value))
            except ValueError as error:
                failures.append(f"{first[0]:g}-to-{second[0]:g} mm comparison: {error}")
    return dict(
        schema_version=2,
        role="oa_connector_residual_triplet",
        research_authorization=False,
        scientific_checks_passed=not failures,
        conclusion="DIAGNOSTIC_COMPLETE" if not failures else "INCONCLUSIVE_REVISE",
        claim_limit="Recorded detector-blind source residual and complete mother census only. No C1/C2_J3 approval, detector, transmission or performance claim.",
        metrics=dict(
            required_checkpoint_kind=required_checkpoint_kind,
            cohort_partition=dict(role_upper_bounds=dict(role_upper_bounds)),
            arms=[_arm_record(*item) for item in loaded],
            adjacent_locked_residual_comparisons=comparisons,
            all_full_mother_denominators_retained=len(loaded) == 3
            and all(item[1].mother_count == 5000 for item in loaded),
        ),
        failures=failures,
    )
