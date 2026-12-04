"""Execute explicit MR mirror searches and ordered L0/L1 scientific jobs.

Search controls and physical bounds are supplied by the caller. L0 family
selection does not qualify transverse L1 stability or native three-dimensional
fields. Execution and result ownership remain with the existing caller.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import math
import os
import random
from typing import Iterable

from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.components.multi_reflection_tof.mirror_l0 import global_l0_family_search


def _global_l0_restart(arguments: tuple[object, ...]) -> dict[str, object]:
    """Process-safe entry point for one independent global-to-local restart."""
    return global_l0_family_search(*arguments)  # type: ignore[arg-type]


def _ordered_process_map(worker, jobs, *, worker_count):
    """Use one ordered process-map mechanism for the mirror search jobs."""
    with ProcessPoolExecutor(max_workers=worker_count) as executor:
        return list(executor.map(worker, jobs))


def map_l1_family_jobs(worker, jobs, maximum_workers):
    """Resolve the existing L1 process count and retain input job order."""
    worker_count = min(len(jobs), int(maximum_workers), os.cpu_count() or 1)
    if worker_count <= 0:
        raise CandidateContractError("L1 family screen requires a positive worker count")
    return _ordered_process_map(worker, jobs, worker_count=worker_count), worker_count


def parallel_global_l0_family_search(
    transverse_half_gap_mm: float,
    transition_z_mm: Iterable[float],
    voltage_lower_bounds_v: Iterable[float],
    voltage_upper_bounds_v: Iterable[float],
    period_slope_derivative_step_v: float,
    maximum_abs_normalized_period_slope_per_v: float,
    energies_v: Iterable[float],
    base_random_seed: int,
    restart_count: int,
    maximum_workers: int,
    population_size: int,
    maximum_iterations: int,
    relative_convergence_tolerance: float,
    terminal_electrode_plane_z_mm: float | None,
    maximum_local_function_evaluations: int,
) -> dict[str, object]:
    """Search independent full-envelope L0 starts concurrently and retain all receipts.

    Every restart spans the same physical B--E envelope; ``random_seed`` only
    controls stochastic sampling and never narrows a restart around a seed.
    A best L0 member is selected solely by the declared three-slope gate.
    L1 selection deliberately remains a separate stage.
    """
    if not isinstance(base_random_seed, int) or restart_count <= 0 or maximum_workers <= 0:
        raise CandidateContractError("parallel L0 search needs an integer base seed and positive restart/worker counts")
    worker_count = min(restart_count, maximum_workers)
    if maximum_local_function_evaluations <= 0:
        raise CandidateContractError("parallel L0 search needs positive local function-evaluation budget")
    generator = random.Random(base_random_seed)
    restart_seeds = [generator.randrange(2**32) for _ in range(restart_count)]
    common = (
        transverse_half_gap_mm,
        tuple(transition_z_mm),
        tuple(voltage_lower_bounds_v),
        tuple(voltage_upper_bounds_v),
        period_slope_derivative_step_v,
        maximum_abs_normalized_period_slope_per_v,
        tuple(energies_v),
    )
    jobs = [
        (*common, seed, population_size, maximum_iterations, relative_convergence_tolerance,
         terminal_electrode_plane_z_mm, maximum_local_function_evaluations)
        for seed in restart_seeds
    ]
    thread_limits = {}
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        if variable not in os.environ:
            os.environ[variable] = "1"
        thread_limits[variable] = os.environ[variable]
    # Differential evolution is scalar here.  Independent restarts are the
    # parallel unit, which keeps each stochastic trajectory reproducible.
    results = _ordered_process_map(_global_l0_restart, jobs, worker_count=worker_count)

    def ranking(item: tuple[int, dict[str, object]]) -> tuple[float, float, int]:
        index, result = item
        raw_slopes = result.get("normalized_period_slopes_per_v", [])
        slopes = [abs(float(value)) for value in raw_slopes if value is not None]
        is_l0_member = result["status"] == "l0_voltage_family_member_not_l1_validated"
        return (0.0 if is_l0_member else 1.0, max(slopes) if slopes else math.inf, index)

    selected_index, selected_result = min(enumerate(results), key=ranking)
    # The selected restart is also an element of ``results``.  Copy its
    # top-level mapping before attaching the complete receipt list, otherwise
    # the output graph contains itself and cannot be serialized as JSON.
    selected = dict(selected_result)
    accepted_indices = [
        index for index, result in enumerate(results)
        if result["status"] == "l0_voltage_family_member_not_l1_validated"
    ]
    selected["parallel_restart_search"] = {
        "base_random_seed": base_random_seed,
        "restart_count": restart_count,
        "maximum_workers": maximum_workers,
        "actual_workers": worker_count,
        "restart_seeds": restart_seeds,
        "accepted_l0_restart_indices": accepted_indices,
        "selected_restart_index": selected_index,
        "selection_semantics": "L0 only: accepted three-slope gate first, then smallest maximum absolute slope; L1 has not selected a voltage-family member.",
        "per_worker_numeric_thread_limits": thread_limits,
    }
    selected["restart_receipts"] = results
    return selected
