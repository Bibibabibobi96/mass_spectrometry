"""Repository-owned resource planning for independent SIMION work.

Particle count controls run time, not the assumed instantaneous footprint of a
SIMION process. Resource-safe concurrency therefore controls only the number
of *simultaneously active* processes. For one numerical identity, independent
particle work is divided evenly across those concurrent lanes; no arbitrary
per-process particle ceiling is imposed.  The same public mechanism also
schedules a fixed set of independent SIMION jobs (for example, PA basis
refinements) without inventing project-local CPU or memory controls. With no
exact resource profile, the first work item is retained observed work. After the
configured observation window (or an earlier natural completion), its measured
peak informs replanning. An active first item continues and counts toward the
concurrency limit while live resource admission controls sibling starts.
"""

from __future__ import annotations
from msplatform.execution.partitioning import _balanced_lane_loads, _batches_from_counts

import argparse
import json
import math
import os
from pathlib import Path
from msplatform.execution.resources import resource_path
from typing import Any

INITIAL_OBSERVATION_SECONDS = 45
INITIAL_CPU_LANES = 10
_HOST_RESOURCE_POLICY = json.loads(
    resource_path("host_resource_policy.json").read_text("utf-8")
)
CPU_ADMISSION_PERCENT = float(_HOST_RESOURCE_POLICY["cpu_admission_percent"])
# User-requested relative 5% margin on measured/floor CPU demand, applied once
# when compiling a plan. Raw observation/profile percentages stay uninflated.
CPU_DEMAND_SAFETY_FACTOR = 1.05
# SIMION memory is an observed concurrency constraint, not a single-worker veto.
MEMORY_ADMISSION_RESERVE_BYTES = 0
MEMORY_POLICY = "warn_single_worker"
MEMORY_CRITICAL_RESERVE_BYTES = int(_HOST_RESOURCE_POLICY["memory_critical_reserve_bytes"])
MEMORY_CRITICAL_SECONDS = int(_HOST_RESOURCE_POLICY["memory_critical_seconds"])
LAUNCH_STAGGER_SECONDS = 5
# Recovery after sustained host-memory danger requires a full stable
# window before restoring one lane.  This prevents a delayed SIMION working-set
# expansion from turning a brief initial underestimate into repeated churn.
MEMORY_RECOVERY_STABLE_SECONDS = 45
MAXIMUM_MEMORY_RECOVERY_ATTEMPTS = 2
# The executor responds gradually: remove the newest worker, observe
# again, and permit at most one further newest-worker removal.  If memory still
# remains critically low after those two measured attempts, the executor must
# fail closed rather than repeatedly churn workers until Windows becomes
# unresponsive.
MAXIMUM_MEMORY_DANGER_TERMINATION_ATTEMPTS = 2
KNOWN_MEMORY_SAFETY_FACTOR = 1.0
# Known and observed peaks carry no additional safety multiplier. Live peaks
# still guard sibling admission, including growth after initial observation.
OBSERVED_MEMORY_SAFETY_FACTOR = 1.0
RESOURCE_IDENTITY_KEYS = (
    "solver", "field_kind", "frontend_grid_profile_id",
    "oatof_numerical_profile_id", "trajectory_quality_profile_id",
    "time_integration_profile_id", "frontend_cell_mm_xyz",
    "accelerator_overlay_cell_mm_xyz", "reflectron_cell_mm",
    "trajectory_quality", "rf_steps_per_period", "accelerator_field_profile_id",
    "frontend_pa0_sha256", "accelerator_overlay_pa0_sha256",
    "reflectron_pa0_sha256", "case_input_sha256",
    # An identical numerical mesh can load radically different PA sets. Keep
    # observations scoped to the actual Workbench topology so a seven-instance
    # full-flight peak never limits a minimal pre-pulse IOB.
    "workload_topology_id",
    # The same PA files can keep different fast-adjust solutions resident.
    # Scope measured peaks to the consumer's declared loading/adjustment policy.
    "field_loading_policy_id",
)

RETIRED_PROJECT_RESOURCE_KEYS = frozenset({
    "maximum_parallel_batches", "unknown_per_batch_reservation_bytes",
    "reserve_available_memory_bytes", "cpu_cores_per_batch",
    "reserve_cpu_cores", "memory_safety_numerator", "memory_safety_denominator",
    "maximum_process_tree_working_set_bytes",
})


def physical_memory_bytes() -> tuple[int, int] | None:
    """Return ``(available, total)`` physical memory on Windows."""
    if os.name != "nt":
        return None
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
            ("total_physical", ctypes.c_ulonglong),
            ("available_physical", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("available_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("available_virtual", ctypes.c_ulonglong),
            ("available_extended_virtual", ctypes.c_ulonglong),
        ]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.available_physical), int(status.total_physical)




def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _nonnegative_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError(f"{name} must be a non-negative number")
    return float(value)


def _validate_request(request: dict[str, Any]) -> tuple[int, str, str]:
    retired = sorted(RETIRED_PROJECT_RESOURCE_KEYS.intersection(request))
    if retired:
        raise ValueError(
            "project request contains retired repository resource controls: "
            + ", ".join(retired)
        )
    has_particles = "particle_count" in request
    has_work_items = "work_item_count" in request
    if has_particles == has_work_items:
        raise ValueError(
            "scheduler request requires exactly one of particle_count or work_item_count"
        )
    unit = "particles" if has_particles else "independent_work_items"
    count_name = "particle_count" if has_particles else "work_item_count"
    count = _positive_int(request.get(count_name), count_name)
    if request.get("solver") != "SIMION":
        raise ValueError("scheduler accepts only SIMION requests")
    field_kind = request.get("field_kind")
    if field_kind not in {"rf", "electrostatic"}:
        raise ValueError("field_kind must be rf or electrostatic")
    rf_steps = request.get("rf_steps_per_period")
    if field_kind == "rf" and (
        isinstance(rf_steps, bool) or not isinstance(rf_steps, int) or rf_steps < 1
    ):
        raise ValueError("RF scheduling requires a positive rf_steps_per_period")
    if field_kind == "electrostatic" and rf_steps is not None:
        raise ValueError("electrostatic scheduling must not carry rf_steps_per_period")
    independence_key = (
        "independent_particles" if unit == "particles" else "independent_work_items"
    )
    if count > 1 and request.get(independence_key) is not True:
        raise ValueError(
            f"parallel-capable {unit} require {independence_key}=true"
        )
    return count, field_kind, unit


