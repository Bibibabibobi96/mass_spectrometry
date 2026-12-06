"""Verify selected typed IP workers under the caller’s existing source protection."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from msplatform.results.ip_source import frozen_release_states
from msplatform.applications import ip_batch_evidence
from msplatform.results import ip_continuation

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def restore_reusable_batches(run: Path) -> dict:
    """Verify exact reused worker records without copying or launching particles."""
    run = run.resolve()
    plan = _read(run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json")
    batches = _read(run/"inputs/partial_batch_replay/batch_plan.json")
    if len(plan["units"]) != len(batches["batches"]):
        raise ValueError("partial replay inventory differs")
    mother = frozen_release_states(run, _read(run/"inputs/resolved_model.json"))
    restored = []
    for batch, unit in zip(batches["batches"], plan["units"], strict=True):
        index = batch["index"]
        if unit["key"] != f"batch_{index:04d}":
            raise ValueError("partial replay batch order differs")
        if unit["action"] != "reuse":
            continue
        parent = ip_continuation.reusable_batch_source(unit)
        records = ip_continuation.selected_ip_replay_records(parent, unit)
        indexed = dict(enumerate(records.values()))
        def bound(relative: str):
            return ip_continuation.require_bound_input(indexed, parent, parent / relative)
        folder = f"simion_batch_{index:04d}"
        input_path = f"{folder}/batch_input.json"
        bound(input_path)
        old_input = _read(parent / input_path)
        expected_ids = [row["particle_id"] for row in mother[batch["particle_id_min"]-1:batch["particle_id_max"]]]
        if old_input.get("batch") != batch or old_input.get("source_global_ids") != expected_ids:
            raise ValueError("partial replay worker inputs differ")
        completion_path = f"results/native_batch_completion_{index:04d}.json"
        bound(completion_path)
        ip_batch_evidence.typed_ip_batch_observations(parent, batch, _read(parent / completion_path), records.values())
        restored.append(index)
    return {"restored_batch_indices": restored}


def main(argv: Sequence[str] | None = None) -> None:
    """Private materialization of selected immutable whole-worker evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(restore_reusable_batches(args.run)))


if __name__ == "__main__":
    main()
