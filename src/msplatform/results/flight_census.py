"""Canonical flight census, pulse clocks and decoded state consistency."""
from __future__ import annotations
from collections.abc import Sequence
from pathlib import Path
import math
import numpy as np
from msplatform.contracts.particle_state import binary64_serialization_close as _close


POST_FOCUS_EVENTS = (
    "accelerator_focus_forward",
    "reflectron_entrance_forward",
    "reflectron_midgrid_forward",
    "reflectron_turning_point",
    "reflectron_exit_return",
    "detector_crossing",
)
REFLECTRON_EVENTS = POST_FOCUS_EVENTS[1:5]
REFLECTRON_PATH_EVENTS = POST_FOCUS_EVENTS[:-1]
_X_EVENTS = {'multipole_handoff', 'accelerator_sidewall_inner_forward', 'accelerator_axis_forward'}
_BRACKET = ('step_start_instrument_time_us', 'step_end_instrument_time_us', 'step_start_x_mm', 'step_end_x_mm')


def _validate_reflectron_event_order(rows: list[dict[str, object]]) -> None:
    """Reject non-prefix or non-monotonic reflectron checkpoint sequences."""
    by_particle: dict[int, dict[str, float]] = {}
    for row in rows:
        event = str(row["event"])
        if event in REFLECTRON_EVENTS:
            by_particle.setdefault(int(row["particle_id"]), {})[event] = float(
                row["instrument_time_us"]
            )
    for particle_id, observed in by_particle.items():
        observed_indices = [
            index for index, event in enumerate(REFLECTRON_EVENTS) if event in observed
        ]
        if observed_indices != list(range(len(observed_indices))):
            raise ValueError(
                f"reflectron checkpoint sequence is not a prefix: particle={particle_id}"
            )
        times = [observed[event] for event in REFLECTRON_EVENTS[: len(observed_indices)]]
        if any(right <= left for left, right in zip(times, times[1:])):
            raise ValueError(
                f"reflectron checkpoint times are not strictly ordered: particle={particle_id}"
            )


def _resolve_pulse_time_us(
    configured_time_us: float | None, observed_times_us: list[float]
) -> float | None:
    """Resolve one effective pulse time and reject inconsistent log/config clocks."""
    if configured_time_us is not None and not np.isfinite(configured_time_us):
        raise ValueError("pulse effective time must be finite")
    if observed_times_us:
        reference = observed_times_us[0]
        if any(abs(value - reference) > 1e-9 for value in observed_times_us[1:]):
            raise ValueError("SIMION batches report inconsistent pulse effective times")
        if configured_time_us is not None and abs(configured_time_us - reference) > 1e-9:
            raise ValueError("configured and logged pulse effective times differ")
        return reference
    return configured_time_us


def _terminal_taxonomy(
    expected_particle_ids: set[int],
    terminal_outcomes: dict[int, dict[str, object]],
) -> dict[str, object]:
    """Return one exhaustive terminal category for every frozen mother ID."""

    missing = sorted(expected_particle_ids - set(terminal_outcomes))
    if missing:
        raise ValueError("full-flight terminal taxonomy lacks terminal outcome")
    extra = set(terminal_outcomes) - expected_particle_ids
    if extra:
        raise ValueError("full-flight terminal taxonomy has unknown particle ID")
    records = [terminal_outcomes[particle_id] for particle_id in sorted(expected_particle_ids)]
    category_counts: dict[str, int] = {}
    for record in records:
        category = str(record["category"])
        category_counts[category] = category_counts.get(category, 0) + 1
    return {
        "role": "rf_oatof_full_flight_terminal_taxonomy",
        "classification_is_mutually_exclusive_and_exhaustive": True,
        "mother_cohort_count": len(expected_particle_ids),
        "terminal_outcome_count": len(records),
        "category_counts": category_counts,
        "particle_outcomes": records,
    }


