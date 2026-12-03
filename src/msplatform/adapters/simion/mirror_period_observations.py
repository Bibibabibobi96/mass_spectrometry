"""Read historical bare-mirror SIMION period observations without execution."""
from __future__ import annotations

import re
from pathlib import Path

from msplatform.contracts.machine_contracts import ContractError


PERIOD_EVENT = re.compile(
    r"MRTOF_MIRROR_PERIOD ion=(?P<ion>\d+) target_energy_ev=(?P<energy>[-+0-9.eE]+) "
    r"period_us=(?P<period>[-+0-9.eE]+) turns=(?P<turns>\d+) "
    r"x_mm=(?P<x>[-+0-9.eE]+) y_mm=(?P<y>[-+0-9.eE]+) z_mm=(?P<z>[-+0-9.eE]+) "
    r"vx_mm_us=(?P<vx>[-+0-9.eE]+) vy_mm_us=(?P<vy>[-+0-9.eE]+) "
    r"vz_mm_us=(?P<vz>[-+0-9.eE]+)"
)
FLY_COMPLETED = re.compile(
    r"(?:^|,)(?:Fly'm complete\. Splats:|Fly completed\.)\s*(?P<splats>\d+)(?:\s+splats)?",
    re.MULTILINE,
)


def read_period_events(log_path: Path, *, particle_count: int) -> dict[int, dict[str, float | int]]:
    """Decode the native log and require complete, unique native termination."""
    text = log_path.read_text(encoding="utf-8-sig")
    completion = list(FLY_COMPLETED.finditer(text))
    if len(completion) != 1 or int(completion[0].group("splats")) != particle_count:
        raise ContractError("mirror period flight did not terminate the complete probe cohort")
    events: dict[int, dict[str, float | int]] = {}
    for match in PERIOD_EVENT.finditer(text):
        ion = int(match.group("ion"))
        if ion in events:
            raise ContractError(f"duplicate mirror period event for ion {ion}")
        events[ion] = {
            "particle_id": ion,
            "target_energy_ev": float(match.group("energy")),
            "period_us": float(match.group("period")),
            "turns": int(match.group("turns")),
            "return_x_mm": float(match.group("x")),
            "return_y_mm": float(match.group("y")),
            "return_z_mm": float(match.group("z")),
            "return_vx_mm_us": float(match.group("vx")),
            "return_vy_mm_us": float(match.group("vy")),
            "return_vz_mm_us": float(match.group("vz")),
        }
    return events
