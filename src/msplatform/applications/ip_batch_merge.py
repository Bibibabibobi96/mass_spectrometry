"""Validate and merge measured IP worker evidence under the existing native run."""
from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path
from typing import Sequence

from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.io.ip_collision_observations import (
    HS1_WIRE, RNG_FORMAT, RNG_NAME, RNG_WIRE, decode_owned_hs1_wire, decode_owned_rng_wire,
    publish_rng_observations, read_hs1_observation, read_rng_observations,
)
from msplatform.analysis.ip_batch_observations import (
    validate_rebased_rng_rows, validate_worker_hs1_audits,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record
from msplatform.applications import ip_batch_evidence
from msplatform.results import ip_continuation

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def merge_batches(run: Path, batch_plan: Path, *, native_work: Path | None = None) -> dict:
    """Combine the existing stopped worker outputs in exact frozen partition order.

    The native launch owner calls this after its wave drain, passing the same
    Store-owned work root when any worker ran. All-reuse never opens native work.
    """
    from msplatform.io.ip_force_observations import TABLES
    from msplatform.io.ip_sample_table import NAME
    run = run.resolve(strict=True)
    if native_work is None:
        raise ValueError("IP event selection requires its explicit Store-owned private work")
    native_work = ip_continuation.ip_observation_work_root(run, native_work)
    event_input = native_work / ip_continuation.IP_POPULATION_EVENT_INPUT
    if event_input.exists():
        raise FileExistsError("IP private population event input already exists")
    model_record = file_record(run / "inputs/resolved_model.json", "required_evidence")
    sample_target = run / "results" / NAME
    if sample_target.exists():
        raise FileExistsError("IP aggregate sample table already exists")
    c, plan = _read(run/"inputs/resolved_model.json"), _read(batch_plan)
    original_ids = c["injected_source"]["particle_ids"] if "injected_source" in c else None
    partial_path = run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json"
    partial = _read(partial_path) if partial_path.exists() else None
    reused = {item["key"]: item for item in partial["units"] if item["action"] == "reuse"} if partial else {}
    events, samples, seeds, audits, log_parts = [], [], [], [], []
    forces = []
    force_audit = "extraction_force_audit" in c
    for batch in plan["batches"]:
        unit = reused.get(f"batch_{batch['index']:04d}")
        parent = ip_continuation.reusable_batch_source(unit) if unit else None
        index = batch["index"]
        selected = ip_continuation.selected_ip_replay_records(parent, unit) if unit else {}
        offset=0 if original_ids is not None else batch["simion_particle_id_offset"]
        log=(parent if unit else run)/f"logs/flight_batch_{batch['index']:04d}.log"
        receipt_name = f"native_batch_completion_{index:04d}.json"
        if unit:
            receipt = parent / "results" / receipt_name
            if receipt not in selected:
                raise ValueError("IP replay lacks its selected current completion")
            verify_record("IP replay current completion", selected[receipt], base_dir=parent)
            fact = _read(receipt)
            observed = ip_batch_evidence.typed_ip_batch_observations(parent, batch, fact, selected.values())
        else:
            private_checkpoint = native_work / f"ip_batch_{index:04d}" / "checkpoint"
            receipt = private_checkpoint / receipt_name
            if receipt.resolve(strict=True) != receipt:
                raise ValueError("IP fresh batch completion cannot leave its own private checkpoint")
            fact = _read(receipt)
            observed = ip_batch_evidence.typed_ip_batch_observations(
                run, batch, fact, ip_batch_evidence.private_ip_batch_bound_records(fact),
                private_checkpoint=private_checkpoint,
            )
        sample = observed["sampled_trajectory"]
        log_text = log.read_text(encoding="utf-8-sig")
        expected=(original_ids[batch["particle_id_min"]-1:batch["particle_id_max"]]
                  if original_ids is not None else list(range(1,batch["count"]+1)))
        events.append(observed["native_events"])
        population = tuple(particle + offset for particle in expected)
        samples.append((sample, population))
        if force_audit:
            forces.append((observed, population))
        seeds.extend({**row, "particle_id": row["particle_id"] + offset}
                     for row in read_rng_observations(observed["collision_rng"]))
        audits.append(dict(index=index, observation=fact["hs1_observation"]))
        log_parts.append(f"BATCH_LOG index={batch['index']} offset={offset}\n"+log_text)
    ids = validate_rebased_rng_rows(seeds, c, original_ids)
    validate_worker_hs1_audits((read_hs1_observation(audit["observation"]) for audit in audits), c)
    (run/"logs/flight.log").write_text("\n".join(log_parts),encoding="utf-8")
    result=dict(schema_version=1,role="ion_processor_batch_merge",particle_count=len(ids),batch_count=len(plan["batches"]),
                all_ids_closed=True,hs1_observations=audits,rng_policy=c["numerics"]["collision_rng_policy"])
    write_json_atomic(run/"results/batch_input_validation_receipt.json",
           {**{key: value for key, value in result.items() if key != "hs1_observations"},
            "role": "ion_processor_batch_input_validation", "status": "validated_before_sample_merge"})
    # Stage all typed tables before announcing the completed population.
    with tempfile.TemporaryDirectory(prefix=".ip-observations-", dir=sample_target.parent) as directory:
        pending = Path(directory)
        staged = pending / sample_target.name
        sample_record = publish_sampled_trajectory(staged, samples)
        result.update(schema_version=2, sampled_trajectory=dict(sample_record, path=str(sample_target)))
        rng_target = sample_target.parent / RNG_NAME
        rng_staged = pending / RNG_NAME
        publish_rng_observations(rng_staged, seeds)
        result["collision_rng"] = dict(file_record(rng_staged, "required_evidence"), format=RNG_FORMAT,
                                       path=str(rng_target))
        outputs = [(staged, sample_target), (rng_staged, rng_target)]
        if force_audit:
            result["force_observations"] = {}
            for table, record in publish_batch_force_pair(pending, forces).items():
                stem, _, _ = TABLES[table]
                target = sample_target.parent / (stem + ".parquet")
                outputs.append((Path(record["path"]), target))
                result["force_observations"][table] = {**record, "path": str(target)}
        merge_receipt = run / "results/batch_merge_receipt.json"
        if any(path.exists() for _, path in outputs) or merge_receipt.exists():
            raise FileExistsError("IP aggregate observation was already published")
        published = []
        try:
            for source, target in outputs:
                publish_new_file(source, target)
                published.append(target)
            write_json_atomic(event_input, dict(schema_version=1, role="ion_processor_population_event_input",
                                                run=str(run), resolved_model=model_record, batches=events))
            write_json_atomic(merge_receipt, result)
        except BaseException:
            if event_input.exists():
                event_input.unlink()
            for path in reversed(published):
                path.unlink()
            raise
    return result


def checkpoint_sampled_worker(*, native_work: Path, attempt_work: Path, run: Path, batch: dict, process: dict,
                              registered: dict, stdout: Path, original_ids: Sequence[int] | None = None,
                              force_audit: bool = False) -> dict:
    """Consume only a completed worker fact from the existing scheduler callback.

    The private caller owns the registered launch and checks descendant/drain
    policy. This is not a request API accepting user-authored process facts.
    The active lease stays with the enclosing wave; no release is inferred here.
    """
    from msplatform.io.ip_sample_table import FORMAT, native_sample_rows, publish_samples
    from msplatform.io.ip_native_events import FORMAT as EVENT_FORMAT, publish_native_events
    from msplatform.io.ip_force_observations import (
        TABLES, decode_owned_force_batch, format_id, publish_force_observations,
    )
    from msplatform.io.manifest_records import file_record, guarded_input_records

    if type(force_audit) is not bool:
        raise ValueError("IP worker force-audit admission must be boolean")
    if (type(process.get("exit_code")) is not int or process["exit_code"] != 0
            or process.get("completed") is not True or process.get("pressure_terminated") is not False
            or set(registered) != {"root_process_id", "root_process_started_at_utc_ticks"}
            or any(type(value) is not int or value <= 0 or process.get(key) != value
                   for key, value in registered.items())):
        raise ValueError("IP sample checkpoint requires its registered naturally stopped zero-exit worker")
    index, count, offset = (batch[k] for k in ("index", "count", "simion_particle_id_offset"))
    if (any(type(value) is not int for value in (index, count, offset))
            or index < 1 or count < 1 or offset < 0
            or batch.get("particle_id_min") != offset + 1 or batch.get("particle_id_max") != offset + count):
        raise ValueError("IP sample checkpoint batch identity differs from its frozen partition")

    root, run = native_work.resolve(strict=True), run.resolve(strict=True)
    batch_work = root / f"ip_batch_{index:04d}"
    wire = attempt_work / "samples.csv"
    event_wire = attempt_work / "events.csv"
    rng_wire, hs1_wire = (attempt_work / name for name in (RNG_WIRE, HS1_WIRE))
    if (root.is_relative_to(run) or run.is_relative_to(root)
            or attempt_work.parent != batch_work
            or re.fullmatch(r"attempt-[0-9a-f]{32}", attempt_work.name) is None
            or any(path.resolve(strict=True) != path for path in (wire, event_wire, rng_wire, hs1_wire))):
        raise ValueError("IP observation wires must remain in their registered private batch attempt")
    expected_log = run / "logs" / f"flight_batch_{index:04d}.log"
    if stdout.resolve(strict=True) != expected_log or expected_log.resolve(strict=True) != expected_log:
        raise ValueError("IP sample checkpoint stdout differs from its launch")
    # Admission is the private receipt, not the existence of an output table.
    # No per-worker artifact appears under the run's public results.
    owner = batch_work / "checkpoint"
    if owner.resolve() != owner:
        raise ValueError("IP sample checkpoint cannot leave its own private batch work")
    target = owner / f"native_batch_samples_{index:04d}.parquet"
    event_target = owner / f"native_batch_events_{index:04d}.parquet"
    rng_target = owner / "collision" / RNG_NAME
    if rng_target.parent.resolve() != rng_target.parent:
        raise ValueError("IP RNG checkpoint cannot leave its own private batch work")
    receipt = owner / f"native_batch_completion_{index:04d}.json"
    expected_ids = None if original_ids is None else tuple(
        original_ids[batch["particle_id_min"] - 1:batch["particle_id_max"]]
    )
    if expected_ids is not None and len(expected_ids) != count:
        raise ValueError("IP sample checkpoint original cohort differs from its frozen partition")
    force_targets = {key: owner / "force" / (description[0] + ".parquet") for key, description in TABLES.items()} if force_audit else {}
    if any(path.exists() for path in (target, event_target, rng_target, receipt, *force_targets.values())):
        raise FileExistsError("IP worker observation checkpoint already exists")
    if force_targets and (owner / "force").resolve() != owner / "force":
        raise ValueError("IP force checkpoint must remain in its private worker directory")
    force_wires = {}
    for key in force_targets:
        path = attempt_work / (TABLES[key][0] + ".csv")
        if path.resolve(strict=True) != path:
            raise ValueError("IP force wire must remain in its registered private batch attempt")
        force_wires[key] = file_record(path, "required_evidence")
    log_record = file_record(expected_log, "required_evidence")
    wire_record = file_record(wire)
    event_wire_record = file_record(event_wire)
    owner.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ip-observation-pair-", dir=owner) as pending:
        sample_staged = Path(pending) / target.name
        event_staged = Path(pending) / event_target.name
        rng_staged = Path(pending) / RNG_NAME
        config = _read(run / "inputs/resolved_model.json")
        hs1 = decode_owned_hs1_wire(file_record(hs1_wire))
        validate_worker_hs1_audits([read_hs1_observation(hs1)], config)
        local = tuple(range(1, count + 1)) if expected_ids is None else expected_ids
        glob = tuple(x + offset for x in local) if expected_ids is None else expected_ids
        measured_rng = list(decode_owned_rng_wire(file_record(rng_wire)))
        if ([(r["particle_id"], r["global_particle_id"]) for r in measured_rng] != list(zip(local, glob, strict=True))
                or any(r["seed"] != config["numerics"]["seed"] + r["global_particle_id"] - 1 for r in measured_rng)):
            raise ValueError("IP worker RNG observations differ from its frozen cohort or seed")
        publish_rng_observations(rng_staged, measured_rng)
        with guarded_input_records((wire_record, event_wire_record, log_record),
                                   output_paths=(target, event_target, receipt, sample_staged, event_staged)):
            lines = expected_log.read_text(encoding="utf-8-sig").splitlines()
            if "ION_PROCESSOR_END" not in lines or require_one_fly_completion(lines).splats != count:
                raise ValueError("IP observation checkpoint Fly completion differs from frozen particle count")
            opts = dict(count=count, offset=offset) if expected_ids is None else dict(original_ids=expected_ids)
            publish_samples(sample_staged, native_sample_rows(wire, **opts))
            publish_native_events(event_staged, _closed_ip_worker_events(event_wire, batch=batch,
                                                                        originals=expected_ids))
        force_staged = {}
        force_records = {}
        for key, destination in force_targets.items():
            staged = Path(pending) / "force" / destination.name
            local_ids = range(1, count + 1) if expected_ids is None else expected_ids
            rows = decode_owned_force_batch(key, force_wires[key], local_ids=local_ids,
                                           offset=offset if expected_ids is None else 0)
            publish_force_observations(key, staged, rows)
            force_staged[key] = staged
            force_records[key] = dict(file_record(staged, "required_evidence"), format=format_id(key),
                                      path=str(destination))
        sample = dict(file_record(sample_staged, "dense_trajectory"), format=FORMAT, path=str(target))
        events = dict(file_record(event_staged, "required_evidence"), format=EVENT_FORMAT, path=str(event_target))
        rng = dict(file_record(rng_staged, "required_evidence"), format=RNG_FORMAT, path=str(rng_target))
        value = dict(schema_version=4, role="ion_processor_native_batch_completion", batch=dict(batch),
                     process_name=f"ion_processor_batch_{index:04d}", completed=True, exit_code=0,
                     **registered, stdout=log_record, sampled_trajectory=sample,
                     native_events=events, collision_rng=rng, hs1_observation=hs1)
        if force_records:
            value["force_observations"] = force_records
        published = []
        try:
            paired = [(sample_staged, target), (event_staged, event_target), (rng_staged, rng_target)]
            paired.extend((force_staged[key], destination) for key, destination in force_targets.items())
            for staged, selected in paired:
                selected.parent.mkdir(parents=True, exist_ok=True)
                publish_new_file(staged, selected)
                published.append(selected)
            write_json_atomic(receipt, value)
        except BaseException:
            for selected in reversed(published):
                selected.unlink()
            raise
    return value



def _closed_ip_worker_events(wire: Path, *, batch: dict, originals: Sequence[int] | None):
    from msplatform.analysis.ip_batch_observations import closed_worker_event_rows
    from msplatform.io.ip_native_events import decode_private_event_wire

    count, offset = batch["count"], batch["simion_particle_id_offset"]
    admitted = range(offset + 1, offset + count + 1) if originals is None else originals
    rows = decode_private_event_wire(wire, count=count, offset=offset if originals is None else 0,
                                     original_ids=originals)
    return closed_worker_event_rows(rows, admitted)


def publish_sampled_trajectory(target: Path, batches):
    """Prepare the aggregate after the caller selects stopped, bound batches.

    `batches` is the frozen plan order of (typed FileRecord, global ID cohort).
    The caller must take each record from its accepted current or reused
    checkpoint and hold its existing terminal/Store guard. No source path is
    rediscovered; no native wire or historical recovery ZIP is modified.
    """
    from msplatform.io.ip_sample_table import FORMAT, publish_samples, read_samples

    selected = []
    used = set()
    for record, population in batches:
        population = set(population)
        if not population or used & population or any(type(i) is not int or i <= 0 for i in population):
            raise ValueError("IP sample batches must have disjoint nonempty admitted populations")
        if record.get("format") != FORMAT:
            raise ValueError("IP batch sample format is missing or differs")
        used.update(population)
        selected.append((dict(record), population))
    if not selected:
        raise ValueError("IP sample batch inventory is empty")

    target = target.resolve()
    if target.exists():
        raise FileExistsError("IP sampled trajectory aggregate already exists")

    def rows():
        for record, population in selected:
            for row in read_samples(record):
                if row["particle_id"] not in population:
                    raise ValueError("IP sample is outside its admitted batch population")
                yield row

    # The caller supplies a pending path, not a new Store publication scope.
    with guarded_input_records([record for record, _ in selected], output_paths=[target]):
        publish_samples(target, rows())
    return dict(file_record(target, "dense_trajectory"), format=FORMAT)


def publish_batch_force_pair(pending: Path, batches) -> dict[str, dict]:
    """Stream two typed scientific tables from admitted stopped worker records.

    The caller holds each worker's provenance and publishes the pair only as
    part of the existing aggregate receipt. Batches follow frozen plan order
    and carry global IDs already assigned by the checkpoint owner.
    """
    from msplatform.io.ip_force_observations import (
        TABLES, format_id, publish_force_observations, read_bound_force_observations,
    )

    selected = []
    used = set()
    for observations, population in batches:
        population = set(population)
        if not population or used & population or any(type(i) is not int or i <= 0 for i in population):
            raise ValueError("IP force batches must have disjoint nonempty admitted populations")
        if any("force_" + table not in observations for table in TABLES):
            raise ValueError("IP force batch is missing its declared typed pair")
        used.update(population)
        selected.append((observations, population))
    if not selected:
        raise ValueError("IP force batch inventory is empty")

    targets = {table: pending / (stem + ".parquet") for table, (stem, _, _) in TABLES.items()}
    for target in targets.values():
        if target.exists():
            raise FileExistsError("IP raw force aggregate already exists")

    def rows(table):
        for observations, population in selected:
            for row in read_bound_force_observations(table, observations["force_" + table]):
                if row["particle_id"] not in population:
                    raise ValueError("IP force observation is outside its admitted batch population")
                yield row

    evidence = [observations["force_" + table] for observations, _ in selected for table in TABLES]
    written = {}
    published = []
    try:
        with guarded_input_records(evidence, output_paths=tuple(targets.values())):
            for table, target in targets.items():
                publish_force_observations(table, target, rows(table))
                published.append(target)
                written[table] = dict(file_record(target, "required_evidence"), format=format_id(table))
    except BaseException:
        for target in reversed(published):
            target.unlink()
        raise
    return written


def preserve_incomplete_sample_batches(run: Path, native_work: Path) -> tuple[Path, ...]:
    """Publish only naturally closed checkpoints of a stopped incomplete owner.

    The caller already verified the managed process and its host/drain receipt.
    Whole-population runs need only their canonical aggregate and never enter.
    """
    import shutil

    ip_continuation.require_resumable_ip_flight(run)
    plan_path = run / "results/simion_execution_batch_plan.json"
    if not plan_path.is_file():
        return ()
    published = []
    work, run = native_work.resolve(strict=True), run.resolve(strict=True)
    if work.is_relative_to(run) or run.is_relative_to(work):
        raise ValueError("IP incomplete samples require separate same-Store private work")
    for batch in _read(plan_path)["batches"]:
        index = batch["index"]
        checkpoint = work / f"ip_batch_{index:04d}" / "checkpoint"
        name = f"native_batch_completion_{index:04d}.json"
        source = checkpoint / name
        if not source.exists():
            continue  # An unclosed worker never publishes recovery evidence.
        if source.resolve(strict=True) != source:
            raise ValueError("IP incomplete batch receipt escapes its private work")
        receipt = _read(source)
        observations = ip_batch_evidence.typed_ip_batch_observations(
            run, batch, receipt, ip_batch_evidence.private_ip_batch_bound_records(receipt),
            private_checkpoint=checkpoint,
        )
        receipt_record = file_record(source, "required_evidence")
        result_dir = run / "results"
        keys = tuple(key for key in observations if key != "stdout")
        targets = {
            key: (result_dir / f"native_batch_force_{index:04d}" if key.startswith("force_")
                  else result_dir / f"native_batch_collision_{index:04d}" if key == "collision_rng"
                  else result_dir) / Path(observations[key]["path"]).name for key in keys
        }
        completion = result_dir / name
        if any(path.exists() for path in (*targets.values(), completion)):
            raise FileExistsError("IP stopped batch recovery was already published")
        with tempfile.TemporaryDirectory(prefix=".ip-failed-observation-", dir=result_dir) as pending:
            stage = {key: Path(pending) / targets[key].name for key in keys}
            with guarded_input_records((*observations.values(), receipt_record),
                                       output_paths=(*targets.values(), completion, *stage.values())):
                for key in keys:
                    record = observations[key]
                    shutil.copyfile(Path(record["path"]), stage[key])
                    verify_record("IP incomplete batch copied " + key, {**record, "path": str(stage[key])})
                    published_record = {**record, "path": str(targets[key])}
                    if key.startswith("force_"):
                        receipt["force_observations"][key.removeprefix("force_")] = published_record
                    else:
                        receipt[key] = published_record
            local = []
            try:
                for key in keys:
                    targets[key].parent.mkdir(exist_ok=True)
                    publish_new_file(stage[key], targets[key])
                    local.append(targets[key])
                write_json_atomic(completion, receipt)
            except BaseException:
                for path in reversed(local):
                    path.unlink()
                raise
        published.extend((*targets.values(), completion))
    return tuple(published)


def main(argv: Sequence[str] | None = None) -> None:
    """Private measured-worker merge, without flight or resource admission."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--batch-plan", required=True, type=Path)
    parser.add_argument("--native-work", type=Path)
    parser.add_argument("--checkpoint-attempt", type=Path)
    parser.add_argument("--worker-fact")
    args = parser.parse_args(argv)
    if args.checkpoint_attempt is not None or args.worker_fact is not None:
        if args.checkpoint_attempt is None or args.worker_fact is None or args.native_work is None:
            parser.error("IP checkpoint requires the private native work, exact launch attempt and worker fact")
        fact = json.loads(args.worker_fact)
        if set(fact) != {"batch", "process", "registered"} or fact["batch"] not in _read(args.batch_plan)["batches"]:
            raise ValueError("IP checkpoint worker differs from the frozen batch plan")
        model = _read(args.run / "inputs/resolved_model.json")
        original_ids = model["injected_source"]["particle_ids"] if "injected_source" in model else None
        stdout = args.run / "logs" / f"flight_batch_{fact['batch']['index']:04d}.log"
        result = checkpoint_sampled_worker(
            native_work=args.native_work, attempt_work=args.checkpoint_attempt,
            run=args.run, stdout=stdout, original_ids=original_ids,
            force_audit="extraction_force_audit" in model, **fact,
        )
    else:
        result = merge_batches(args.run, args.batch_plan, native_work=args.native_work)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
