"""Admit bound observations from stopped SIMION ion-processor workers."""
from __future__ import annotations

from pathlib import Path

from msplatform.io.manifest_records import record_path
from msplatform.results.ip_continuation import read_ip_json_object, require_bound_input


def private_ip_batch_bound_records(completion: dict) -> tuple:
    """Inventory of FileRecords from a receipt owned by a stopped live worker."""
    records = [completion.get(key) for key in ("sampled_trajectory", "native_events", "collision_rng", "stdout")]
    force = completion.get("force_observations")
    if isinstance(force, dict):
        records.extend(force.values())
    if not all(isinstance(record, dict) for record in records):
        raise ValueError("IP private checkpoint observation inventory differs")
    return tuple(records)


def typed_ip_batch_observations(owner: Path, batch: dict, completion: dict, bound_records, *,
                                 private_checkpoint: Path | None = None) -> dict[str, dict]:
    """Authenticate current observations from the same closed worker.

    `bound_records` is the predecessor manifest or verified replay-plan
    inventory; an embedded record never establishes its own authority.
    """
    from msplatform.adapters.simion.native_completion import require_one_fly_completion
    from msplatform.io.ip_force_observations import TABLES, format_id
    from msplatform.io.ip_native_events import FORMAT as EVENT_FORMAT
    from msplatform.io.ip_sample_table import FORMAT as SAMPLE_FORMAT

    from msplatform.io.ip_collision_observations import RNG_FORMAT, RNG_NAME, read_hs1_observation

    index = batch["index"]
    if (type(completion.get("schema_version")) is not int or completion["schema_version"] != 4
            or completion.get("role") != "ion_processor_native_batch_completion"
            or completion.get("batch") != batch
            or completion.get("process_name") != f"ion_processor_batch_{index:04d}"
            or completion.get("completed") is not True
            or type(completion.get("exit_code")) is not int or completion["exit_code"] != 0
            or any(type(completion.get(key)) is not int or completion[key] <= 0
                   for key in ("root_process_id", "root_process_started_at_utc_ticks"))):
        raise ValueError("IP typed batch completion differs from its closed current worker")
    records = dict(enumerate(bound_records))
    owner = owner.resolve()
    observation_directory = owner / "results" if private_checkpoint is None else private_checkpoint
    if private_checkpoint is not None and (private_checkpoint.resolve(strict=True) != private_checkpoint
            or private_checkpoint.is_relative_to(owner) or owner.is_relative_to(private_checkpoint)):
        raise ValueError("IP fresh sample checkpoint is not in explicit private work")
    output_paths = {
        "sampled_trajectory": observation_directory / f"native_batch_samples_{index:04d}.parquet",
        "native_events": observation_directory / f"native_batch_events_{index:04d}.parquet",
        "stdout": owner / "logs" / f"flight_batch_{index:04d}.log",
    }
    collision_directory = (observation_directory / f"native_batch_collision_{index:04d}"
                           if private_checkpoint is None else private_checkpoint / "collision")
    output_paths["collision_rng"] = collision_directory / RNG_NAME
    read_hs1_observation(completion.get("hs1_observation"))
    model = read_ip_json_object(owner / "inputs/resolved_model.json")
    force = completion.get("force_observations")
    if "extraction_force_audit" in model:
        if not isinstance(force, dict) or set(force) != set(TABLES):
            raise ValueError("IP typed batch completion lacks both declared force observations")
    elif "force_observations" in completion:
        raise ValueError("IP typed batch completion has undeclared force observations")

    declared_records = dict(completion)
    codecs = {"sampled_trajectory": SAMPLE_FORMAT, "native_events": EVENT_FORMAT, "collision_rng": RNG_FORMAT}
    if force is not None:
        force_dir = (owner / "results" / f"native_batch_force_{index:04d}"
                     if private_checkpoint is None else private_checkpoint / "force")
        for table, (stem, _, _) in TABLES.items():
            key = "force_" + table
            output_paths[key] = force_dir / (stem + ".parquet")
            declared_records[key] = force[table]
            codecs[key] = format_id(table)

    selected = {}
    for key, path in output_paths.items():
        declared = declared_records.get(key)
        if (not isinstance(declared, dict) or not isinstance(declared.get("path"), str)
                or record_path(declared, base_dir=owner) != path or path.resolve(strict=True) != path):
            raise ValueError("IP typed batch completion path differs: " + key)
        actual = require_bound_input(records, owner, path)
        if (type(declared.get("bytes")) is not int or declared["bytes"] != actual["bytes"]
                or str(declared.get("sha256", "")).upper() != actual["sha256"].upper()):
            raise ValueError("IP typed batch completion identity differs: " + key)
        selected[key] = dict(actual, path=str(path))
    for key, codec in codecs.items():
        if declared_records[key].get("format") != codec:
            raise ValueError("IP typed batch observation format differs: " + key)
        selected[key]["format"] = codec
    text = output_paths["stdout"].read_text(encoding="utf-8-sig").splitlines()
    if "ION_PROCESSOR_END" not in text or require_one_fly_completion(text).splats != batch["count"]:
        raise ValueError("IP typed batch Fly completion differs from the frozen particle count")
    return selected
