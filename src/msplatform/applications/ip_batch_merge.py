"""Validate and merge measured IP worker evidence under the existing native run."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.adapters.simion.particle_batch_io import (
    read_native_particle_csv, write_native_particle_csv, write_worker_csv_archive,
    merge_rebased_particle_csvs,
)
from msplatform.analysis.ip_batch_observations import (
    validate_worker_event_rows, validate_worker_sample_rows, validate_force_rows,
    validate_hs1_audit_phases, validate_rebased_rng_rows, validate_worker_hs1_audits,
)
from msplatform.components.ion_processor.force_protocol import STEP_COLUMNS, IMPULSE_COLUMNS
from msplatform.execution.recorded_file_removal import remove_recorded_files, write_json_atomic
from msplatform.io.file_identity import file_sha256
from msplatform.results import ip_continuation
from msplatform.results.ip_frozen_runtime import archive_merged_worker_csv_enabled

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def archive_merged_worker_csv(run: Path, batch: dict) -> dict:
    """Retain one consumed worker before the public merger opens the next."""
    run = run.resolve()
    prefix = f"merged_worker_csv_batch_{batch['index']:04d}"
    archive = run/"results"/(prefix+".zip")
    plan_path = run/"results"/(prefix+"_archive_plan.json")
    receipt_path = run/"results"/(prefix+"_archive_receipt.json")
    if any(path.exists() for path in (archive, plan_path, receipt_path)):
        raise ValueError("worker CSV archive outputs already exist; use a new run")
    records = []
    for name in ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv"):
        path = run/f"simion_batch_{batch['index']:04d}"/name
        if path.resolve() != path or not path.is_file() or path.is_symlink():
            raise ValueError("worker CSV archive source is not an exact same-run regular file")
        records.append(dict(path=path.relative_to(run).as_posix(),
                            bytes=path.stat().st_size, sha256=file_sha256(path)))
    if not records or len({record["path"] for record in records}) != len(records):
        raise ValueError("worker CSV archive source inventory is empty or duplicated")
    write_worker_csv_archive(run, archive, records)
    ip_continuation.verify_worker_csv_archive(archive, records)
    plan = dict(schema_version=1, role="ion_processor_worker_csv_archive_plan", status="verified",
                source_files=records, archive=dict(path=archive.relative_to(run).as_posix(),
                    bytes=archive.stat().st_size, sha256=file_sha256(archive)),
                validation_receipt_sha256=file_sha256(run/"results/batch_input_validation_receipt.json"),
                semantics="Byte-exact worker CSV preservation after all ID/HS1/seed checks and consumption by the public CSV merger; archives reconstruct evidence even if a later batch merge fails")
    write_json_atomic(plan_path, plan)
    receipt = dict(schema_version=1, role="ion_processor_worker_csv_archive_receipt", status="removal_pending",
                   plan_path=plan_path.relative_to(run).as_posix(), plan_sha256=file_sha256(plan_path), removed_files=[])
    write_json_atomic(receipt_path, receipt)
    try:
        for record in remove_recorded_files(run, records):
            receipt["removed_files"].append(record["path"])
            write_json_atomic(receipt_path, receipt)
    except Exception as exc:
        receipt.update(status="removal_failed", error=str(exc))
        write_json_atomic(receipt_path, receipt)
        raise
    receipt["status"] = "complete"
    write_json_atomic(receipt_path, receipt)
    return receipt



def merge_batches(run: Path, batch_plan: Path) -> dict:
    """Validate full native batch closure, then use public offset rebasing once."""
    archive_workers = archive_merged_worker_csv_enabled(run)
    c, plan = _read(run/"inputs/resolved_model.json"), _read(batch_plan)
    original_ids = c["injected_source"]["particle_ids"] if "injected_source" in c else None
    partial_path = run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json"
    partial = _read(partial_path) if partial_path.exists() else None
    reused = {item["key"]: item for item in partial["units"] if item["action"] == "reuse"} if partial else {}
    events, samples, seeds, audits, log_parts = [], [], [], [], []
    force_headers = {"extraction_steps.csv":STEP_COLUMNS, "extraction_impulses.csv":IMPULSE_COLUMNS}
    force_sources = {name:[] for name in force_headers}
    original_fields = None
    for batch in plan["batches"]:
        folder=run/f"simion_batch_{batch['index']:04d}"
        unit = reused.get(f"batch_{batch['index']:04d}")
        parent = ip_continuation.reusable_batch_source(unit) if unit else None
        source_folder = (parent/folder.name) if unit else folder
        archived = bool(unit and any(Path(item["path"]).suffix == ".zip" for item in unit["terminal_outputs"]))
        csv_folder = folder if archived else source_folder
        offset=0 if original_ids is not None else batch["simion_particle_id_offset"]
        log=(parent if unit else run)/f"logs/flight_batch_{batch['index']:04d}.log"
        log_text = log.read_text(encoding="utf-8-sig")
        if "ION_PROCESSOR_END" not in log_text:
            raise ValueError("batch lacks native completion sentinel")
        completion = require_one_fly_completion(log_text.splitlines())
        if completion.splats != batch["count"]:
            raise ValueError("batch native Fly splats differ from the declared particle count")
        fields, rows=read_native_particle_csv(csv_folder/"events.csv")
        if original_fields is None:original_fields=fields
        if fields!=original_fields:raise ValueError("batch event columns differ")
        expected=(original_ids[batch["particle_id_min"]-1:batch["particle_id_max"]]
                  if original_ids is not None else list(range(1,batch["count"]+1)))
        validate_worker_event_rows(rows, expected)
        _, sample_rows = read_native_particle_csv(csv_folder/"samples.csv")
        validate_worker_sample_rows(sample_rows, expected)
        events.append((csv_folder/"events.csv",offset));samples.append((csv_folder/"samples.csv",offset))
        for name in force_sources:
            force_fields, force_rows = read_native_particle_csv(csv_folder/name)
            validate_force_rows(force_fields, force_rows, force_headers[name], expected)
            force_sources[name].append((csv_folder/name,offset))
        seeds.append((source_folder/"collision_rng_seeds.csv",offset))
        audit_fields,audit=read_native_particle_csv(source_folder/"hs1_bound_parameters.csv")
        validate_hs1_audit_phases(audit)
        audits.append((audit_fields,audit))
        log_parts.append(f"BATCH_LOG index={batch['index']} offset={offset}\n"+log_text)
    merge_rebased_particle_csvs(events,run/"simion/events.csv")
    merge_rebased_particle_csvs(seeds,run/"simion/collision_rng_seeds.csv")
    _,seed_rows=read_native_particle_csv(run/"simion/collision_rng_seeds.csv")
    ids = validate_rebased_rng_rows(seed_rows, c, original_ids)
    canonical = validate_worker_hs1_audits(audits, c)
    write_native_particle_csv(run/"simion/hs1_bound_parameters.csv",audits[0][0],canonical)
    (run/"logs/flight.log").write_text("\n".join(log_parts),encoding="utf-8")
    for name, sources in force_sources.items():
        merge_rebased_particle_csvs(sources,run/"simion"/name)
    result=dict(schema_version=1,role="ion_processor_batch_merge",particle_count=len(ids),batch_count=len(plan["batches"]),all_ids_closed=True,
                hs1_audit="all per-worker rows validated; canonical CSV is the identical before/after pair",rng_policy=c["numerics"]["collision_rng_policy"])
    write_json_atomic(run/"results/batch_input_validation_receipt.json",
           {**result, "role": "ion_processor_batch_input_validation", "status": "validated_before_sample_merge"})
    archive_receipts = []
    def consumed_samples():
        for batch, source in zip(plan["batches"], samples, strict=True):
            yield source
            # The public merger closes each source before requesting the next.
            # Retain its byte-exact ZIP before removing any raw source file.
            if archive_workers and f"batch_{batch['index']:04d}" not in reused:
                archive_receipts.append(archive_merged_worker_csv(run, batch))
            unit = reused.get(f"batch_{batch['index']:04d}")
            if unit and any(Path(item["path"]).suffix == ".zip" for item in unit["terminal_outputs"]):
                origin = ip_continuation.reusable_batch_source(unit)
                archive_plan = origin/f"results/merged_worker_csv_batch_{batch['index']:04d}_archive_plan.json"
                list(remove_recorded_files(run, _read(archive_plan)["source_files"]))
    merge_rebased_particle_csvs(consumed_samples(),run/"simion/samples.csv")
    _write(run/"results/batch_merge_receipt.json",result)
    if archive_workers:
        write_json_atomic(run/"results/merged_worker_csv_archive_receipt.json",
            dict(schema_version=1, role="ion_processor_worker_csv_archive_aggregate", status="complete",
                 merge_receipt_sha256=file_sha256(run/"results/batch_merge_receipt.json"), batches=archive_receipts,
                 reused_batch_indices=[batch["index"] for batch in plan["batches"] if f"batch_{batch['index']:04d}" in reused]))
    return result


def main(argv: Sequence[str] | None = None) -> None:
    """Private measured-worker merge, without flight or resource admission."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--batch-plan", required=True, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(merge_batches(args.run, args.batch_plan)))


if __name__ == "__main__":
    main()
