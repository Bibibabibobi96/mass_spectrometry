"""Restore the selected IP worker CSV evidence under its caller's source protection.

Raw completed workers stay at the original owner. Only required archived CSVs
are decoded to the new run; this step never launches or regenerates particles.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from msplatform.adapters.simion.particle_batch_io import restore_worker_csv_archive
from msplatform.results.ip_source import frozen_release_states
from msplatform.results import ip_continuation

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def restore_reusable_batches(run: Path) -> dict:
    """Reference raw workers; extract only archived CSVs required by the merger."""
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
        paths = {Path(item["path"]).resolve(): item["sha256"] for item in unit["terminal_outputs"]}
        folder = f"simion_batch_{index:04d}"
        old_input = _read(parent/folder/"batch_input.json")
        expected_ids = [row["particle_id"] for row in mother[batch["particle_id_min"]-1:batch["particle_id_max"]]]
        if old_input.get("batch") != batch or old_input.get("source_global_ids") != expected_ids:
            raise ValueError("partial replay worker inputs differ")
        def require_bound(relative: str) -> None:
            source = (parent/relative).resolve()
            if source not in paths:
                raise ValueError("partial replay source is not bound by the plan")
        for relative in (f"logs/flight_batch_{index:04d}.log", f"results/native_batch_completion_{index:04d}.json",
                         f"{folder}/collision_rng_seeds.csv", f"{folder}/hs1_bound_parameters.csv"):
            require_bound(relative)
        prefix = f"results/merged_worker_csv_batch_{index:04d}"
        archive = (parent/(prefix+".zip")).resolve()
        names = [f"{folder}/{name}" for name in ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv")]
        if archive in paths:
            archive_plan = (parent/(prefix+"_archive_plan.json")).resolve()
            if archive_plan not in paths:
                raise ValueError("partial archive plan is not bound")
            metadata = _read(archive_plan)
            (run/folder).mkdir(exist_ok=True)
            restore_worker_csv_archive(archive, run, names, metadata["source_files"])
        else:
            for name in names:
                require_bound(name)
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
