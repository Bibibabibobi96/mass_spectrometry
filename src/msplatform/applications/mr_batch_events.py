"""Validate complete MR batch observation coverage and publish merged evidence.

The caller supplies the original batch order and cohort interval. This operation
never selects survivors, regenerates births, or runs the native transport.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.io.mr_batch_events import (
    FORMAT as BATCH_FORMAT, ID_SPACE, SINGLE_FLIGHT_ROLE, require_single_flight_trial, write_batch_events,
)
from msplatform.io.strict_json import load_json_object
from msplatform.execution.retention import file_record
from msplatform.io.mr_batch_trajectory import (
    declared_trajectory, native_trajectory_rows, read_trajectory, write_trajectory,
)
from msplatform.adapters.simion.mr_observations import (
    read_scientific_events, copy_rebased_legacy_batch_log,
    batch_completion_line, complete_native_batch,
)


def merge_rebased_event_logs(
    *, batches: list[tuple[Path, int, int]], particle_count: int,
    output_path: Path, receipt_path: Path, particle_id_min: int = 1,
    scientific_event_outputs: list[dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    if not batches:
        raise ValueError("at least one batch log is required")
    if scientific_event_outputs is not None:
        return merge_declared_batches(batches=batches, declarations=scientific_event_outputs,
            particle_count=particle_count, particle_id_min=particle_id_min, output_path=output_path, receipt_path=receipt_path)
    # Explicit historical-log READ adapter. New materializers declare typed events and
    # take the structured branch above; never duplicate native scientific output.
    covered: list[int] = []
    records = []
    total_splats = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(output_path.name + ".legacy.partial")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as merged:
            for path, offset, count in batches:
                if offset < 0 or count < 1:
                    raise ValueError("batch offset/count is invalid")
                completions, log_identity = copy_rebased_legacy_batch_log(
                    path, merged, offset=offset, count=count,
                )
                if len(completions) != 1 or completions[0].splats != count:
                    raise ValueError(f"batch completion differs from its plan: {path}")
                covered.extend(range(offset + 1, offset + count + 1))
                total_splats += count
                records.append({"path": str(path.resolve()), "sha256": log_identity,
                                "offset": offset, "count": count})
            expected_ids = list(range(particle_id_min, particle_id_min + particle_count))
            if covered != expected_ids or total_splats != particle_count:
                raise ValueError("batch logs do not cover the frozen cohort exactly once")
            merged.write(batch_completion_line(particle_count))
        temporary.replace(output_path)
    finally:
        temporary.unlink(missing_ok=True)
    receipt = {
        "schema_version": 1,
        "role": "mrtof_rebased_batch_log_merge",
        "status": "success",
        "particle_count": particle_count,
        "global_particle_ids": [expected_ids[0], expected_ids[-1]],
        "all_batch_losses_retained": True,
        "batches": records,
        "merged_log": {"path": str(output_path.resolve()), "sha256": file_sha256(output_path).lower()},
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def merge_declared_batches(*, batches, declarations, particle_count, particle_id_min, output_path, receipt_path, batch_original_ids=None):
    if len(batches) != len(declarations):
        raise ValueError("every batch must declare its scientific event output")
    if batch_original_ids is not None:
        if len(batch_original_ids) != len(batches) or any(
            len(ids) != batch[2] for ids, batch in zip(batch_original_ids, batches, strict=True)
        ):
            raise ValueError("original particle IDs must match every frozen batch count")
        original_ids = [particle for group in batch_original_ids for particle in group]
        if len(original_ids) != particle_count or len(set(original_ids)) != particle_count:
            raise ValueError("original particle IDs must cover the frozen cohort exactly once")
    records, covered = [], []
    trajectory_path=receipt_path.with_name(receipt_path.stem+".trajectory.parquet")
    trajectories = []
    for batch_number, ((log, offset, count), declaration) in enumerate(zip(batches, declarations, strict=True)):
        actual_ids = batch_original_ids[batch_number] if batch_original_ids is not None else list(range(1,count+1))
        if batch_original_ids is None and isinstance(declaration, dict) and declaration.get("format") == BATCH_FORMAT:
            record = declaration.get("events_record", {})
            if record.get("offset") != offset or record.get("count") != count:
                raise ValueError("batch event interval differs")
        rows, completions, log_identity = read_scientific_events(log, scientific_event_output=declaration)
        if len(completions) != 1 or completions[0].splats != count:
            raise ValueError("structured batch lacks exact native completion")
        terminal = []
        for row in rows:
            local = int(row["ion"])
            if local not in actual_ids:
                raise ValueError("structured batch ID is outside its frozen interval")
            if row["kind"] == "terminal": terminal.append(local)
        if sorted(terminal) != sorted(actual_ids):
            raise ValueError("structured batch lacks exact terminal coverage")
        if declaration is not None and declaration.get("trajectory_path") is not None:
            expected_trajectory_ids = set(actual_ids if batch_original_ids is not None else
                                          (local + offset for local in actual_ids))
            trajectories.append((declared_trajectory(declaration), expected_trajectory_ids))
        covered.extend(actual_ids if batch_original_ids is not None else range(offset+1,offset+count+1))
        record = dict(path=str(log.resolve()),bytes=log.stat().st_size,sha256=log_identity,scientific_event_output=declaration,offset=offset,count=count)
        if batch_original_ids is not None:
            record["original_particle_ids"] = list(actual_ids)
            record["source_id_space"] = "declared_original_ids"
        else:
            record["source_id_space"] = "typed_local_offset" if isinstance(declaration, dict) and declaration.get("format") == BATCH_FORMAT else "historical_local_offset"
        records.append(record)
    expected=[particle for group in batch_original_ids for particle in group] if batch_original_ids is not None else list(range(particle_id_min,particle_id_min+particle_count))
    if covered != expected:
        raise ValueError("structured batches do not cover frozen cohort exactly once")
    trajectory_record = None
    if trajectories:
        if len(trajectories) != len(batches):
            raise ValueError("trajectory recording is missing from one or more batches")

        def joined_trajectories():
            for record, expected_ids in trajectories:
                seen = set()
                for row in read_trajectory(record):
                    if row["ion"] not in expected_ids:
                        raise ValueError("trajectory ID is outside frozen batch")
                    seen.add(row["ion"])
                    yield row
                if seen != expected_ids:
                    raise ValueError("trajectory does not cover frozen batch")

        trajectory_record = write_trajectory(trajectory_path, joined_trajectories(), expected_ids=expected)
    output_path.parent.mkdir(parents=True,exist_ok=True)
    output_path.write_text(batch_completion_line(particle_count), encoding="utf-8")
    result=dict(schema_version=1,role="mrtof_rebased_batch_log_merge",status="success",particle_count=particle_count,
        global_particle_ids=[expected[0],expected[-1]],all_batch_losses_retained=True,batches=records,
        merged_log=file_record(output_path),scientific_event_output=dict(format="mr_batch_event_view_v1", batches=records),
        scientific_event_records={})
    if trajectory_record is not None:
        result["scientific_event_output"]["trajectory_path"]=str(trajectory_path.resolve())
        result["scientific_event_output"]["trajectory_record"]=trajectory_record
        result["scientific_event_records"]["trajectory"]=trajectory_record
    receipt_path.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    publish = sub.add_parser("publish")
    publish.add_argument("--log", required=True, type=Path)
    publish.add_argument("--wire", required=True, type=Path)
    publish.add_argument("--output", required=True, type=Path)
    publish.add_argument("--declaration", required=True, type=Path)
    publish.add_argument("--offset", required=True, type=int)
    publish.add_argument("--count", required=True, type=int)
    publish.add_argument("--trajectory-wire", type=Path)
    publish.add_argument("--trajectory-output", type=Path)
    publish.add_argument("--single-trial", type=Path)
    merge = sub.add_parser("merge")
    merge.add_argument("--particle-count", required=True, type=int)
    merge.add_argument("--particle-id-min", type=int, default=1)
    merge.add_argument("--batch-log", action="append", nargs=3, required=True)
    merge.add_argument("--output", required=True, type=Path)
    merge.add_argument("--receipt", required=True, type=Path)
    merge.add_argument("--batch-scientific-output", action="append")
    args = parser.parse_args()
    if args.command == "publish":
        if (args.trajectory_wire is None) != (args.trajectory_output is None):
            parser.error("trajectory wire and typed output must be supplied together")
        single_records = None
        if args.single_trial is not None:
            trial = load_json_object(args.single_trial)
            require_single_flight_trial(trial)
            if (args.offset != 0 or args.count != 1
                    or bool(trial.get("trajectory_recording")) != (args.trajectory_wire is not None)):
                raise ValueError("single-flight outputs differ from their frozen cohort or recording request")
            single_records = dict(
                trial_materialization=file_record(args.single_trial.resolve()),
                native_log=file_record(args.log.resolve()),
            )
        wire = {"events_path": str(args.wire)}
        if not complete_native_batch(args.log, args.count, wire):
            raise ValueError("native batch is incomplete")
        rows, _, _ = read_scientific_events(args.log, scientific_event_output=wire)
        record = write_batch_events(args.output, rows, offset=args.offset, count=args.count)
        declaration = dict(events_path=str(args.output.resolve()), format=BATCH_FORMAT, id_space=ID_SPACE, events_record=record)
        if args.trajectory_wire is not None:
            trajectory = write_trajectory(
                args.trajectory_output,
                native_trajectory_rows(args.trajectory_wire, offset=args.offset, count=args.count),
                expected_ids=range(args.offset + 1, args.offset + args.count + 1),
            )
            declaration.update(trajectory_path=trajectory["path"], trajectory_record=trajectory)
        if single_records is not None:
            declaration = dict(schema_version=1, role=SINGLE_FLIGHT_ROLE, status="success",
                               scientific_event_output=declaration, **single_records)
        args.declaration.write_text(json.dumps(declaration) + "\n", encoding="utf-8")
        return 0
    merge_rebased_event_logs(
        batches=[(Path(path), int(offset), int(count)) for path, offset, count in args.batch_log],
        particle_count=args.particle_count, output_path=args.output,
        receipt_path=args.receipt, particle_id_min=args.particle_id_min,
        scientific_event_outputs=([json.loads(value) for value in args.batch_scientific_output] if args.batch_scientific_output is not None else None),
    )
    print("MRTOF_BATCH_LOG_MERGE=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
