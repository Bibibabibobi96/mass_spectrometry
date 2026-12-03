"""Full-mother lifecycle snapshots from supported recorded states, with no extrapolation."""
from __future__ import annotations

import math
import numpy as np

from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS


STATUSES = ("upstream_not_transferred", "not_born", "active", "reached_exit", "lost", "numerical_unsupported")
LABELS = ("Upstream not transferred", "Not born", "Active supported", "Reached exit", "Lost", "Numerically unsupported")


def _supported_state(track: list[dict], time_us: float, maximum_gap_us: float) -> tuple[dict | None, dict]:
    """Use an exact saved state or one adjacent, bounded canonical bracket."""
    times = np.asarray([r["t_us"] for r in track], dtype=float)
    if not len(times) or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        return None, dict(support_reason="missing_or_nonmonotone_canonical_track")
    index = int(np.searchsorted(times, time_us))
    if index < len(times) and times[index] == time_us:
        state = track[index]
        if not all(math.isfinite(float(state[key])) for key in PROJECT_TIMED_STATE_FIELDS):
            return None, dict(support_reason="nonfinite_saved_state")
        return {key: float(state[key]) for key in PROJECT_TIMED_STATE_FIELDS[1:]}, dict(
            support_reason="exact_saved_state", lower_t_us=time_us, upper_t_us=time_us, bracket_gap_us=0.)
    if index == 0 or index == len(times):
        return None, dict(support_reason="no_canonical_bracket")
    first, second = track[index-1], track[index]
    gap = float(times[index]-times[index-1])
    serial = 8*np.finfo(float).eps*max(abs(times[index-1]), abs(times[index]))
    evidence = dict(lower_t_us=float(times[index-1]), upper_t_us=float(times[index]),
                    bracket_gap_us=gap, maximum_gap_us=maximum_gap_us, serialization_bound_us=serial)
    if gap > maximum_gap_us+serial:
        return None, dict(evidence, support_reason="canonical_bracket_gap_exceeds_bound")
    if not all(math.isfinite(float(row[key])) for row in (first, second) for key in PROJECT_TIMED_STATE_FIELDS):
        return None, dict(evidence, support_reason="nonfinite_bracket_state")
    fraction = (time_us-times[index-1])/gap
    state = {key: float(first[key]+fraction*(second[key]-first[key])) for key in PROJECT_TIMED_STATE_FIELDS[1:]}
    return state, dict(evidence, support_reason="bounded_canonical_interpolation", interpolation_fraction=float(fraction))


def prepare_transport_snapshots(cases: list[dict]) -> dict:
    """Prepare shared absolute times, every mother ID and supported active states.

    Times are five points from first birth to last terminal plus the earliest
    and median actual exit crossing. Active lifetime is [birth, terminal).
    Exact saved states need no inferred bracket; other states require adjacent
    canonical observations within sample cadence + maximum step + serialization.
    """
    if not cases or len({c["case"]["case_id"] for c in cases}) != len(cases):
        raise ValueError("Nonempty unique cases required")
    births = [r["t_us"] for c in cases for r in c["births"].values()]
    terminals = [r["t_us"] for c in cases for r in c["terminals"].values()]
    if not births or not terminals or not np.isfinite([*births, *terminals]).all():
        raise ValueError("Finite actual birth and terminal support required")
    exits = [r["t_us"] for c in cases for r in c["planes"].get("p1_exit", {}).values()]
    if not np.isfinite(exits).all():
        raise ValueError("Finite actual exit times required")
    anchors = [float(min(exits)), float(np.median(exits))] if exits else []
    times = sorted(set([*map(float, np.linspace(min(births), max(terminals), 5)), *anchors]))
    rows, counts = [], []
    for case in cases:
        spec = case["case"]
        if case["births"].keys() != case["terminals"].keys() or not case["births"].keys() <= case["census"].keys():
            raise ValueError("Birth/terminal/mother identity mismatch")
        if any(case["terminals"][pid]["t_us"] < birth["t_us"] for pid, birth in case["births"].items()):
            raise ValueError("Terminal before birth")
        maximum_gap = float(spec["sample_interval_us"])+float(spec["maximum_step_us"])
        if not math.isfinite(maximum_gap) or maximum_gap <= 0:
            raise ValueError("Positive finite canonical interpolation bound required")
        for index, time_us in enumerate(times):
            number = dict.fromkeys(STATUSES, 0)
            for pid in sorted(case["census"]):
                birth, terminal = case["births"].get(pid), case["terminals"].get(pid)
                row = dict(case_id=spec["case_id"], snapshot_index=index, particle_id=pid,
                           t_us=time_us, mother_count=len(case["census"]), input_count=len(case["births"]),
                           birth_t_us=birth["t_us"] if birth else None,
                           terminal_t_us=terminal["t_us"] if terminal else None,
                           terminal_reason=terminal["reason"] if terminal else None,
                           **dict.fromkeys(PROJECT_TIMED_STATE_FIELDS[1:]))
                if birth is None:
                    status = "upstream_not_transferred"
                elif time_us < birth["t_us"]:
                    status = "not_born"
                elif time_us >= terminal["t_us"]:
                    status = "reached_exit" if terminal["reason"] == "reached_exit" else "lost"
                else:
                    # Never admit raw post-terminal halo as a canonical bracket.
                    track = [r for r in case["tracks"].get(pid, []) if birth["t_us"] <= r["t_us"] <= terminal["t_us"]]
                    state, evidence = _supported_state(track, time_us, maximum_gap)
                    row.update(evidence)
                    status = "active" if state is not None else "numerical_unsupported"
                    if state is not None:
                        row.update(state)
                row["status"] = status
                number[status] += 1
                rows.append(row)
            counts.append(dict(case_id=spec["case_id"], snapshot_index=index, t_us=time_us,
                               mother_count=len(case["census"]), input_count=len(case["births"]), **number))
    return dict(times_us=times, rows=rows, counts=counts, exit_anchor_times_us=anchors,
                status_definitions=dict(zip(STATUSES, LABELS)))


def prepare_display_zoom_centers(prepared: dict) -> list[dict]:
    """Describe display-only means of the identical supported active groups."""
    result = []
    for count in prepared["counts"]:
        active = [r for r in prepared["rows"] if r["case_id"] == count["case_id"]
                  and r["snapshot_index"] == count["snapshot_index"] and r["status"] == "active"]
        result.append(dict(case_id=count["case_id"], snapshot_index=count["snapshot_index"],
                           t_us=count["t_us"], active_count=len(active),
                           active_ids=[r["particle_id"] for r in active],
                           **{f"mean_{axis}_mm": float(np.mean([r[f"{axis}_mm"] for r in active]))
                              if active else None for axis in "xyz"}))
    return result
