"""Admit frozen IP batch slices and publish their native inputs within the existing run.

This private worker neither owns a Store nor chooses resource partitions or
regenerates particles. The selected frozen mother cohort remains authoritative.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Sequence

from msplatform.adapters.simion.ip_evaluation import IP_BATCH_CONTROLS, materialize_native_batch_inputs
from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.results.ip_frozen_runtime import read_frozen_runtime_profile
from msplatform.results.ip_source import frozen_release_states


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def materialize_batches(run: Path, batch_plan: Path) -> dict:
    """Preserve admitted partial waves and existing receipt-bound worker inputs."""
    run = run.resolve()
    c = _read(run/"inputs/resolved_model.json")
    retain = read_frozen_runtime_profile(run)["retain_batch_trajectories"]
    if not isinstance(retain, bool):
        raise ValueError("retain_batch_trajectories must be boolean")
    plan = _read(batch_plan)
    partial_path = run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json"
    reused = {item["key"] for item in _read(partial_path)["units"] if item["action"] == "reuse"} if partial_path.exists() else set()
    mother = frozen_release_states(run, c)
    if type(plan["particle_count"]) is not int or plan["particle_count"] != len(mother):
        raise ValueError("batch plan population differs from frozen mother cohort")
    workers = []
    for batch in plan["batches"]:
        if any(type(batch[key]) is not int for key in
               ("index", "particle_id_min", "particle_id_max", "count", "simion_particle_id_offset")):
            raise ValueError("canonical batch interval fields must be integers")
        if batch["index"] < 1:
            raise ValueError("invalid canonical batch index")
        if f"batch_{batch['index']:04d}" in reused:
            continue
        first, last, offset = (batch[k] for k in ("particle_id_min", "particle_id_max", "simion_particle_id_offset"))
        if not 1<=first<=last<=len(mother) or last-first+1!=batch["count"] or offset!=first-1:
            raise ValueError("invalid canonical batch interval")
        folder = run/f"simion_batch_{batch['index']:04d}"
        receipt = folder/"batch_input.json"
        if receipt.exists():
            if _read(receipt)["batch"] != batch:
                raise ValueError("replan changed an already materialized batch")
        else:
            worker_config = copy.deepcopy(c)
            worker_config["execution_batch"] = dict(particle_id_offset=offset, particle_id_min=first,
                particle_id_max=last, retain_trajectories=retain)
            if "injected_source" in c:
                worker_config["execution_batch"]["global_particle_ids"] = [r["particle_id"] for r in mother[first-1:last]]
            particles = []
            for local_id, row in enumerate(mother[first-1:last], 1):
                velocity = [row[k] for k in ("vx_m_s", "vy_m_s", "vz_m_s")]
                position = [row[k] for k in ("x_mm", "y_mm", "z_mm")]
                particles.append(dict(local_id=local_id, native_position_mm=position, native_velocity_m_s=velocity,
                    energy_ev=kinetic_energy_ev(row["mass_amu"], *velocity), mass_amu=row["mass_amu"],
                    charge_state=row["charge_state"], project_position_mm=list(to_project_position(c, position)),
                    project_velocity_m_s=list(to_project_vector(c, velocity)),
                    arrival_time_us=row["arrival_time_us"] if "injected_source" in c else 0))
            native = materialize_native_batch_inputs(run, batch, worker_config, particles)
            _write(receipt, dict(batch=batch, source_global_ids=[r["particle_id"] for r in mother[first-1:last]],
                iob_policy=native["iob_policy"], native_field_directory=c["native_field"]["directory"]))
        workers.append(dict(batch=batch, directory=str(folder)))
    config = _read(run/"run_config.json")
    for worker in workers:
        for path in Path(worker["directory"]).iterdir():
            if path.name in (*IP_BATCH_CONTROLS, "processor.fly2", "source_states.lua", "frozen_config.lua", "batch_input.json"):
                config.setdefault("inputs", {})[str(path.relative_to(run))] = str(path)
    config.setdefault("inputs", {}).update(simion_dispatch_request=str(run/"inputs/simion_dispatch_request.json"),
                                          simion_batch_plan=str(batch_plan))
    _write(run/"run_config.json", config)
    _write(run/"results/batch_materialization.json", dict(workers=workers))
    return dict(workers=workers)


def main(argv: Sequence[str] | None = None) -> None:
    """Private prepared-run materialization, within the sole IP native operation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--batch-plan", required=True, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(materialize_batches(args.run, args.batch_plan)))


if __name__ == "__main__":
    main()
