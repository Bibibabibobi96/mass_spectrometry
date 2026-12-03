"""Pure independent-work counts and contiguous ordinal transport intervals.

These existing integer projections neither load resource policy nor admit work.
"""
from __future__ import annotations
from typing import Any

def _balanced_lane_loads(total: int, lane_count: int) -> list[int]:
    """Split positive independent-particle work as evenly as possible."""
    if total < 0 or lane_count < 1:
        raise ValueError("balanced lane inputs are invalid")
    quotient, remainder = divmod(total, lane_count)
    return [quotient + (1 if index < remainder else 0) for index in range(lane_count)]


def _batches_from_counts(
    counts: list[int], first_count: int = 0, unit: str = "particles"
) -> list[dict[str, int]]:
    """Publish contiguous canonical particle or work-item ranges."""
    batches: list[dict[str, int]] = []
    next_particle_id = first_count + 1
    range_prefix = "particle" if unit == "particles" else "work_item"
    for index, count in enumerate(counts, start=1):
        batches.append({
            "index": index,
            "count": count,
            f"{range_prefix}_id_min": next_particle_id,
            f"{range_prefix}_id_max": next_particle_id + count - 1,
            **({"simion_particle_id_offset": next_particle_id - 1}
               if unit == "particles" else {}),
        })
        next_particle_id += count
    return batches


def plan_single_wave_batches(particle_count: int, batch_count: int) -> dict[str, Any]:
    """Return an exact balanced partition of canonical IDs ``1..particle_count``."""
    if isinstance(particle_count, bool) or particle_count < 1:
        raise ValueError("particle count must be a positive integer")
    if isinstance(batch_count, bool) or not 1 <= batch_count <= particle_count:
        raise ValueError("batch count must be between one and the particle count")
    counts = _balanced_lane_loads(particle_count, batch_count)
    batches = _batches_from_counts(counts)
    offset = sum(counts)
    if offset != particle_count:
        raise AssertionError("single-wave batch plan does not cover its population")
    return {
        "schema_version": 1,
        "role": "simion_single_wave_particle_batch_plan",
        "dispatch": "single_wave_parallel",
        "particle_count": particle_count,
        "batch_count": batch_count,
        "batches": batches,
    }


def batch_plan_from_dispatch(dispatch_plan: dict[str, Any]) -> dict[str, Any]:
    """Project the scheduler's current particle partition into merge format."""
    if dispatch_plan.get("role") != "simion_repository_dispatch_plan":
        raise ValueError("dispatch plan has an unsupported role")
    waves = dispatch_plan.get("waves")
    if not isinstance(waves, list) or len(waves) != 1 or not isinstance(waves[0], dict):
        raise ValueError("dispatch plan must contain exactly one wave")
    wave = waves[0]
    batches = wave.get("batches")
    if not isinstance(batches, list) or not batches:
        raise ValueError("dispatch wave has no particle batches")
    result = {
        "schema_version": 1,
        "role": "simion_single_wave_particle_batch_plan",
        "dispatch": "single_wave_parallel",
        "particle_count": dispatch_plan.get("particle_count"),
        "batch_count": len(batches),
        "coverage": wave.get("coverage"),
        "batches": batches,
    }
    if wave.get("coverage") == "complete_population":
        expected = list(range(1, int(result["particle_count"]) + 1))
        actual = [
            particle_id
            for batch in batches
            for particle_id in range(
                batch["particle_id_min"], batch["particle_id_max"] + 1
            )
        ]
        if actual != expected:
            raise ValueError("complete dispatch wave does not cover each particle exactly once")
    return result


def main() -> int:
    """Write the existing batch-count or one-wave dispatch projection."""
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--particle-count", type=int)
    parser.add_argument("--batch-count", type=int)
    parser.add_argument("--from-dispatch-plan", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.from_dispatch_plan:
        if args.particle_count or args.batch_count:
            parser.error("dispatch projection accepts no other operation")
        dispatch = json.loads(args.from_dispatch_plan.read_text(encoding="utf-8-sig"))
        result = batch_plan_from_dispatch(dispatch)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"SIMION_DISPATCH_BATCH_PLAN=PASS BATCHES={result['batch_count']}")
        return 0
    if args.particle_count is None or args.batch_count is None:
        parser.error("batch planning requires --particle-count and --batch-count")
    plan = plan_single_wave_batches(args.particle_count, args.batch_count)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print("SIMION_SINGLE_WAVE_BATCH_PLAN=PASS "
          f"PARTICLES={args.particle_count} BATCHES={args.batch_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
