"""Neutral detector-census closure, hit selection and diagnostic statistics."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from msplatform.analysis.spectra.widths import FWHM_FACTOR


PARTICLE_COLUMNS = [
    "Mode", "Distribution", "Ion", "MassAmu", "ChargeState", "X0Mm",
    "Y0Mm", "Z0Mm", "EnergyEv", "TofUs", "InstrumentTimeUs", "XMm",
    "YMm", "RadiusMm", "ZmaxMm", "Hit",
]


def _finite_or_none(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def _mean(values: np.ndarray) -> float:
    return float(np.mean(values)) if values.size else math.nan


def _sample_std(values: np.ndarray) -> float:
    return float(np.std(values, ddof=1)) if values.size >= 2 else math.nan


def _correlation(left: np.ndarray, right: np.ndarray) -> float:
    if left.size != right.size or left.size < 2:
        return math.nan
    if np.ptp(left) == 0 or np.ptp(right) == 0:
        return math.nan
    return float(np.corrcoef(left, right)[0, 1])


def analyze_detector_census(
    initial: pd.DataFrame,
    crossings: pd.DataFrame,
    *,
    log_path: Path,
    ion_path: Path,
    mode: str,
    distribution: str,
    detector_radius_mm: float,
    allow_incomplete_census: bool,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Close a canonical source/crossing census and compute equal-ID metrics.

    ``initial`` contains the complete caller-selected source population and
    ``crossings`` contains at most one finite, birth-relative record per source
    ID. Distances are mm, times are us and energies are eV. The explicit radius
    selects hits; it does not infer physical loss for unobserved particles.
    Input paths are provenance only and are never read. The returned CSV schema,
    null policy and metadata retain the existing diagnostic contract.
    """
    if not math.isfinite(detector_radius_mm) or detector_radius_mm <= 0:
        raise ValueError("detector_radius_mm must be finite and positive")
    initial = initial.set_index("Ion", drop=False)
    observed_ids = set(crossings["Ion"].astype(int))
    full = crossings.copy()
    full["Mode"] = mode
    full["Distribution"] = distribution
    full["Hit"] = full["RadiusMm"] <= detector_radius_mm
    missing = initial.index.difference(crossings["Ion"] if not crossings.empty else [])
    if len(missing):
        missing_rows = initial.loc[missing].reset_index(drop=True)
        missing_rows = missing_rows.assign(
            Mode=mode,
            Distribution=distribution,
            TofUs=np.nan,
            InstrumentTimeUs=np.nan,
            XMm=np.nan,
            YMm=np.nan,
            RadiusMm=np.nan,
            ZmaxMm=np.nan,
            Hit=False,
        )
        full = (
            missing_rows[PARTICLE_COLUMNS].copy() if full.empty
            else pd.concat([full, missing_rows[PARTICLE_COLUMNS]], ignore_index=True)
        )
    full = full[PARTICLE_COLUMNS]
    full["Hit"] = full["Hit"].astype(bool)
    full["ObservationStatus"] = np.where(
        full["Ion"].isin(observed_ids), "recorded_crossing", "not_observed"
    )
    full = full.sort_values("Ion").reset_index(drop=True)

    hits = full[full["Hit"]]
    misses = full[~full["Hit"]]
    hit_tof = hits["TofUs"].to_numpy(dtype=float)
    std_tof_us = _sample_std(hit_tof)
    fwhm_tof_us = float(FWHM_FACTOR * std_tof_us)
    peak_status = (
        "no_hits" if hit_tof.size == 0 else
        "insufficient_samples" if hit_tof.size < 2 else
        "zero_variance" if std_tof_us == 0 else "computed"
    )
    proxy_resolution = (
        _mean(hit_tof) / (2.0 * fwhm_tof_us)
        if peak_status == "computed" else math.nan
    )

    def values(frame: pd.DataFrame, column: str) -> np.ndarray:
        return frame[column].to_numpy(dtype=float)

    summary = {
        "DiagnosticMethod": "birth_relative_sample_sigma_gaussian_proxy_v1",
        "TofTimeReference": "particle_birth",
        "ResolutionClaim": False,
        "PeakStatus": peak_status,
        "SourceParticleIds": initial["Ion"].astype(int).tolist(),
        "CrossingParticleIds": sorted(observed_ids),
        "HitParticleIds": hits["Ion"].astype(int).tolist(),
        "UnobservedParticleIds": [int(ion) for ion in missing],
        "Mode": mode,
        "Distribution": distribution,
        "Emitted": int(len(initial)),
        "Crossed": int(len(crossings)),
        "Unobserved": int(len(missing)),
        "Hit": int(len(hits)),
        "EfficiencyPct": 100.0 * len(hits) / len(initial),
        "MeanTofUs": _finite_or_none(_mean(hit_tof)),
        "StdTofNs": _finite_or_none(1000.0 * std_tof_us),
        "GaussianProxyFwhmTofNs": _finite_or_none(1000.0 * fwhm_tof_us),
        "GaussianProxyTimeEquivalentResolution": _finite_or_none(proxy_resolution),
        "AllCrossingStdTofNs": _finite_or_none(
            1000.0 * _sample_std(values(crossings, "TofUs"))
        ),
        "MaxHitRadiusMm": _finite_or_none(
            float(hits["RadiusMm"].max()) if len(hits) else math.nan
        ),
        "MaxCrossingRadiusMm": _finite_or_none(
            float(crossings["RadiusMm"].max()) if len(crossings) else math.nan
        ),
        "MeanZmaxMm": _finite_or_none(_mean(values(crossings, "ZmaxMm"))),
        "CorrTofX0": _finite_or_none(_correlation(values(hits, "X0Mm"), hit_tof)),
        "CorrTofY0": _finite_or_none(_correlation(values(hits, "Y0Mm"), hit_tof)),
        "CorrTofZ0": _finite_or_none(_correlation(values(hits, "Z0Mm"), hit_tof)),
        "CorrTofEnergy": _finite_or_none(
            _correlation(values(hits, "EnergyEv"), hit_tof)
        ),
        "CorrRadiusX0": _finite_or_none(
            _correlation(values(crossings, "X0Mm"), values(crossings, "RadiusMm"))
        ),
        "CorrRadiusY0": _finite_or_none(
            _correlation(values(crossings, "Y0Mm"), values(crossings, "RadiusMm"))
        ),
        "CorrRadiusZ0": _finite_or_none(
            _correlation(values(crossings, "Z0Mm"), values(crossings, "RadiusMm"))
        ),
        "CorrRadiusEnergy": _finite_or_none(
            _correlation(values(crossings, "EnergyEv"), values(crossings, "RadiusMm"))
        ),
        "HitMeanZ0Mm": _finite_or_none(_mean(values(hits, "Z0Mm"))),
        "MissMeanZ0Mm": _finite_or_none(_mean(values(misses, "Z0Mm"))),
        "HitMeanEnergyEv": _finite_or_none(_mean(values(hits, "EnergyEv"))),
        "MissMeanEnergyEv": _finite_or_none(_mean(values(misses, "EnergyEv"))),
        "Log": str(log_path.resolve()),
        "analysis_metadata": {
            "schema_version": 1,
            "method_id": "birth_relative_sample_sigma_gaussian_proxy_v1",
            "status": peak_status,
            "scientific_qualification": "not_assessed",
            "resolution_claim_allowed": False,
            "sample_sigma_ddof": 1,
            "weight_policy": "equal_particle_ids",
            "sample_unit": "original_source_particle_id",
            "sample_count": int(len(hits)),
            "weight_sum": float(len(hits)),
            "effective_sample_count": float(len(hits)),
            "settings": {
                "gaussian_sigma_to_fwhm_factor": FWHM_FACTOR,
                "detector_radius_mm": detector_radius_mm,
                "allow_incomplete_census": allow_incomplete_census,
            },
            "units": {"tof": "us", "time_width": "ns", "position": "mm", "energy": "eV"},
            "time_reference": {
                "kind": "particle_birth",
                "expression": "detector_crossing.t - ION.TobUs",
                "clock_qualification": "birth_relative_only_no_pulse_epoch",
            },
            "observation": {
                "event": "detector_crossing",
                "multiplicity": "one_recorded_event_per_original_source_id",
                "hit_selection": "recorded RadiusMm <= detector_radius_mm",
                "unobserved_policy": "retain_source_id_as_not_observed; no_physical_loss_inference",
                "source_ion_file": str(ion_path.resolve()),
                "event_log": str(log_path.resolve()),
            },
            "metric_scope": {
                "primary_peak": "hits",
                "AllCrossingStdTofNs": "recorded_crossings",
                "CorrTof": "hits",
                "CorrRadius": "recorded_crossings",
                "MissMean": "non_hits_including_unobserved_source_ids",
            },
            "cohorts": {
                name: {"sample_count": count, "weight_sum": float(count),
                       "effective_sample_count": float(count)}
                for name, count in (
                    ("source", len(initial)), ("recorded_crossings", len(crossings)),
                    ("hits", len(hits)), ("non_hits_including_unobserved_source_ids", len(misses)),
                )
            },
            "width_definition": "FWHM_FACTOR * sample_std(hit_tof, ddof=1); Gaussian proxy, not direct half-height width",
            "time_equivalent_ratio_definition": "mean(hit_tof) / (2 * Gaussian proxy width); no mass-resolution qualification",
            "null_policy": "empty/singleton sample width is null; zero variance width is zero and ratio is null",
        },
    }
    return full, summary
