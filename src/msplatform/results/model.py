"""Solver-neutral in-memory SI tracing result shared by numerical adapters."""
from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class TraceResult:
    """Separate original cohort, measured terminal/events and sampled SI states."""
    initial_states: list[dict[str, Any]]
    terminal_states: list[dict[str, Any]]
    events: list[dict[str, Any]]
    trajectories: dict[str, np.ndarray]
    execution_status: str
    data_integrity: dict[str, Any]


def merge_trace_batches(results: list[dict[str, Any]]) -> TraceResult:
    status = "succeeded"
    if any(row["execution_status"] == "failed" for row in results):
        status = "failed"
    elif any(row["execution_status"] == "cancelled" for row in results):
        status = "cancelled"
    from msplatform.results.detector_observation import merge_detector_observations
    coverage = merge_detector_observations([(row["initial_states"], row["data_integrity"]) for row in results])
    return TraceResult(
        initial_states=[p for r in results for p in r["initial_states"]],
        terminal_states=[p for r in results for p in r["terminal_states"]],
        events=[p for r in results for p in r["events"]],
        trajectories={name: np.concatenate([r["trajectories"][name] for r in results], axis=0)
                      for name in ("particle_id", "time_s", "position_m", "velocity_m_s")},
        execution_status=status,
        data_integrity={"status": "complete" if all(r["data_integrity"].get("status") == "complete" for r in results)
                        else "incomplete", "batch_integrity": [r["data_integrity"] for r in results],
                        "detector_observation": coverage},
    )


def merge_complete_trace_batches(results: Sequence[TraceResult]) -> TraceResult:
    """Combine complete independent batches while preserving every original ID."""
    from msplatform.results.particle_data import _validate_records
    if not isinstance(results, Sequence) or not results:
        raise ValueError('mass scan requires nonempty batch results')
    initial, terminal, events, arrays, seen, lineages = [], [], [], [], set(), set()
    for result in results:
        if not isinstance(result, TraceResult) or result.execution_status != 'succeeded' or result.data_integrity.get('status') != 'complete':
            raise ValueError('mass scan cannot merge failed or incomplete batches')
        ids = [r['particle_id'] for r in result.initial_states]
        terminal_ids = [r['particle_id'] for r in result.terminal_states]
        if (not ids or any(type(pid) is not int or pid <= 0 for pid in ids) or len(ids) != len(set(ids))
                or seen.intersection(ids) or len(terminal_ids) != len(set(terminal_ids)) or set(terminal_ids) != set(ids)):
            raise ValueError('batch mother and terminal IDs must close uniquely')
        if any(row['stop_reason'] in {'cancelled', 'numerical_failure'} or not row['started']
               or row['time_s'] is None for row in result.terminal_states):
            raise ValueError('batch contains an unsuccessful or missing terminal record')
        identity = {row['particle_id']: row['species_id'] for row in result.initial_states}
        if any(row['particle_id'] not in identity or row['species_id'] != identity[row['particle_id']]
               for row in [*result.terminal_states, *result.events]):
            raise ValueError('batch event or terminal species identity disagrees with its mother')
        trajectory = result.trajectories
        if set(trajectory) != {'particle_id', 'time_s', 'position_m', 'velocity_m_s'}:
            raise ValueError('invalid trajectory columns')
        n = len(trajectory['particle_id'])
        if any(np.asarray(trajectory[k]).shape != ((n, 3) if k in {'position_m','velocity_m_s'} else (n,)) for k in trajectory):
            raise ValueError('invalid trajectory shapes')
        if any(np.asarray(trajectory[k]).dtype != np.dtype('int64' if k == 'particle_id' else 'float64')
               or not np.all(np.isfinite(trajectory[k])) for k in trajectory):
            raise ValueError('invalid trajectory types or values')
        if not set(map(int, trajectory['particle_id'])) <= set(ids):
            raise ValueError('trajectory contains foreign particle IDs')
        lineage = {row.get('lineage_status') for row in result.initial_states}
        if lineage not in ({'primary_birth'}, {'unavailable_initial_snapshot'}):
            raise ValueError('batch initial lineage is unsupported or mixed')
        lineages.update(lineage)
        if len(lineages) != 1:
            raise ValueError('batch initial lineage contracts disagree')
        _validate_records(dict(schema_version=2 if lineage == {'primary_birth'} else 1,
            execution_status=result.execution_status, initial_states=result.initial_states,
            terminal_states=result.terminal_states, events=result.events, trajectories=trajectory))
        seen.update(ids)
        initial.extend(copy.deepcopy(result.initial_states))
        terminal.extend(copy.deepcopy(result.terminal_states))
        events.extend(copy.deepcopy(result.events))
        arrays.append(trajectory)
    merged = {key: np.concatenate([np.asarray(a[key]) for a in arrays], axis=0) for key in arrays[0]}
    from msplatform.results.detector_observation import merge_detector_observations
    batch_integrity = [result.data_integrity for result in results]
    coverage = merge_detector_observations([(result.initial_states, result.data_integrity) for result in results])
    return TraceResult(initial, terminal, events, merged, 'succeeded',
                       dict(status='complete', mother_count=len(initial), terminal_record_count=len(terminal),
                            missing_terminal_particle_ids=[], batch_integrity=batch_integrity,
                            detector_observation=coverage))
