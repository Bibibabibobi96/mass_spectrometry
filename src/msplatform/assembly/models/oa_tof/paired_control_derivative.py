"""Paired five-point OA control derivatives and their declared scientific gates."""
from __future__ import annotations
import math
import numpy as np

C3_SCALES=(-2.0,-1.0,0.0,1.0,2.0)
C3_EVENTS = (
    "pre_pulse_state",
    "accelerator_grid1_forward",
    "accelerator_intermediate2_forward",
    "local_accelerator_exit",
    "accelerator_focus_forward",
    "reflectron_entrance_forward",
    "reflectron_midgrid_forward",
    "reflectron_turning_point",
    "reflectron_exit_return",
    "detector_crossing",
)

def _scale_key(value: float) -> str:
    return f"{value:+.0f}h"

def _bootstrap_mean_difference(
    first: np.ndarray, second: np.ndarray, *, seed: int, replicates: int,
) -> tuple[float, float]:
    generator = np.random.default_rng(seed)
    values = np.empty(replicates, dtype=float)
    for index in range(replicates):
        sample = generator.integers(0, first.size, first.size)
        values[index] = float(np.mean(first[sample] - second[sample]))
    return float(np.quantile(values, 0.025)), float(np.quantile(values, 0.975))

def compare_local_control_derivatives(observations,*,bootstrap_seed=20260825,bootstrap_replicates=400,axis_reference_derivative_ns_per_h=None):
    """Preserve paired sample arrays, bootstrap and the existing five-percent gates."""
    if set(observations)!=set(C3_SCALES):
        raise ValueError('C3 requires exactly the five paired observation scales')
    pulses = {item["pulse_time_us"] for item in observations.values()}
    if len(pulses) != 1:
        raise ValueError("C3 points use different effective pulse times")
    segment_sets = {scale: set(item["local_accelerator_segment_times_ns"]) for scale, item in observations.items()}
    first = segment_sets[-2.0]
    if any(ids != first for ids in segment_sets.values()):
        raise ValueError("C3 points do not retain the same local accelerator cohort")
    topology_stable = all(
        item["event_particle_ids"] == observations[0.0]["event_particle_ids"]
        for item in observations.values()
    )
    particle_ids = np.asarray(sorted(first), dtype=int)
    arrival = {
        scale: np.asarray([observations[scale]["local_accelerator_segment_times_ns"][particle_id] for particle_id in particle_ids])
        for scale in C3_SCALES
    }
    one_h = (arrival[1.0] - arrival[-1.0]) / 2.0
    two_h = (arrival[2.0] - arrival[-2.0]) / 4.0
    mean_one_h, mean_two_h = float(np.mean(one_h)), float(np.mean(two_h))
    platform_error = abs(mean_one_h - mean_two_h) / max(abs(mean_two_h), 1.0e-15)
    confidence_interval = _bootstrap_mean_difference(
        one_h, two_h, seed=bootstrap_seed, replicates=bootstrap_replicates,
    )
    reference_error: float | None = None
    if axis_reference_derivative_ns_per_h is not None:
        if not math.isfinite(axis_reference_derivative_ns_per_h) or axis_reference_derivative_ns_per_h == 0.0:
            raise ValueError("axis reference derivative must be finite and nonzero")
        reference_error = abs(mean_two_h - axis_reference_derivative_ns_per_h) / abs(axis_reference_derivative_ns_per_h)
    gates = {
        "same_effective_pulse": True,
        "same_local_accelerator_cohort": True,
        "event_topology_stable": topology_stable,
        "paired_step_platform_le_5_percent": platform_error <= 0.05,
        "independent_axis_reference_supplied": reference_error is not None,
        "three_dimensional_vs_axis_derivative_le_5_percent": reference_error is not None and reference_error <= 0.05,
    }
    conclusion = "PASS_CONTINUE" if all(gates.values()) else "INCONCLUSIVE_REVISE"
    failures = [name for name, passed in gates.items() if not passed]
    return {
        "schema_version":2, "role":"oa_tof_recorded_c3_derivative_comparison",
        "stage_id": "C3_J3",
        "conclusion": conclusion,
        "claim_limit": "Real-PA local derivative platform only; no peak-width, transmission, optimization, Candidate, Formal, or multi-mass claim.",
        "inputs": {
            "bootstrap_seed": bootstrap_seed,
            "bootstrap_replicates": bootstrap_replicates,
            "axis_reference_derivative_ns_per_h": axis_reference_derivative_ns_per_h,
        },
        "metrics": {
            "effective_pulse_time_us": next(iter(pulses)),
            "common_local_accelerator_particle_count": int(particle_ids.size),
            "event_census_by_scale": {_scale_key(scale): observations[scale]["census"] for scale in C3_SCALES},
            "event_topology_stable": topology_stable,
            "local_accelerator_segment_central_difference_ns_per_h": {
                "plus_minus_h_mean": mean_one_h,
                "plus_minus_2h_mean": mean_two_h,
                "plus_minus_h_sample_sigma": float(np.std(one_h, ddof=1)),
                "plus_minus_2h_sample_sigma": float(np.std(two_h, ddof=1)),
                "mean_difference_bootstrap_95pct_ns_per_h": list(confidence_interval),
                "step_platform_relative_error": platform_error,
                "axis_reference_relative_error": reference_error,
            },
            "gates": gates,
        },
        "claims_supported": [
            "The pre-registered real-PA C3 five-point family has a stable paired pre-pulse-to-local-exit derivative and unchanged observed event topology."
        ],
        "claims_prohibited": [
            "Peak-width, resolution, transmission, optimization, structure-superiority, Candidate, Formal, or multi-mass claims.",
            "Any C3 pass claim before an independent exported-axis-field derivative is supplied and compared."
        ],
        "failures": failures,
    }