def canonical_census(
    evidence: dict, ordered_particle_ids: Sequence[int], *,
    pulse_time_us: float | None = None, require_terminal_taxonomy: bool = True,
) -> dict:
    """Canonicalize rows in place and return event counts and terminal census.

    Statistical callers may reconstruct their separately validated restart
    births before this boundary; complete-mother collection never does so.
    """
    rows = evidence['rows']
    terminal_outcomes = evidence['terminal_outcomes']
    pulse_times = evidence['pulse_times']
    launched = len(ordered_particle_ids)
    expected_particle_ids = set(ordered_particle_ids)
    clock_basis = 'canonical_instrument_time_us'
    rows.sort(key=lambda row: (int(row["particle_id"]), str(row["event"])))
    _validate_reflectron_event_order(rows)
    counts = {event: sum(row["event"] == event for row in rows) for event in (
        "source_release", "multipole_handoff", "accelerator_sidewall_inner_forward", "accelerator_axis_forward", "pre_pulse_state",
        "accelerator_grid1_forward", "accelerator_intermediate2_forward",
        "local_accelerator_exit", "accelerator_focus_forward",
        "reflectron_entrance_forward", "reflectron_midgrid_forward",
        "reflectron_turning_point", "reflectron_exit_return", "detector_crossing",
    )}
    if launched < 1 or any(int(row["particle_id"]) not in expected_particle_ids for row in rows):
        raise ValueError("logged particle identity is outside the launched mother sample")
    effective_pulse_time_us = _resolve_pulse_time_us(pulse_time_us, pulse_times)
    detector_rows = [row for row in rows if row["event"] == "detector_crossing"]
    birth_times = {
        int(row["particle_id"]): float(row["instrument_time_us"])
        for row in rows if row["event"] == "source_release"
    }
    for row in detector_rows:
        particle_id = int(row["particle_id"])
        if particle_id not in birth_times:
            raise ValueError("detector canonical clock lacks source birth authority")
        row["instrument_time_us"] = (
            birth_times[particle_id] + float(row.pop("solver_local_elapsed_us"))
        )
        terminal_outcomes[particle_id]["terminal_instrument_time_us"] = row["instrument_time_us"]
    # Detector logs carry solver-local elapsed time; splat logs already carry
    # canonical instrument time. Reuse the canonical detector conversion above
    # and never add the source epoch to an already canonical splat timestamp.
    for terminal in terminal_outcomes.values():
        terminal["terminal_pulse_effective_elapsed_us"] = (
            float(terminal["terminal_instrument_time_us"]) - effective_pulse_time_us
            if effective_pulse_time_us is not None else None
        )
    terminal_taxonomy = (
        _terminal_taxonomy(expected_particle_ids, terminal_outcomes)
        if require_terminal_taxonomy
        else {
            "role": "rf_oatof_full_flight_terminal_taxonomy",
            "classification_is_mutually_exclusive_and_exhaustive": False,
            "status": "not_applicable_detector_blind_pre_pulse_or_unqualified_analysis",
        }
    )
    for row in rows:
        if effective_pulse_time_us is not None:
            computed = float(row["instrument_time_us"]) - effective_pulse_time_us
            reported = row["pulse_effective_elapsed_us"]
            if reported != "" and abs(float(reported) - computed) > 1e-8:
                raise ValueError("logged pulse-effective checkpoint time is inconsistent")
            row["pulse_effective_elapsed_us"] = computed
    return {
        "schema_version": 1, "role": "single_flight_canonical_census",
        "census": {"launched": launched, **counts}, "terminal_taxonomy": terminal_taxonomy,
        "clock_basis": clock_basis, "pulse_effective_time_us": effective_pulse_time_us,
        "analysis_scope": "complete_mother_canonical_events_and_terminal_census",
        "pulse_eligibility_validation_applied": False,
        "peak_or_bootstrap_computed": False,
    }


def _matches_verified_cut_observation(row, window):
    """Only the exact original plane estimate can outlive a V2 raw START.

    The caller supplies windows only after dual-endpoint and physical-terminal
    exclusion validation. This is observation validity, not a native lifetime
    extension or a replacement terminal state.
    """
    if window is None or row['event'] not in _X_EVENTS:
        return False
    fields = ('instrument_time_us', 'x_mm', 'y_mm', 'z_mm',
              'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us', *_BRACKET)
    return all(key in row and row[key] == window[key] for key in fields)


def _validate_states(rows: list[dict], source: dict, terminals: dict, locations: dict, log: Path,
                     *, cut_observation_windows=None) -> None:
    for row in rows:
        pid, event = row['particle_id'], row['event']
        where = f"{log}:{row.get('raw_line_number', locations.get((pid, event), '?'))}: particle {pid} {event}"
        if any(not math.isfinite(value) for value in row.values() if isinstance(value, (int, float))):
            raise ValueError(f'{where}: nonfinite canonical state')
        birth = float(source[pid]['instrument_time_us'])
        end = terminals[pid]['instrument_time_us']
        if end < birth and not _close(end, birth):
            raise ValueError(f'{where}: native terminal precedes birth')
        # Detector crossing is the provider's projected disk intercept, not a
        # second native endpoint; its time may differ from the actual stop.
        if event != 'detector_crossing':
            t = row['instrument_time_us']
            before_birth = t < birth and not _close(t, birth)
            after_terminal = t > end and not _close(t, end)
            window = (cut_observation_windows or {}).get(pid)
            if before_birth or (after_terminal and not _matches_verified_cut_observation(row, window)):
                raise ValueError(f'{where}: state time {t:.17g} outside native lifetime [{birth:.17g},{end:.17g}]')
        if event == 'source_release':
            expected = dict(instrument_time_us=birth)
            expected.update({f'{a}_mm': float(source[pid][f'position_{a}_mm']) for a in 'xyz'})
            expected.update({f'v{a}_mm_per_us': float(source[pid][f'velocity_{a}_m_s']) / 1000 for a in 'xyz'})
            if any(not _close(row[key], value) for key, value in expected.items()):
                raise ValueError(f'{where}: actual birth differs from frozen source/clock')
        if event in _X_EVENTS:
            if not all(key in row for key in _BRACKET):
                raise ValueError(f'{where}: actual native X crossing bracket is missing')
            t0, t1, x0, x1 = (row[key] for key in _BRACKET)
            t = row['instrument_time_us']
            if not t0 <= t <= t1 or t1 <= t0 or not x0 <= row['x_mm'] <= x1 or x1 <= x0:
                raise ValueError(f'{where}: invalid forward native X crossing bracket')