def select_memory_profile(
    resource_identity: dict[str, Any], profiles: list[dict[str, Any]], *,
    required_work_units_per_process: int = 1,
) -> dict[str, Any] | None:
    """Return the safest profile with the exact complete numerical identity."""
    required = _positive_int(
        required_work_units_per_process, "required_work_units_per_process"
    )
    expected = {key: resource_identity.get(key) for key in RESOURCE_IDENTITY_KEYS}
    matches = []
    for profile in profiles:
        identity = profile.get("resource_identity")
        peak = profile.get("per_batch_peak_working_set_bytes")
        observed_work_units = profile.get("observed_batch_work_units")
        if (not isinstance(identity, dict) or isinstance(peak, bool)
                or not isinstance(peak, int) or peak < 1
                or isinstance(observed_work_units, bool)
                or not isinstance(observed_work_units, int)
                or observed_work_units < required):
            continue
        actual = {key: identity.get(key) for key in RESOURCE_IDENTITY_KEYS}
        if actual == expected:
            matches.append(profile)
    if not matches:
        return None
    result = dict(max(matches, key=lambda item: item["per_batch_peak_working_set_bytes"]))
    result["match_kind"] = "exact_resource_profile"
    return result


def _memory_admission(
    available_memory_bytes: int | None, total_physical_memory_bytes: int | None,
    memory_budget: int,
) -> dict[str, Any]:
    """Report free-memory capacity; an idle executor may start one warned worker.

    Windows allocation/process failures remain failures. Estimates do not prove
    that a process cannot run with paging, even when its peak exceeds free RAM.
    """
    capacity = (0 if available_memory_bytes is None else
                max(0, (available_memory_bytes - MEMORY_ADMISSION_RESERVE_BYTES) // memory_budget))
    return {
        "status": "ready" if capacity else "memory_warning",
        "memory_policy": MEMORY_POLICY,
        "single_worker_start_allowed": True,
        "current_capacity": capacity,
        "capacity_scope": "additional_workers_by_current_free_memory",
        "required_available_memory_bytes": memory_budget + MEMORY_ADMISSION_RESERVE_BYTES,
        "requires_live_launch_check": True,
    }


def _capacity(
    *, particle_count: int, available_memory_bytes: int | None,
    total_physical_memory_bytes: int | None, per_process_memory_bytes: int,
    process_cpu_percent: float, background_cpu_percent: float,
    minimum_process_cpu_percent: float,
) -> tuple[int, int, int]:
    _memory_admission(available_memory_bytes, total_physical_memory_bytes, per_process_memory_bytes)
    cpu_cost = max(minimum_process_cpu_percent, process_cpu_percent) * CPU_DEMAND_SAFETY_FACTOR
    cpu_capacity = max(1, math.floor(
        max(0.0, CPU_ADMISSION_PERCENT - background_cpu_percent) / cpu_cost
    ))
    if available_memory_bytes is None or total_physical_memory_bytes is None:
        memory_capacity = 1
    else:
        memory_capacity = max(
            1,
            (available_memory_bytes - MEMORY_ADMISSION_RESERVE_BYTES)
            // per_process_memory_bytes,
        )
    return min(particle_count, cpu_capacity, memory_capacity), cpu_capacity, memory_capacity


def _public_limits(
    maximum_concurrency: int, cpu_capacity: int, memory_capacity: int,
    minimum_process_cpu_percent: float,
) -> dict[str, Any]:
    return {
        "maximum_concurrency": maximum_concurrency,
        "cpu_capacity": cpu_capacity,
        "memory_capacity": memory_capacity,
        "memory_policy": MEMORY_POLICY,
        "initial_observation_seconds": INITIAL_OBSERVATION_SECONDS,
        "minimum_process_cpu_percent": minimum_process_cpu_percent,
        "minimum_process_cpu_budget_percent": minimum_process_cpu_percent * CPU_DEMAND_SAFETY_FACTOR,
        "cpu_demand_safety_factor": CPU_DEMAND_SAFETY_FACTOR,
        "cpu_admission_percent": CPU_ADMISSION_PERCENT,
        "memory_admission_reserve_bytes": MEMORY_ADMISSION_RESERVE_BYTES,
        "memory_critical_reserve_bytes": MEMORY_CRITICAL_RESERVE_BYTES,
        "memory_critical_seconds": MEMORY_CRITICAL_SECONDS,
        "memory_recovery_stable_seconds": MEMORY_RECOVERY_STABLE_SECONDS,
        "maximum_memory_recovery_attempts": MAXIMUM_MEMORY_RECOVERY_ATTEMPTS,
        "maximum_memory_danger_termination_attempts": (
            MAXIMUM_MEMORY_DANGER_TERMINATION_ATTEMPTS
        ),
        "launch_stagger_seconds": LAUNCH_STAGGER_SECONDS,
    }


def _format_gib(byte_count: Any) -> str:
    """Format an optional byte count for a concise scheduler event."""
    if not isinstance(byte_count, int):
        return "UNKNOWN"
    return f"{byte_count / 1024**3:.2f}GiB"


def format_dispatch_decision_event(plan: dict[str, Any]) -> str:
    """Return one human-readable event describing a frozen dispatch decision.

    This reports planned capacity, never a live process count.  The executor
    owns live process lifecycle events because it is the only layer that can
    observe them truthfully.
    """
    estimation = plan.get("estimation", {})
    limits = plan.get("limits", {})
    host = plan.get("host", {})
    wave = plan.get("waves", [{}])[0]
    kind = str(estimation.get("kind", "unknown"))
    measurement = {
        "initial_observation": "INITIAL_OBSERVATION",
        "observed_batch": "OBSERVED_BATCH",
        "exact_resource_profile": "EXACT_HISTORICAL_PROFILE",
    }.get(kind, kind.upper())
    unit = plan.get("dispatch_unit", "particles")
    count_key = "particle_count" if unit == "particles" else "work_item_count"
    count_label = "PARTICLES" if unit == "particles" else "WORK_ITEMS"
    fields = [
        "SIMION_RESOURCE_EVENT=DISPATCH_DECISION",
        f"MEASUREMENT={measurement}",
        f"{count_label}={plan.get(count_key, 'UNKNOWN')}",
        f"BATCHES={wave.get('batch_count', 'UNKNOWN')}",
        f"MAX_CONCURRENCY={limits.get('maximum_concurrency', 'UNKNOWN')}",
        f"CPU_CAPACITY={limits.get('cpu_capacity', 'UNKNOWN')}",
        f"MEMORY_CAPACITY={limits.get('memory_capacity', 'UNKNOWN')}",
        f"AVAILABLE_MEMORY={_format_gib(host.get('available_memory_bytes'))}",
        f"MEMORY_RESERVE={_format_gib(limits.get('memory_admission_reserve_bytes'))}",
    ]
    if kind == "initial_observation":
        fields.append(f"OBSERVATION_SECONDS={estimation.get('observation_seconds', 'UNKNOWN')}")
    else:
        fields.extend((
            f"PEAK_MEMORY={_format_gib(estimation.get('observed_peak_bytes'))}",
            f"PROCESS_MEMORY_BUDGET={_format_gib(estimation.get('per_process_memory_budget_bytes'))}",
            f"PROCESS_CPU_PERCENT={estimation.get('per_process_cpu_percent', 'UNKNOWN')}",
        ))
    if "cpu_demand_safety_factor" in limits:
        fields.extend((
            f"CPU_BUDGET_PERCENT={estimation.get('per_process_cpu_budget_percent', limits.get('minimum_process_cpu_budget_percent'))}",
            f"CPU_DEMAND_FACTOR={limits['cpu_demand_safety_factor']}",
        ))
    return " ".join(fields)


def _initial_observation_batch(work_count: int, unit: str) -> dict[str, int]:
    # A particle observation is an even one-tenth prefix.  A fixed job cannot
    # be split without changing the job's numerical identity, so observe one.
    count = 1 if unit == "independent_work_items" else math.ceil(
        work_count / min(work_count, INITIAL_CPU_LANES)
    )
    range_prefix = "particle" if unit == "particles" else "work_item"
    return {
        "index": 1, "count": count, f"{range_prefix}_id_min": 1,
        f"{range_prefix}_id_max": count,
        **({"simion_particle_id_offset": 0} if unit == "particles" else {}),
    }






def _batches_after_initial_observation(
    work_count: int, first: dict[str, int], concurrency: int,
    first_completed: bool, unit: str = "particles"
) -> list[dict[str, int]]:
    """Balance lanes, with one later remainder for the retained first batch.

    The first observed batch may already have completed when this is called.  It
    is still a partial lane, rather than a reason to make every following
    lane smaller.  Give the already-started lane the floor load and distribute
    indivisible work to the earlier-started sibling lanes.  Emit the retained
    lane's remainder as one final batch.  This keeps logical lane loads within
    one item while crediting the observed lane for its observation head start.
    """
    first_count = first["count"]
    remaining = work_count - first_count
    if remaining <= 0:
        return [dict(first)]
    if concurrency == 1:
        tail_counts = [remaining]
    else:
        target_lane_load = max(first_count, work_count // concurrency)
        first_lane_remainder = target_lane_load - first_count
        other_lane_counts = _balanced_lane_loads(
            remaining - first_lane_remainder, concurrency - 1
        )
        # Start each previously idle lane first.  The retained observation
        # batch receives its one balancing remainder only after it finishes.
        tail_counts = other_lane_counts + ([first_lane_remainder] if first_lane_remainder else [])
    batches = [dict(first)]
    for batch in _batches_from_counts(tail_counts, first_count, unit):
        batch["index"] += 1
        batches.append(batch)
    return batches


def plan_simion_dispatch(
    request: dict[str, Any], profiles: list[dict[str, Any]], *,
    available_memory_bytes: int | None = None,
    total_physical_memory_bytes: int | None = None,
    logical_processors: int | None = None,
    background_cpu_percent: float = 0.0,
) -> dict[str, Any]:
    """Create an initial repository dispatch plan."""
    work_count, field_kind, unit = _validate_request(request)
    if available_memory_bytes is None or total_physical_memory_bytes is None:
        observed = physical_memory_bytes()
        if observed is not None:
            available_memory_bytes = observed[0] if available_memory_bytes is None else available_memory_bytes
            total_physical_memory_bytes = observed[1] if total_physical_memory_bytes is None else total_physical_memory_bytes
    identity = {key: request.get(key) for key in RESOURCE_IDENTITY_KEYS}
    required_work_units = _initial_observation_batch(work_count, unit)["count"]
    profile = select_memory_profile(
        identity, profiles,
        required_work_units_per_process=required_work_units,
    )
    host = {
        "available_memory_bytes": available_memory_bytes,
        "total_physical_memory_bytes": total_physical_memory_bytes,
        "logical_processors": _positive_int(
            (os.cpu_count() or 1) if logical_processors is None else logical_processors,
            "logical_processors",
        ),
    }
    minimum_process_cpu_percent = 100.0 / host["logical_processors"]
    if profile is None:
        first = _initial_observation_batch(work_count, unit)
        count_field = "particle_count" if unit == "particles" else "work_item_count"
        return {
            "schema_version": 3, "role": "simion_repository_dispatch_plan",
            "solver": "SIMION", "field_kind": field_kind,
            "dispatch_unit": unit, count_field: work_count,
            "resource_identity": identity,
            "estimation": {
                "kind": "initial_observation",
                "requires_observation_before_remaining_launches": work_count > first["count"],
                "observation_seconds": INITIAL_OBSERVATION_SECONDS,
                "first_batch_result_retained": True,
                "terminal_action": (
                    f"observe_initial_batch_for_{INITIAL_OBSERVATION_SECONDS}"
                    "_seconds_then_replan_remaining_particles"
                ),
            },
            "host": host, "limits": _public_limits(1, 1, 1, minimum_process_cpu_percent),
            "waves": [{
                "index": 1, "kind": "initial_observation", "batch_count": 1,
                count_field: work_count, "coverage": "initial_observation_only",
                "batches": [first],
            }],
        }
    while profile is not None:
        peak = _positive_int(profile["per_batch_peak_working_set_bytes"], "profile peak")
        memory_budget = math.ceil(peak * KNOWN_MEMORY_SAFETY_FACTOR)
        process_cpu = _nonnegative_number(profile.get("per_batch_cpu_percent", 0.0), "profile CPU")
        concurrency, cpu_capacity, memory_capacity = _capacity(
            particle_count=work_count, available_memory_bytes=available_memory_bytes,
            total_physical_memory_bytes=total_physical_memory_bytes,
            per_process_memory_bytes=memory_budget, process_cpu_percent=process_cpu,
            background_cpu_percent=0.0,
            minimum_process_cpu_percent=minimum_process_cpu_percent,
        )
        batches = _batches_from_counts(
            _balanced_lane_loads(work_count, concurrency), unit=unit
        )
        required_work_units = max(batch["count"] for batch in batches)
        if required_work_units <= profile["observed_batch_work_units"]:
            break
        profile = select_memory_profile(
            identity, profiles,
            required_work_units_per_process=required_work_units,
        )
    if profile is None:
        first = _initial_observation_batch(work_count, unit)
        count_field = "particle_count" if unit == "particles" else "work_item_count"
        return {
            "schema_version": 3, "role": "simion_repository_dispatch_plan",
            "solver": "SIMION", "field_kind": field_kind,
            "dispatch_unit": unit, count_field: work_count,
            "resource_identity": identity,
            "estimation": {
                "kind": "initial_observation",
                "requires_observation_before_remaining_launches": work_count > first["count"],
                "observation_seconds": INITIAL_OBSERVATION_SECONDS,
                "first_batch_result_retained": True,
                "terminal_action": (
                    f"observe_initial_batch_for_{INITIAL_OBSERVATION_SECONDS}"
                    "_seconds_then_replan_remaining_particles"
                ),
            },
            "host": host, "limits": _public_limits(1, 1, 1, minimum_process_cpu_percent),
            "waves": [{
                "index": 1, "kind": "initial_observation", "batch_count": 1,
                count_field: work_count, "coverage": "initial_observation_only",
                "batches": [first],
            }],
        }
    count_field = "particle_count" if unit == "particles" else "work_item_count"
    return {
        "schema_version": 3, "role": "simion_repository_dispatch_plan",
        "solver": "SIMION", "field_kind": field_kind, "dispatch_unit": unit,
        count_field: work_count,
        "resource_identity": identity,
        "estimation": {
            "kind": "exact_resource_profile", "observed_peak_bytes": peak,
            "per_process_memory_budget_bytes": memory_budget,
            "per_process_cpu_percent": max(minimum_process_cpu_percent, process_cpu),
            "observed_process_cpu_percent": process_cpu,
            "per_process_cpu_budget_percent": max(minimum_process_cpu_percent, process_cpu) * CPU_DEMAND_SAFETY_FACTOR,
            "cpu_demand_safety_factor": CPU_DEMAND_SAFETY_FACTOR,
            "observed_batch_work_units": profile["observed_batch_work_units"],
            "memory_safety_factor": KNOWN_MEMORY_SAFETY_FACTOR,
            "observation_wait_skipped": True,
        },
        "admission": _memory_admission(available_memory_bytes, total_physical_memory_bytes, memory_budget),
        "host": host, "limits": _public_limits(concurrency, cpu_capacity, memory_capacity, minimum_process_cpu_percent),
        "waves": [{
            "index": 1, "kind": "scheduled", "batch_count": len(batches),
            count_field: work_count, "coverage": "complete_population",
            "batches": batches,
        }],
    }


def read_historical_dispatch_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Translate a sealed schema-2 observation plan for continuation only."""
    if plan.get("schema_version") != 2 or plan.get("role") != "simion_repository_dispatch_plan":
        raise ValueError("historical dispatch reader requires schema 2")
    result = json.loads(json.dumps(plan))
    result["schema_version"] = 3
    limits = result.get("limits", {})
    if "formal_observation_seconds" in limits:
        if "initial_observation_seconds" in limits:
            raise ValueError("historical dispatch contains duplicate observation limits")
        limits["initial_observation_seconds"] = limits.pop("formal_observation_seconds")
    estimation = result.get("estimation", {})
    kind = estimation.get("kind")
    kinds = {
        "formal_first_batch_observation": "initial_observation",
        "observed_formal_batch": "observed_batch",
        "exact_resource_profile": "exact_resource_profile",
    }
    if kind not in kinds:
        raise ValueError("historical dispatch observation kind is unknown")
    estimation["kind"] = kinds[kind]
    action = estimation.get("terminal_action")
    if isinstance(action, str):
        estimation["terminal_action"] = action.replace(
            "observe_first_formal_batch_for_", "observe_initial_batch_for_"
        )
    for wave in result.get("waves", []):
        if wave.get("kind") == "formal_observation":
            wave["kind"] = "initial_observation"
        if wave.get("coverage") == "initial_formal_batch_only":
            wave["coverage"] = "initial_observation_only"
    return result


def plan_recovered_initial_observation(plan: dict[str, Any], completion: dict[str, Any]) -> dict[str, Any]:
    """Replan only after a retained first unit's measured, natural completion.

    The caller must first verify that the receipt and provisional plan are
    bound to the predecessor manifest.  This function never invents resource
    measurements or launches the first unit again.
    """
    if plan.get("schema_version") != 3:
        raise ValueError("recovered observation requires current dispatch schema 3")
    if completion.get("natural_exit") is not True or type(completion.get("exit_code")) is not int or completion["exit_code"] != 0:
        raise ValueError("recovered observed batch requires a successful natural exit")
    if plan.get('estimation',{}).get('kind') != 'initial_observation':
        raise ValueError('recovered provisional plan must require initial observation')
    batches = plan.get("waves", [{}])[0].get("batches", [])
    if len(batches) != 1:
        raise ValueError("recovered provisional plan must contain exactly one observed batch")
    first = batches[0]
    total=_positive_int(plan.get('particle_count'),'particle_count')
    first_count=_positive_int(first.get('count'),'observed batch count')
    if first.get('particle_id_min') != 1 or first.get('particle_id_max') != first_count or first_count>total:
        raise ValueError('recovered observed batch must be a valid source-row prefix')
    if (completion.get("source_row_range") != [first.get("particle_id_min"), first.get("particle_id_max")]
            or completion.get("count") != first.get("count")):
        raise ValueError("recovered observed batch differs from its original interval")
    observation = completion.get("resource_observation")
    if observation is None or (isinstance(observation, dict) and type(observation.get('peak_bytes')) is int
                               and observation['peak_bytes'] == 0):
        # Keep each missing worker no larger than the original observed worker.
        # Observe the first missing interval before dispatching its siblings.
        count=total
        result=json.loads(json.dumps(plan))
        remaining=count-first['count']
        tail=[]
        while remaining:
            size=min(first['count'],remaining);tail.append(size);remaining-=size
        later=_batches_from_counts(tail,first['count'],'particles')
        for batch in later:
            batch['index']+=1
        result['waves'][0]['batches']=[dict(first),*later]
        result['waves'][0]['batch_count']=len(result['waves'][0]['batches'])
        result['waves'][0]['coverage']='complete_population'
        result['estimation']['recovered_missing_observation']=True
        return result
    if not isinstance(observation, dict):
        raise ValueError("recovered observed batch resource observation is invalid")
    return plan_adaptive_followup(plan, observation.get("peak_bytes"),
        observed_cpu_percent=observation.get("process_cpu_percent"),
        background_cpu_percent=observation.get("background_cpu_percent"), first_batch_completed=True)


def prepare_fixed_partition_dispatch(plan: dict[str, Any], batch_plan: dict[str, Any],
                                     replay_indices: list[int], *,
                                     profiles: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Schedule original whole units under a covering profile or new observation."""
    if plan.get("schema_version") != 3:
        raise ValueError("fixed partition dispatch requires current schema 3")
    batches = batch_plan.get("batches")
    total = _positive_int(plan.get("particle_count"), "particle_count")
    if (batch_plan.get("role") != "simion_single_wave_particle_batch_plan"
            or batch_plan.get("coverage") not in {None, "complete_population"} or batch_plan.get("particle_count", total) != total
            or not isinstance(batches, list) or not batches):
        raise ValueError("fixed partition must cover the frozen population")
    first = 1
    for index, batch in enumerate(batches, 1):
        count = _positive_int(batch.get("count"), "batch count")
        if (batch.get("index") != index or batch.get("particle_id_min") != first
                or batch.get("particle_id_max") != first+count-1
                or batch.get("simion_particle_id_offset", first-1) != first-1):
            raise ValueError("fixed partition batch interval differs")
        first += count
    if first != total+1 or not replay_indices or len(set(replay_indices)) != len(replay_indices):
        raise ValueError("fixed partition replay selection differs")
    if any(type(index) is not int or not 1 <= index <= len(batches) for index in replay_indices):
        raise ValueError("fixed partition replay index differs")
    observed = max(replay_indices, key=lambda index: (batches[index-1]["count"], -index))
    kind = plan.get("estimation", {}).get("kind")
    if kind == "exact_resource_profile":
        covered = plan["estimation"].get("observed_batch_work_units")
    elif kind == "observed_batch":
        prior_batches = plan.get("waves", [{}])[0].get("batches", [])
        prior_index = plan["estimation"].get("observed_missing_batch_index", 1)
        if type(prior_index) is not int or not 1 <= prior_index <= len(prior_batches):
            raise ValueError("prior observed batch index differs")
        covered = prior_batches[prior_index-1].get("count")
    elif kind == "initial_observation":
        covered = None
    else:
        raise ValueError("fixed partition dispatch estimation differs")
    if covered is not None:
        if type(covered) is not int or covered <= 0:
            raise ValueError("resource observation work-unit count is invalid")
        if covered < batches[observed-1]["count"]:
            covered = None
    if covered is None and profiles is not None:
        # A normal plan may have rejected a profile because its newly proposed
        # batch is larger than every frozen missing unit. Match the actual
        # largest replay unit, then use the same planner and profile authority.
        largest = batches[observed-1]["count"]
        profile = select_memory_profile(plan["resource_identity"], profiles,
            required_work_units_per_process=largest)
        if profile is not None:
            host = plan["host"]
            request = _request_from_dispatch_plan(plan)
            request["particle_count"] = largest
            plan = plan_simion_dispatch(request, [profile],
                available_memory_bytes=host.get("available_memory_bytes"),
                total_physical_memory_bytes=host.get("total_physical_memory_bytes"),
                logical_processors=host["logical_processors"])
            plan["particle_count"] = total
            # Only the temporary workload bound changes; CPU/memory capacities
            # remain those calculated by the common planner, never extrapolated.
            plan["limits"]["maximum_concurrency"] = min(total,
                plan["limits"]["cpu_capacity"], plan["limits"]["memory_capacity"])
            covered = plan["estimation"]["observed_batch_work_units"]
    if covered is None and kind != "initial_observation":
        # An exact profile for a smaller worker cannot bound this whole unit.
        # Return to the existing observation path without changing the frozen
        # partition or extrapolating the smaller worker's memory footprint.
        host = plan["host"]
        plan = plan_simion_dispatch(_request_from_dispatch_plan(plan), [],
            available_memory_bytes=host.get("available_memory_bytes"),
            total_physical_memory_bytes=host.get("total_physical_memory_bytes"),
            logical_processors=host["logical_processors"])
    result = json.loads(json.dumps(plan))
    result["waves"][0].update(batches=json.loads(json.dumps(batches)), batch_count=len(batches),
        particle_count=total, coverage="complete_population")
    if covered is None:
        result["estimation"]["recovered_missing_observation"] = True
        result["estimation"]["observed_missing_batch_index"] = observed
        result["estimation"]["replay_batch_indices"] = list(replay_indices)
    if covered is None:
        # Before observing the largest missing unit only its single observed
        # worker is admitted. A covering profile retains normal host capacity.
        result["limits"]["maximum_concurrency"] = 1
    return result


def calibrate_recovered_missing_plan(plan: dict[str, Any], observed_peak_bytes: int, *,
                                     observed_cpu_percent: float, background_cpu_percent: float,
                                     available_memory_bytes: int, total_physical_memory_bytes: int,
                                     observed_completed: bool) -> dict[str, Any]:
    """Apply actual missing-worker observation while retaining frozen intervals."""
    if plan.get("schema_version") != 3:
        raise ValueError("recovered missing-worker calibration requires current schema 3")
    if plan.get('estimation',{}).get('recovered_missing_observation') is not True:
        raise ValueError('dispatch does not require recovered missing-worker observation')
    batches=plan['waves'][0]['batches']
    fixed_index = plan["estimation"].get("observed_missing_batch_index")
    if fixed_index is None:
        if len(batches)<2 or any(batch['count']>batches[0]['count'] for batch in batches[1:]):
            raise ValueError('recovered missing intervals exceed the original worker')
    else:
        replay = plan["estimation"].get("replay_batch_indices")
        if (type(fixed_index) is not int or not isinstance(replay, list) or fixed_index not in replay
                or any(type(index) is not int or not 1 <= index <= len(batches) for index in replay)
                or any(batches[index-1]["count"] > batches[fixed_index-1]["count"] for index in replay)):
            raise ValueError("observed missing batch cannot cover the fixed replay units")
    result=plan_adaptive_followup(plan,observed_peak_bytes,observed_cpu_percent=observed_cpu_percent,
        background_cpu_percent=background_cpu_percent,available_memory_bytes=available_memory_bytes,
        total_physical_memory_bytes=total_physical_memory_bytes,first_batch_completed=observed_completed)
    result['waves'][0]['batches']=json.loads(json.dumps(batches))
    result['waves'][0]['batch_count']=len(batches)
    result['estimation']['recovered_missing_observation_completed']=True
    if fixed_index is not None:
        result['estimation']['observed_missing_batch_index'] = fixed_index
        result['estimation']['replay_batch_indices'] = replay
    return result


def plan_adaptive_followup(
    plan: dict[str, Any], observed_peak_bytes: int, *,
    observed_cpu_percent: float = 0.0, background_cpu_percent: float = 0.0,
    available_memory_bytes: int | None = None,
    total_physical_memory_bytes: int | None = None,
    first_batch_completed: bool = False,
) -> dict[str, Any]:
    """Finalize batching while retaining the already-started observed batch."""
    if plan.get("schema_version") != 3:
        raise ValueError("adaptive followup requires current dispatch schema 3")
    if plan.get("estimation", {}).get("kind") != "initial_observation":
        raise ValueError("adaptive followup requires an initial-observation plan")
    peak = _positive_int(observed_peak_bytes, "observed_peak_bytes")
    cpu = _nonnegative_number(observed_cpu_percent, "observed_cpu_percent")
    background = _nonnegative_number(background_cpu_percent, "background_cpu_percent")
    available_memory_bytes = (
        plan.get("host", {}).get("available_memory_bytes")
        if available_memory_bytes is None else available_memory_bytes
    )
    total_physical_memory_bytes = (
        plan.get("host", {}).get("total_physical_memory_bytes")
        if total_physical_memory_bytes is None else total_physical_memory_bytes
    )
    # The frozen host normalizes CPU percentages to total machine capacity.
    minimum_process_cpu_percent = 100.0 / _positive_int(
        plan["host"]["logical_processors"], "logical_processors"
    )
    memory_budget = math.ceil(peak * OBSERVED_MEMORY_SAFETY_FACTOR)
    unit = plan.get("dispatch_unit", "particles")
    count_field = "particle_count" if unit == "particles" else "work_item_count"
    work_count = _positive_int(plan.get(count_field), count_field)
    concurrency, cpu_capacity, memory_capacity = _capacity(
        particle_count=work_count, available_memory_bytes=available_memory_bytes,
        total_physical_memory_bytes=total_physical_memory_bytes,
        per_process_memory_bytes=memory_budget, process_cpu_percent=cpu,
        # Background CPU is transient host state, not a durable per-run
        # capacity. The executor gates every staggered launch against the
        # live CPU value plus this observed per-process cost.
        background_cpu_percent=0.0,
        minimum_process_cpu_percent=minimum_process_cpu_percent,
    )
    if not first_batch_completed:
        # Available RAM is sampled while the retained observed batch is already
        # running.  It can therefore admit zero additional workers.  _capacity
        # deliberately floors every standalone plan at one lane; reusing that
        # floor as an *additional* lane would turn a one-process host into a
        # false two-lane plan and leave the executor waiting forever.  Count
        # the already-running observed lane once, then add only whole extra
        # process budgets that genuinely fit in current free memory.
        if available_memory_bytes is None:
            additional_memory_capacity = 0
        else:
            additional_memory_capacity = max(
                0,
                (available_memory_bytes - MEMORY_ADMISSION_RESERVE_BYTES)
                // memory_budget,
            )
        memory_capacity = 1 + additional_memory_capacity
        # CPU capacity already counts all workers against the whole host.
        # Unlike free RAM, its input has not deducted the live observed worker.
        concurrency = min(work_count, cpu_capacity, memory_capacity)
    first = dict(plan["waves"][0]["batches"][0])
    batches = _batches_after_initial_observation(
        work_count, first, concurrency, first_batch_completed, unit
    )
    result = json.loads(json.dumps(plan))
    result["estimation"] = {
        "kind": "observed_batch", "observed_peak_bytes": peak,
        "per_process_memory_budget_bytes": memory_budget,
        "per_process_cpu_percent": max(minimum_process_cpu_percent, cpu),
        "observed_process_cpu_percent": cpu,
        "per_process_cpu_budget_percent": max(minimum_process_cpu_percent, cpu) * CPU_DEMAND_SAFETY_FACTOR,
        "cpu_demand_safety_factor": CPU_DEMAND_SAFETY_FACTOR,
        "background_cpu_percent": background,
        "memory_safety_factor": OBSERVED_MEMORY_SAFETY_FACTOR,
        "first_batch_completed_during_observation": bool(first_batch_completed),
        "retained_first_batch_counts_toward_concurrency": not first_batch_completed,
        "first_batch_result_retained": True,
    }
    result["host"]["available_memory_bytes"] = available_memory_bytes
    result["host"]["total_physical_memory_bytes"] = total_physical_memory_bytes
    result["admission"] = _memory_admission(available_memory_bytes, total_physical_memory_bytes, memory_budget)
    result["limits"] = _public_limits(concurrency, cpu_capacity, memory_capacity, minimum_process_cpu_percent)
    result["waves"] = [{
        "index": 1, "kind": "scheduled", "batch_count": len(batches),
        count_field: work_count, "coverage": "complete_population",
        "batches": batches,
    }]
    return result


def _request_from_dispatch_plan(plan: dict[str, Any]) -> dict[str, Any]:
    if plan.get("role") != "simion_repository_dispatch_plan":
        raise ValueError("prepared dispatch plan has an unsupported role")
    unit = plan.get("dispatch_unit", "particles")
    if unit == "particles":
        count = {"particle_count": plan.get("particle_count"), "independent_particles": True}
    elif unit == "independent_work_items":
        count = {
            "work_item_count": plan.get("work_item_count"),
            "independent_work_items": True,
        }
    else:
        raise ValueError("prepared dispatch plan has an unsupported dispatch_unit")
    return {
        "solver": "SIMION", "field_kind": plan.get("field_kind"),
        **count, **dict(plan.get("resource_identity", {})),
    }


def plan_runtime_dispatch(
    prepared_plan: dict[str, Any], *, available_memory_bytes: int | None = None,
    total_physical_memory_bytes: int | None = None,
    logical_processors: int | None = None,
) -> dict[str, Any]:
    if prepared_plan.get("schema_version") != 3:
        raise ValueError("runtime dispatch requires current prepared schema 3")
    estimation = prepared_plan.get("estimation", {})
    profiles: list[dict[str, Any]] = []
    if estimation.get("kind") == "exact_resource_profile":
        profiles.append({
            "resource_identity": prepared_plan["resource_identity"],
            "per_batch_peak_working_set_bytes": estimation["observed_peak_bytes"],
            "per_batch_cpu_percent": estimation.get("observed_process_cpu_percent", estimation.get("per_process_cpu_percent", 0.0)),
            "observed_batch_work_units": estimation.get("observed_batch_work_units"),
        })
    return plan_simion_dispatch(
        _request_from_dispatch_plan(prepared_plan), profiles,
        available_memory_bytes=available_memory_bytes,
        total_physical_memory_bytes=total_physical_memory_bytes,
        logical_processors=logical_processors,
    )


def plan_simion_case_dispatch(
    cases: list[dict[str, Any]], request: dict[str, Any], profiles: list[dict[str, Any]],
    *, available_memory_bytes: int | None = None,
    total_physical_memory_bytes: int | None = None,
    logical_processors: int | None = None,
) -> dict[str, Any]:
    """Conservatively schedule complete cases; particle batching is preferred."""
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be a non-empty array")
    seen: set[str] = set()
    plans: list[tuple[str, dict[str, Any]]] = []
    for case in cases:
        case_id, identity = case.get("case_id"), case.get("resource_identity")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            raise ValueError("case IDs must be non-empty and unique")
        if not isinstance(identity, dict):
            raise ValueError("each case requires a resource_identity object")
        seen.add(case_id)
        plans.append((case_id, plan_simion_dispatch(
            {**request, **identity, "particle_count": 1, "independent_particles": True},
            profiles, available_memory_bytes=available_memory_bytes,
            total_physical_memory_bytes=total_physical_memory_bytes,
            logical_processors=logical_processors,
        )))
    unknown = [
        (case_id, plan) for case_id, plan in plans
        if plan["estimation"]["kind"] == "initial_observation"
    ]
    if unknown:
        selected = [{"case_id": unknown[0][0]}]
        limits = plans[0][1]["limits"]
        estimation = "initial_case_observation"
        kind = "initial_observation"
    else:
        host = plans[0][1]["host"]
        available = host["available_memory_bytes"]
        memory_left = None if available is None else (
            available - MEMORY_ADMISSION_RESERVE_BYTES
        )
        cpu_left = CPU_ADMISSION_PERCENT
        selected = []
        for case_id, plan in plans:
            memory = int(plan["estimation"]["per_process_memory_budget_bytes"])
            cpu = float(plan["estimation"]["per_process_cpu_budget_percent"])
            if memory_left is not None and memory > memory_left:
                continue
            if cpu > cpu_left:
                continue
            selected.append({
                "case_id": case_id,
                "per_process_memory_budget_bytes": memory,
                "per_process_cpu_percent": plan["estimation"]["per_process_cpu_percent"],
                "observed_process_cpu_percent": plan["estimation"]["observed_process_cpu_percent"],
                "per_process_cpu_budget_percent": cpu,
                "cpu_demand_safety_factor": CPU_DEMAND_SAFETY_FACTOR,
            })
            if memory_left is not None:
                memory_left -= memory
            cpu_left -= cpu
        if not selected:
            selected = [{
                "case_id": plans[0][0],
                "per_process_memory_budget_bytes": plans[0][1]["estimation"][
                    "per_process_memory_budget_bytes"
                ],
                "per_process_cpu_percent": plans[0][1]["estimation"][
                    "per_process_cpu_percent"
                ],
                "observed_process_cpu_percent": plans[0][1]["estimation"]["observed_process_cpu_percent"],
                "per_process_cpu_budget_percent": plans[0][1]["estimation"]["per_process_cpu_budget_percent"],
                "cpu_demand_safety_factor": CPU_DEMAND_SAFETY_FACTOR,
            }]
        limits = _public_limits(
            len(selected), len(selected), len(selected),
            plans[0][1]["limits"]["minimum_process_cpu_percent"],
        )
        estimation = "exact_resource_profiles"
        kind = "scheduled"
    admission = {} if unknown else {"admission": _memory_admission(
        plans[0][1]["host"]["available_memory_bytes"],
        plans[0][1]["host"]["total_physical_memory_bytes"],
        selected[0]["per_process_memory_budget_bytes"],
    )}
    return {
        **admission,
        "schema_version": 3, "role": "simion_repository_case_dispatch_plan",
        "solver": "SIMION", "field_kind": request.get("field_kind"),
        "case_count": len(cases),
        "estimation": {"kind": estimation},
        "host": plans[0][1]["host"], "limits": limits,
        "waves": [{
            "index": 1, "kind": kind,
            "case_count": len(selected), "cases": selected,
        }],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--request", type=Path)
    source.add_argument("--prepared-plan", type=Path)
    source.add_argument("--recovered-missing-plan", type=Path)
    source.add_argument("--prepare-fixed-recovery-plan", type=Path)
    parser.add_argument("--fixed-batch-plan", type=Path)
    parser.add_argument("--replay-batch-index", type=int, action="append", default=[])
    parser.add_argument("--profiles", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--available-memory-bytes", type=int)
    parser.add_argument("--total-physical-memory-bytes", type=int)
    parser.add_argument("--logical-processors", type=int)
    parser.add_argument("--observed-initial-peak-bytes", type=int)
    parser.add_argument("--observed-initial-cpu-percent", type=float, default=0.0)
    parser.add_argument("--observed-background-cpu-percent", type=float, default=0.0)
    parser.add_argument("--first-batch-completed", action="store_true")
    args = parser.parse_args()
    if args.prepare_fixed_recovery_plan:
        if args.fixed_batch_plan is None or not args.replay_batch_index:
            parser.error("fixed recovery preparation requires the batch plan and replay indices")
        plan = prepare_fixed_partition_dispatch(
            json.loads(args.prepare_fixed_recovery_plan.read_text(encoding="utf-8-sig")),
            json.loads(args.fixed_batch_plan.read_text(encoding="utf-8-sig")), args.replay_batch_index,
            profiles=(json.loads(args.profiles.read_text(encoding="utf-8-sig")) if args.profiles else None))
    elif args.recovered_missing_plan:
        if (args.observed_initial_peak_bytes is None or args.available_memory_bytes is None
                or args.total_physical_memory_bytes is None):
            parser.error('recovered missing calibration requires actual peak and host memory observations')
        plan = calibrate_recovered_missing_plan(
            json.loads(args.recovered_missing_plan.read_text(encoding='utf-8-sig')),
            args.observed_initial_peak_bytes, observed_cpu_percent=args.observed_initial_cpu_percent,
            background_cpu_percent=args.observed_background_cpu_percent,
            available_memory_bytes=args.available_memory_bytes, total_physical_memory_bytes=args.total_physical_memory_bytes,
            observed_completed=args.first_batch_completed)
    elif args.prepared_plan:
        prepared = json.loads(args.prepared_plan.read_text(encoding="utf-8-sig"))
        plan = plan_runtime_dispatch(
            prepared, available_memory_bytes=args.available_memory_bytes,
            total_physical_memory_bytes=args.total_physical_memory_bytes,
            logical_processors=args.logical_processors,
        )
    else:
        request = json.loads(args.request.read_text(encoding="utf-8-sig"))
        profiles = [] if args.profiles is None else json.loads(args.profiles.read_text(encoding="utf-8-sig"))
        plan = plan_simion_dispatch(
            request, profiles, available_memory_bytes=args.available_memory_bytes,
            total_physical_memory_bytes=args.total_physical_memory_bytes,
            logical_processors=args.logical_processors,
        )
    if args.observed_initial_peak_bytes is not None and not args.recovered_missing_plan and not args.prepare_fixed_recovery_plan:
        plan = plan_adaptive_followup(
            plan, args.observed_initial_peak_bytes,
            observed_cpu_percent=args.observed_initial_cpu_percent,
            background_cpu_percent=args.observed_background_cpu_percent,
            available_memory_bytes=args.available_memory_bytes,
            total_physical_memory_bytes=args.total_physical_memory_bytes,
            first_batch_completed=args.first_batch_completed,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.recovered_missing_plan or args.prepare_fixed_recovery_plan:
        from msplatform.execution.recorded_file_removal import write_json_atomic
        write_json_atomic(args.output,plan)
    else:
        args.output.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(format_dispatch_decision_event(plan))
    print(f"SIMION_REPOSITORY_DISPATCH_PLAN=PASS FIELD_KIND={plan['field_kind']} WAVES={len(plan['waves'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
