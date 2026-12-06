"""Read IP continuation ancestry, protection paths and native data selection."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.io.manifest_records import require_completed_terminal_publication


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _is_complete_population_plan(plan: dict) -> bool:
    """Recognize the one already-declared whole-population reuse unit."""
    if not isinstance(plan, dict):
        return False
    units = plan.get("units")
    return (plan.get("role") == "simion_whole_unit_replay_plan" and plan.get("status") == "ready"
            and type(plan.get("reusable_unit_count")) is int and plan["reusable_unit_count"] == 1
            and type(plan.get("replay_unit_count")) is int and plan["replay_unit_count"] == 0
            and isinstance(units, list) and len(units) == 1 and isinstance(units[0], dict)
            and units[0].get("key") == "complete_population" and units[0].get("action") == "reuse")


def continuation_ancestry(predecessor: Path, *, historical: bool = False) -> list[Path]:
    """Validate and return the explicit predecessor and its bound data ancestors."""
    if type(historical) is not bool:
        raise ValueError("historical selection must be explicit")
    project = "dual_pressure_rectilinear_ion_processor" if historical else "ion_processor"
    chain = []
    origins = []
    current = predecessor.resolve(strict=True)
    while True:
        if current in chain:
            raise ValueError("continuation ancestry contains a cycle")
        chain.append(current)
        manifest_path = current / "run_manifest.json"
        require_completed_terminal_publication(manifest_path)
        manifest = _read(manifest_path)
        if (type(manifest.get("schema_version")) is not int
                or manifest.get("schema_version") not in (1, 2)
                or manifest.get("role") != "simulation_run_manifest"
                or manifest.get("project") != project
                or manifest.get("mode") != "native_electrode_functional"
                or manifest.get("run_id") != current.name
                or manifest.get("status") not in {"success", "failed"}):
            raise ValueError("continuation ancestry identity differs")
        plan_record = manifest.get("inputs", {}).get("continuation_plan")
        if not plan_record:
            if any(origin != current for origin in origins):
                raise ValueError("continuation ancestry has inconsistent data origins")
            return chain
        verify_record("continuation ancestry plan", plan_record, base_dir=current)
        plan = _read(record_path(plan_record, base_dir=current))
        if not _is_complete_population_plan(plan):
            raise ValueError("continuation ancestry requires a complete population plan")
        origin = Path(plan["predecessor"]["run_dir"]).resolve(strict=True)
        records = manifest.get("inputs", {})
        bound = records.get("continuation_origin_manifest") or records.get("continuation_predecessor_manifest")
        if (not bound or record_path(bound, base_dir=current) != origin / "run_manifest.json"
                or str(bound.get("sha256", "")).upper() != str(plan["predecessor"]["manifest_sha256"]).upper()):
            raise ValueError("continuation ancestry manifest is not bound to plan")
        verify_record("continuation ancestry manifest", bound, base_dir=current)
        origins.append(origin)
        direct = records.get("continuation_predecessor_manifest")
        if not direct:
            raise ValueError("continuation direct predecessor is not bound")
        verify_record("continuation direct predecessor", direct, base_dir=current)
        direct_path = record_path(direct, base_dir=current)
        if direct_path.name != "run_manifest.json":
            raise ValueError("continuation direct predecessor manifest differs")
        current = direct_path.parent


def continuation_protection_paths(predecessor: Path, *, historical: bool = False) -> list[Path]:
    """Protect direct and partial-replay provenance, including data ancestors."""
    result: list[Path] = []
    pending = [predecessor.resolve(strict=True)]
    while pending:
        current = pending.pop()
        for source in continuation_ancestry(current, historical=historical):
            if source in result:
                continue
            result.append(source)
            manifest = _read(source / "run_manifest.json")
            record = manifest.get("inputs", {}).get("partial_predecessor_manifest")
            if record:
                verify_record("partial provenance predecessor", record, base_dir=source)
                path = record_path(record, base_dir=source)
                if path.name != "run_manifest.json":
                    raise ValueError("partial provenance predecessor manifest differs")
                if path.parent in result:
                    raise ValueError("partial provenance ancestry contains a cycle")
                pending.append(path.parent)
    return result


def native_data_directory(run: Path) -> Path:
    """Read the frozen continuation plan, or use this run's native results."""
    plan_path = run / "inputs/simion_whole_unit_replay_plan.json"
    if not plan_path.is_file():
        return run / "simion"
    plan = _read(plan_path)
    if not _is_complete_population_plan(plan):
        raise ValueError("IP continuation plan does not bind a complete population")
    outputs = plan["units"][0]["terminal_outputs"]
    matches = [Path(row["path"]) for row in outputs if Path(row["path"]).name == "events.csv"]
    if len(matches) != 1 or matches[0].parent.name != "simion":
        raise ValueError("IP continuation events reference differs")
    return matches[0].parent


