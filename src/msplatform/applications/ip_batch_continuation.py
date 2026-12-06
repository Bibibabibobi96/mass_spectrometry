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
from msplatform.inputs.ip_native_inputs import require_independent_ip_release
from msplatform.results.ip_source import frozen_release_states
from msplatform.applications import ip_batch_evidence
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
    bound(ip_continuation.IP_FLIGHT_COMPLETION)
    ip_continuation.require_resumable_ip_flight(predecessor)
    prior = _read(bound("inputs/resolved_model.json"))
    current = _read(run / "inputs/resolved_model.json")
    require_independent_ip_release(prior)
    require_independent_ip_release(current)
    for key in ("baseline", "numerics", "source", "native_operating_point", "native_projection", "native_timing", "coordinate_transform"):
        if prior.get(key) != current.get(key):
            raise ValueError("IP predecessor scientific identity differs: " + key)
    if frozen_release_states(predecessor, prior) != frozen_release_states(run, current):
        raise ValueError("IP predecessor frozen particle states differ")
    for name in ("processor.gem", "runtime.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua", "processor.fly2", "source_states.lua"):
        previous = bound("simion/" + name)
        if file_sha256(previous) != file_sha256(run / "simion" / name):
            raise ValueError("IP predecessor native input differs: " + name)
    profile_path = predecessor.resolve() / ip_frozen_runtime.RUNTIME_PROFILE_PATH
    if profile_path.resolve() != profile_path:
        raise ValueError("IP predecessor runtime profile is not at its canonical path")
    bound(ip_frozen_runtime.RUNTIME_PROFILE_PATH)
    old_profile = ip_frozen_runtime.read_frozen_runtime_profile(predecessor)
    new_profile = ip_frozen_runtime.read_frozen_runtime_profile(run)
    if old_profile["retain_batch_trajectories"] != new_profile["retain_batch_trajectories"]:
        raise ValueError("IP predecessor trajectory output policy differs")
    return manifest, current


FIELD_SOURCE = Path("inputs/partial_batch_replay/field_source.json")
_FIELD_SOURCE_ROLE = "ip_reused_field_observation_source"
_FIELD_SCIENCE = ("baseline", "numerics", "native_operating_point", "native_projection",
                  "native_timing", "coordinate_transform", "field_diagnostics")
_FIELD_PROGRAMS = ("processor.gem", "probe_native_field.lua", "native_run_path.lua",
                   "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua")


