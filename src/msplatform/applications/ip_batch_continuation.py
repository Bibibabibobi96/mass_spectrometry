"""Select authenticated reusable IP worker units within the existing protected run.

The current Store/PS caller holds predecessor and inherited-source guards through
selection and restoration. This private operation neither launches nor owns Store.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
from typing import Sequence

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.execution.retention import verify_record
from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.results.ip_source import frozen_release_states
from msplatform.results import ip_continuation, ip_frozen_runtime
from msplatform.results.ip_continuation import continuation_ancestry, continuation_protection_paths

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def validate_continuation_science(run: Path, predecessor: Path) -> tuple[dict, dict]:
    """Verify frozen science before reusing either the population or a batch."""
    from msplatform.io.manifest_records import require_completed_terminal_publication
    manifest_path = predecessor / "run_manifest.json"
    require_completed_terminal_publication(manifest_path)
    manifest = _read(manifest_path)
    if (manifest.get("project") != "ion_processor"
            or manifest.get("mode") != "native_electrode_functional"
            or manifest.get("status") not in {"success", "failed"}
            or manifest.get("run_id") != predecessor.name):
        raise ValueError("IP predecessor must be an explicit terminal functional run")
    verify_record("predecessor run config", manifest["run_config"], base_dir=predecessor)
    records = list(manifest.get("inputs", {}).values()) + list(manifest.get("outputs", []))
    def bound(relative: str) -> Path:
        path = (predecessor / relative).resolve()
        matches = [record for record in records if record_path(record, base_dir=predecessor) == path]
        if len(matches) != 1:
            raise ValueError("IP predecessor must uniquely bind " + relative)
        verify_record("IP predecessor " + relative, matches[0], base_dir=predecessor)
        return path
    prior = _read(bound("inputs/resolved_model.json"))
    current = _read(run / "inputs/resolved_model.json")
    for key in ("baseline", "numerics", "source", "native_operating_point", "native_projection", "native_timing", "coordinate_transform"):
        if prior.get(key) != current.get(key):
            raise ValueError("IP predecessor scientific identity differs: " + key)
    if "injected_source" in prior:
        bound("inputs/injected_states.csv")
    if frozen_release_states(predecessor, prior) != frozen_release_states(run, current):
        raise ValueError("IP predecessor frozen particle states differ")
    for name in ("processor.gem", "runtime.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua", "processor.fly2", "source_states.lua"):
        previous = bound("simion/" + name)
        if file_sha256(previous) != file_sha256(run / "simion" / name):
            raise ValueError("IP predecessor native input differs: " + name)
    old_profile = ip_frozen_runtime.read_frozen_runtime_profile(predecessor, allow_legacy=True)
    new_profile = ip_frozen_runtime.read_frozen_runtime_profile(run)
    if old_profile["retain_batch_trajectories"] != new_profile["retain_batch_trajectories"]:
        raise ValueError("IP predecessor trajectory output policy differs")
    return manifest, current


def prepare_partial_batch_replay(run: Path, predecessor: Path) -> dict:
    """Plan complete native workers from an explicit failed predecessor."""
    from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan

    run, predecessor = run.resolve(), predecessor.resolve(strict=True)
    if run == predecessor:
        raise ValueError("continuation requires a distinct run")
    ancestry = continuation_ancestry(predecessor)
    if len(ancestry) != 1:
        raise ValueError("partial batches must belong to the immediate predecessor")
    manifest, current = validate_continuation_science(run, predecessor)
    records = {record_path(record, base_dir=predecessor): record
               for record in [manifest["run_config"], *manifest["inputs"].values(), *manifest["outputs"]]}
    def small(relative: str) -> Path | None:
        path = (predecessor / relative).resolve()
        record = records.get(path)
        if record is None or not path.is_file():
            return None
        verify_record("IP partial " + relative, record, base_dir=predecessor)
        return path

    batch_path = small("results/simion_execution_batch_plan.json")
    if batch_path is None:
        raise ValueError("IP predecessor lacks its bound batch plan")
    batches = _read(batch_path)
    if batches.get("particle_count") != current["source"]["particle_count"]:
        raise ValueError("IP predecessor batch population differs")
    field_sample = ip_continuation.native_field_sample_path(predecessor).resolve()
    field_record = records.get(field_sample)
    if field_record is not None:
        verify_record("IP predecessor field samples", field_record, base_dir=predecessor)
    if field_record is None:
        raise ValueError("IP predecessor lacks bound native field samples for analysis")
    prior_plan_path = small("inputs/partial_batch_replay/simion_whole_unit_replay_plan.json")
    prior_batch_path = small("inputs/partial_batch_replay/batch_plan.json")
    inherited = {}
    if prior_plan_path is not None:
        if prior_batch_path is None or _read(prior_batch_path) != batches:
            raise ValueError("IP inherited batch partition differs")
        prior_plan = _read(prior_plan_path)
        previous = manifest.get("inputs", {}).get("partial_predecessor_manifest")
        if (not previous or record_path(previous, base_dir=predecessor) != Path(prior_plan["predecessor"]["run_dir"]).resolve()/"run_manifest.json"
                or str(previous.get("sha256", "")).upper() != str(prior_plan["predecessor"]["manifest_sha256"]).upper()):
            raise ValueError("IP inherited replay plan lacks predecessor binding")
        verify_record("IP inherited replay predecessor", previous, base_dir=predecessor)
        inherited = {item["key"]: item for item in prior_plan["units"] if item["action"] == "reuse"}
    expected_first = 1
    units = []
    for batch in batches.get("batches", []):
        index, first, last, count = (batch[k] for k in ("index", "particle_id_min", "particle_id_max", "count"))
        if (type(index) is not int or index != len(units) + 1 or first != expected_first
                or count != last-first+1 or batch["simion_particle_id_offset"] != first-1):
            raise ValueError("IP predecessor batch partition differs")
        expected_first = last+1
        prefix = f"simion_batch_{index:04d}"
        receipt = small(f"results/native_batch_completion_{index:04d}.json")
        input_receipt = small(f"{prefix}/batch_input.json")
        log = small(f"logs/flight_batch_{index:04d}.log")
        complete = False
        if receipt and input_receipt and log:
            fact, worker = _read(receipt), _read(input_receipt)
            text = log.read_text(encoding="utf-8-sig")
            if (fact.get("role") == "ion_processor_native_batch_completion" and fact.get("completed") is True
                    and fact.get("exit_code") == 0 and fact.get("batch") == batch and worker.get("batch") == batch
                    and "ION_PROCESSOR_END" in text):
                try:
                    complete = require_one_fly_completion(text.splitlines()).splats == count
                except ValueError:
                    complete = False
        paths = [Path(f"results/native_batch_completion_{index:04d}.json"), Path(f"{prefix}/batch_input.json"),
                 Path(f"logs/flight_batch_{index:04d}.log"), Path(f"{prefix}/collision_rng_seeds.csv"),
                 Path(f"{prefix}/hs1_bound_parameters.csv")]
        archive_prefix = f"results/merged_worker_csv_batch_{index:04d}"
        archive_plan = small(archive_prefix + "_archive_plan.json")
        archive_receipt = small(archive_prefix + "_archive_receipt.json")
        if archive_plan and archive_receipt:
            archived, removal = _read(archive_plan), _read(archive_receipt)
            archive = predecessor / (archive_prefix + ".zip")
            expected = [f"{prefix}/{name}" for name in ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv")]
            if (archived.get("role") != "ion_processor_worker_csv_archive_plan" or archived.get("status") != "verified"
                    or [item.get("path") for item in archived.get("source_files", [])] != expected
                    or removal.get("role") != "ion_processor_worker_csv_archive_receipt" or removal.get("status") != "complete"
                    or removal.get("plan_sha256") != file_sha256(archive_plan)
                    or removal.get("removed_files") != expected
                    or archived.get("archive", {}).get("path") != archive.relative_to(predecessor).as_posix()):
                raise ValueError("IP worker archive evidence differs")
            paths.extend([Path(archive_prefix + ".zip"), Path(archive_prefix + "_archive_plan.json"), Path(archive_prefix + "_archive_receipt.json")])
        else:
            paths.extend(Path(f"{prefix}/{name}") for name in ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv"))
        complete = complete and all((predecessor/path).resolve() in records and (predecessor/path).is_file() for path in paths)
        units.append(WholeUnitReplayUnit(f"batch_{index:04d}", tuple(paths), complete))
    if not units or expected_first != batches["particle_count"]+1:
        raise ValueError("IP predecessor batch partition does not close")
    plan = build_whole_unit_replay_plan(predecessor_run_dir=predecessor, output_dir=run/"inputs/partial_batch_replay", units=units)
    protected = set(continuation_protection_paths(predecessor)) if inherited else set()
    with tempfile.TemporaryDirectory(prefix="ip_continuation_plan_") as temporary:
        for item in plan["units"]:
            previous = inherited.get(item["key"])
            if item["action"] != "replay" or previous is None:
                continue
            source = ip_continuation.reusable_batch_source(previous)
            if source not in protected:
                raise ValueError("IP inherited batch source is outside protected ancestry")
            checked = build_whole_unit_replay_plan(predecessor_run_dir=source, output_dir=Path(temporary),
                units=[WholeUnitReplayUnit(item["key"], tuple(Path(row["path"]) for row in previous["terminal_outputs"]), True)])
            if checked["reusable_unit_count"] != 1 or checked["units"][0]["terminal_outputs"] != previous["terminal_outputs"]:
                raise ValueError("IP inherited batch identity differs")
            item.update(checked["units"][0])
    plan["reusable_unit_count"] = sum(item["action"] == "reuse" for item in plan["units"])
    plan["replay_unit_count"] = sum(item["action"] == "replay" for item in plan["units"])
    _write(run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json", plan)
    _write(run/"inputs/partial_batch_replay/batch_plan.json", batches)
    field_record = dict(field_record); field_record["path"] = str(field_sample)
    _write(run/"inputs/partial_batch_replay/field_source.json", field_record)
    current["native_field"] = _read(predecessor/"inputs/resolved_model.json")["native_field"]
    _write(run/"inputs/resolved_model.json", current)
    config = _read(run/"run_config.json")
    config.setdefault("inputs", {}).update(partial_predecessor_manifest=str(predecessor/"run_manifest.json"),
        partial_batch_replay_plan=str(run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json"),
        partial_batch_plan=str(run/"inputs/partial_batch_replay/batch_plan.json"),
        partial_field_source=str(run/"inputs/partial_batch_replay/field_source.json"),
        partial_field_samples=str(field_sample))
    config.setdefault("parameters", {})["continuation_predecessor"] = str(predecessor)
    _write(run/"run_config.json", config)
    return plan


def main(argv: Sequence[str] | None = None) -> None:
    """Private selection of whole reusable workers; no partial numerical restart."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--baseline-run", required=True, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(prepare_partial_batch_replay(args.run, args.baseline_run)))


if __name__ == "__main__":
    main()