def native_field_sample_path(run: Path) -> Path:
    """Use locally measured field samples, otherwise the verified predecessor record."""
    local = run/"simion/native_field_samples.csv"
    if local.is_file():
        return local
    record_pathname = run/"inputs/partial_batch_replay/field_source.json"
    if record_pathname.is_file():
        return Path(_read(record_pathname)["path"])
    plan_path = run/"inputs/simion_whole_unit_replay_plan.json"
    if plan_path.is_file():
        outputs = _read(plan_path)["units"][0]["terminal_outputs"]
        matches = [Path(item["path"]) for item in outputs if Path(item["path"]).name == "native_field_samples.csv"]
        if len(matches) != 1:
            raise ValueError("continuation field sample reference differs")
        return matches[0]
    return native_data_directory(run)/"native_field_samples.csv"


def analysis_source_record(run: Path, path: Path) -> dict:
    """Reuse the already verified continuation identity for diagnostic provenance."""
    path = path.resolve()
    field_record = run/"inputs/partial_batch_replay/field_source.json"
    if field_record.is_file():
        record = _read(field_record)
        if Path(record["path"]).resolve() == path:
            return record
    plan_path = run / "inputs/simion_whole_unit_replay_plan.json"
    if plan_path.is_file():
        outputs = _read(plan_path)["units"][0]["terminal_outputs"]
        matches = [row for row in outputs if Path(row["path"]).resolve() == path]
        if len(matches) != 1 or not path.is_file():
            raise ValueError("IP continuation diagnostic source is not bound")
        return dict(path=str(path), bytes=path.stat().st_size, sha256=matches[0]["sha256"])
    return dict(path=str(path), bytes=path.stat().st_size, sha256=file_sha256(path))


def reusable_batch_source(unit: dict) -> Path:
    inputs = [Path(item["path"]).resolve() for item in unit["terminal_outputs"]
              if Path(item["path"]).name == "batch_input.json"]
    if len(inputs) != 1 or not re.fullmatch(r"simion_batch_\d+", inputs[0].parent.name):
        raise ValueError("IP reusable batch lacks its unique source directory")
    return inputs[0].parent.parent


def read_ip_json_object(path: Path) -> dict[str, Any]:
    """Retain the original IP object decoding and failure diagnostics."""
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"IP JSON input must be an object: {path}")
    return value



def require_bound_input(records, root, target):
    """Verify one consistent consumed identity among manifest-bound inputs."""
    matches = [
        item
        for item in records.values()
        if isinstance(item, dict) and "path" in item and record_path(item, base_dir=root) == target
    ]
    identities = {(item.get("bytes"), str(item.get("sha256", "")).upper()) for item in matches}
    if not matches or len(identities) != 1:
        raise ValueError("IP replay source lacks one consistent bound input: " + str(target))
    verify_record("IP replay bound input", matches[0], base_dir=root)
    return matches[0]

IP_FLIGHT_COMPLETION = "results/native_flight_completion.json"


def ip_flight_completion(run: Path) -> dict:
    """Read the flight owner's machine observation, not a terminal presentation summary."""
    state = _read(run / IP_FLIGHT_COMPLETION)
    if (set(state) != {"schema_version", "role", "native_completed", "writers_stopped"}
            or type(state["schema_version"]) is not int or state["schema_version"] != 1
            or state["role"] != "ion_processor_flight_completion"
            or any(type(state[key]) is not bool for key in ("native_completed", "writers_stopped"))):
        raise ValueError("IP native flight completion differs")
    return state


def require_resumable_ip_flight(run: Path) -> None:
    state = ip_flight_completion(run)
    if not state["writers_stopped"]:
        raise ValueError("IP replay cannot start while native writer completion is unknown")
    if state["native_completed"]:
        raise ValueError("Complete recorded IP populations use read-only analysis, not a new native evaluation")


def _completed_ip_merge(run: Path) -> dict:
    receipt = _read(run / "results/batch_merge_receipt.json")
    if (type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 2
            or receipt.get("role") != "ion_processor_batch_merge"
            or receipt.get("all_ids_closed") is not True):
        raise ValueError("IP current analysis requires its exact v2 sampled-trajectory receipt")
    return receipt