def select_reused_field_observations(run: Path, predecessor: Path, manifest: dict, current: dict) -> dict:
    """Select previously observed fields when no new native batch will start."""
    from contextlib import ExitStack
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.results.ip_field_diagnostics import open_published_native_field_observations

    prior_manifest = file_record(predecessor / "run_manifest.json", "required_evidence")
    with ExitStack() as held:
        held.enter_context(guarded_input_records([prior_manifest]))
        if _read(predecessor / "run_manifest.json") != manifest:
            raise ValueError("IP field observation predecessor changed during selection")
        records = dict(enumerate([*manifest["inputs"].values(), *manifest["outputs"]]))
        inherited = manifest["inputs"].get("partial_field_source")
        plan_ref = manifest["inputs"].get("partial_batch_replay_plan")
        if plan_ref is not None:
            plan_path = record_path(plan_ref, base_dir=predecessor)
            if plan_path != predecessor / "inputs/partial_batch_replay/simion_whole_unit_replay_plan.json":
                raise ValueError("IP field observation predecessor plan is not its declared plan")
            verify_record("IP predecessor replay plan", plan_ref, base_dir=predecessor)
            old_replay_count = _read(plan_path).get("replay_unit_count")
            if type(old_replay_count) is not int or old_replay_count < 0 or (old_replay_count == 0) != bool(inherited):
                raise ValueError("IP inherited field observation selection differs from the predecessor replay plan")
        elif inherited is not None:
            raise ValueError("IP inherited field observation selection lacks a predecessor replay plan")
        if inherited is None:
            selection, source_records, _, _ = held.enter_context(open_published_native_field_observations(prior_manifest))
        else:
            link_path = predecessor / FIELD_SOURCE
            record = ip_continuation.require_bound_input(records, predecessor, link_path)
            if record_path(inherited, base_dir=predecessor) != link_path:
                raise ValueError("IP predecessor field observation selection path differs")
            held.enter_context(guarded_input_records([dict(record, path=str(link_path))]))
            link = _read(link_path)
            if (set(link) != {"schema_version", "role", "owner_manifest", "receipt", "resolved_model"}
                    or type(link["schema_version"]) is not int or link["schema_version"] != 1
                    or link["role"] != _FIELD_SOURCE_ROLE):
                raise ValueError("IP predecessor requires its current typed field observation selection")
            owner_path = Path(link["owner_manifest"]["path"])
            allowed = continuation_protection_paths(predecessor)
            if owner_path.parent == predecessor or owner_path.parent not in allowed:
                raise ValueError("IP inherited field observation owner is outside protected ancestry")
            selection, source_records, _, _ = held.enter_context(open_published_native_field_observations(
                link["owner_manifest"], observation_receipt=link["receipt"], resolved_model=link["resolved_model"]))
        model = _read(Path(selection["resolved_model"]["path"]))
        for key in _FIELD_SCIENCE:
            if (model.get(key) != current.get(key)
                    or (key != "coordinate_transform" and (key not in model or key not in current))):
                raise ValueError("IP inherited field observation scientific identity differs: " + key)
        owner = Path(selection["owner_manifest"]["path"]).parent
        for name in _FIELD_PROGRAMS:
            source = owner / "simion" / name
            admitted = ip_continuation.require_bound_input(source_records, owner, source)
            current_path = run / "simion" / name
            if (current_path.resolve(strict=True) != current_path
                    or file_sha256(current_path).upper() != admitted["sha256"].upper()):
                raise ValueError("IP inherited field observation native input differs: " + name)
    return dict(schema_version=1, role=_FIELD_SOURCE_ROLE, **selection)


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
    manifest_records = [manifest["run_config"], *manifest["inputs"].values(), *manifest["outputs"]]
    records = {record_path(record, base_dir=predecessor): record for record in manifest_records}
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
        paths = [Path(f"results/native_batch_completion_{index:04d}.json"), Path(f"{prefix}/batch_input.json"),
                 Path(f"logs/flight_batch_{index:04d}.log")]
        complete = False
        if receipt is not None:
            fact = _read(receipt)
            if type(fact.get("schema_version")) is int and fact["schema_version"] == 4:
                if input_receipt is None or log is None or _read(input_receipt).get("batch") != batch:
                    raise ValueError("IP typed predecessor lacks frozen worker inputs or stdout")
                observations = ip_batch_evidence.typed_ip_batch_observations(predecessor, batch, fact, manifest_records)
                paths.extend(Path(value["path"]).relative_to(predecessor)
                             for key, value in observations.items() if key != "stdout")
                complete = all((predecessor/path).resolve() in records and (predecessor/path).is_file()
                               for path in paths)
            elif type(fact.get("schema_version")) is not int or fact["schema_version"] not in (1, 2, 3):
                raise ValueError("IP predecessor worker completion format differs")
            # An earlier worker has no canonical observation pair and must replay.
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
            selected = ip_continuation.selected_ip_replay_records(source, previous)
            index = int(item["key"].removeprefix("batch_"))
            receipt = source / "results" / f"native_batch_completion_{index:04d}.json"
            if receipt not in selected:
                raise ValueError("IP inherited batch lacks a selected completion receipt")
            verify_record("IP inherited batch completion", selected[receipt], base_dir=source)
            fact = _read(receipt)
            if type(fact.get("schema_version")) is int and fact["schema_version"] in (1, 2, 3):
                continue  # An earlier worker did not capture the required observation pair.
            ip_batch_evidence.typed_ip_batch_observations(source, batches["batches"][index-1],
                                                         fact, selected.values())
            checked = build_whole_unit_replay_plan(predecessor_run_dir=source, output_dir=Path(temporary),
                units=[WholeUnitReplayUnit(item["key"], tuple(Path(row["path"]) for row in previous["terminal_outputs"]), True)])
            if checked["reusable_unit_count"] != 1 or checked["units"][0]["terminal_outputs"] != previous["terminal_outputs"]:
                raise ValueError("IP inherited batch identity differs")
            item.update(checked["units"][0])
    plan["reusable_unit_count"] = sum(item["action"] == "reuse" for item in plan["units"])
    plan["replay_unit_count"] = sum(item["action"] == "replay" for item in plan["units"])
    field_source = (select_reused_field_observations(run, predecessor, manifest, current)
                    if plan["replay_unit_count"] == 0 and "field_diagnostics" in current else None)
    _write(run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json", plan)
    _write(run/"inputs/partial_batch_replay/batch_plan.json", batches)
    if field_source is not None:
        _write(run / FIELD_SOURCE, field_source)
    current["native_field"] = _read(predecessor/"inputs/resolved_model.json")["native_field"]
    _write(run/"inputs/resolved_model.json", current)
    config = _read(run/"run_config.json")
    config.setdefault("inputs", {}).update(partial_predecessor_manifest=str(predecessor/"run_manifest.json"),
        partial_batch_replay_plan=str(run/"inputs/partial_batch_replay/simion_whole_unit_replay_plan.json"),
        partial_batch_plan=str(run/"inputs/partial_batch_replay/batch_plan.json"))
    if field_source is not None:
        config["inputs"]["partial_field_source"] = str(run / FIELD_SOURCE)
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