def current_ip_sample_record(run: Path) -> dict:
    """Require the existing authoritative aggregate merge receipt, never search by suffix."""
    from msplatform.io.ip_sample_table import require_sample_record

    return require_sample_record(run, _completed_ip_merge(run).get("sampled_trajectory"))


def current_ip_collision_rng_record(run: Path) -> dict:
    """Bind the one published aggregate from its current merge receipt."""
    from msplatform.io.ip_collision_observations import RNG_FORMAT, RNG_NAME

    record = validate_file_record(_completed_ip_merge(run).get("collision_rng"), "IP aggregate collision RNG")
    target = run.resolve() / "results" / RNG_NAME
    if (record.get("format") != RNG_FORMAT or record_path(record, base_dir=run) != target
            or target.resolve(strict=True) != target):
        raise ValueError("IP aggregate collision RNG path or format differs")
    verify_record("IP aggregate collision RNG", record, base_dir=run)
    return {**record, "path": str(target)}


def current_ip_force_records(run: Path) -> dict[str, dict]:
    """Require both explicit current typed force products in the same aggregate receipt."""
    from msplatform.io.ip_force_observations import TABLES, require_force_observation_record

    force = _completed_ip_merge(run).get("force_observations")
    if not isinstance(force, dict) or set(force) != set(TABLES):
        raise ValueError("IP aggregate lacks both current force observations")
    return {table: require_force_observation_record(run, table, record) for table, record in force.items()}


IP_POPULATION_EVENT_INPUT = "population_event_input.json"


def ip_observation_work_root(run: Path, native_work: Path) -> Path:
    run = run.resolve(strict=True)
    root = native_work.resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(run) or run.is_relative_to(root):
        raise ValueError("IP population event input requires explicitly separate private work")
    return root


def open_ip_population_events(run: Path, native_work: Path):
    """Stream the batch list issued by the private merge owner, not a second result table."""
    from msplatform.io.ip_native_events import read_native_events

    run = run.resolve(strict=True)
    root = ip_observation_work_root(run, native_work)
    receipt = root / IP_POPULATION_EVENT_INPUT
    if receipt.resolve(strict=True) != receipt:
        raise ValueError("IP population event receipt escapes its private work")
    selection = _read(receipt)
    if (set(selection) != {"schema_version", "role", "run", "resolved_model", "batches"}
            or type(selection["schema_version"]) is not int or selection["schema_version"] != 1
            or selection["role"] != "ion_processor_population_event_input"
            or selection["run"] != str(run)
            or not isinstance(selection["batches"], list) or not selection["batches"]):
        raise ValueError("IP private population event input differs")
    model = selection["resolved_model"]
    if not isinstance(model, dict) or record_path(model) != run / "inputs/resolved_model.json":
        raise ValueError("IP population event input does not bind this run's resolved model")
    verify_record("IP population event model", model)
    selected = selection["batches"]
    seen = set()
    for item in selected:
        record = validate_file_record(item, "IP population event constituting batch")
        path = record_path(record)
        if path in seen or path.resolve(strict=True) != path:
            raise ValueError("IP population event batch locators are duplicated or not exact")
        seen.add(path)
    for record in selected:
        yield from read_native_events(record)


def selected_ip_replay_records(owner: Path, unit: dict) -> dict[Path, dict]:
    """Recover exact FileRecords from the run manifest, never synthesize bytes."""
    owner = owner.resolve()
    manifest_path = owner / "run_manifest.json"
    require_completed_terminal_publication(manifest_path)
    manifest = _read(manifest_path)
    records = [manifest["run_config"], *manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
    indexed = {}
    for entry in records:
        path = record_path(entry, base_dir=owner)
        identity = (entry.get("bytes"), str(entry.get("sha256", "")).upper())
        if path in indexed and indexed[path][0] != identity:
            raise ValueError("IP predecessor owner has conflicting FileRecords")
        indexed[path] = (identity, entry)
    selected = {}
    for row in unit["terminal_outputs"]:
        declared = Path(row["path"])
        actual = declared.resolve(strict=True)
        if (declared != actual or not actual.is_relative_to(owner) or actual in selected
                or actual not in indexed or indexed[actual][0][1] != str(row.get("sha256", "")).upper()):
            raise ValueError("IP replay plan does not select exact predecessor evidence")
        selected[actual] = indexed[actual][1]
    return selected
