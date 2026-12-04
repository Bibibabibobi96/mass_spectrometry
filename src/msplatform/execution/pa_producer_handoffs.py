"""Freeze exact PA producer handoffs under the existing active Store capacity."""
from pathlib import Path

from msplatform.contracts.machine_contracts import load_json
from msplatform.results.pa_producer_handoffs import load_pa_producer_handoffs


def freeze_pa_producer_handoffs(run_root: Path, handoff_plan: dict, *, expected_cache_keys: set[str],
                                store_capacity: dict, select_transaction) -> dict:
    """Freeze explicit transaction/result pairs; retain raw Result provenance."""
    from msplatform.execution.artifact_naming import validate_run_id
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.retention import verify_record
    from msplatform.execution.retention import file_record

    run_root = run_root.resolve()
    if handoff_plan["declared_cache_keys"] != sorted(expected_cache_keys):
        raise ValueError("PA producer handoff allowed keys differ from the compiled component plans")
    for record in handoff_plan["source_records"]:
        verify_record("planned PA producer handoff input", record)
    sources = handoff_plan["sources"]
    if (store_capacity.get("role") != "store_native_stage_capacity" or store_capacity.get("status") != "active"
            or not sources or not run_root.is_relative_to(Path(store_capacity["artifact_root"]).resolve())):
        raise ValueError("PA handoff freezing requires the active Store stage protecting this exact run")
    destination = run_root / "inputs/pa_producer_handoffs"
    destination.mkdir()
    entries, frozen_records = {}, []
    artifact_root = Path(handoff_plan["artifact_root"]).resolve(strict=True)
    for source in sources:
        if set(source) != {"transaction_path", "owner_result_path"}:
            raise ValueError("PA handoff requires explicit transaction and public owner-result paths")
        transaction_path = Path(source["transaction_path"]).resolve(strict=True)
        key, transaction = select_transaction(transaction_path, artifact_root)
        if key not in expected_cache_keys or key in entries:
            raise ValueError("PA handoff transaction is not a unique selected governed component")
        owner_result_document = load_json(Path(source["owner_result_path"]))
        predecessor = (Path(transaction["producer"]["run_config_path"]).resolve().parent if "store_key" not in transaction
                       else Path(owner_result_document.get("run_directory", "")).resolve())
        folder = destination / key
        folder.mkdir()
        owner_result = freeze_file(Path(source["owner_result_path"]), folder / "owner_result.json")
        # This is a deterministic projection, never a second stopped-writer
        # authority: every consumer compares it with the retained raw Result.
        stopped_path = folder / "stopped_receipt.json"
        write_json_atomic(stopped_path, load_json(Path(owner_result["path"]))["stopped_payload_receipt"])
        request = dict(schema_version=1,
            transaction_record=freeze_file(transaction_path, folder / "transaction.json"),
            predecessor_manifest=freeze_file(predecessor / "run_manifest.json", folder / "predecessor_manifest.json"),
            stopped_receipt=file_record(stopped_path))
        planned = {Path(record["path"]).resolve(): record for record in handoff_plan["source_records"]}
        for record in (owner_result, request["transaction_record"], request["predecessor_manifest"]):
            original = planned[Path(record["source_path"]).resolve()]
            if any(record[name] != original[name] for name in ("bytes", "sha256")):
                raise ValueError(f"Frozen PA handoff source differs from its planned byte identity: {record['source_path']}")
        request_path = folder / "request.json"
        write_json_atomic(request_path, request)
        entries[key] = dict(request=file_record(request_path), owner_result=owner_result)
        frozen_records.extend([owner_result, request["transaction_record"], request["predecessor_manifest"],
                               request["stopped_receipt"], entries[key]["request"]])
        manifest = load_json(Path(request["predecessor_manifest"]["path"]))
        completions = []
        for record in manifest.get("outputs", []):
            candidate = Path(record["path"])
            if candidate.name not in {"build_completion.json", "simion_build_completion.json"}:
                continue
            verify_record("producer build completion", record)
            build = load_json(candidate)
            if build.get("run_id") != predecessor.name or build.get("role") != "oatof_component_build_completion":
                continue
            if any(row.get("cache_key") == key and (row.get("response_build_operation_ids") or row.get("response_build_completion"))
                   for row in build.get("components", [])):
                completions.append(candidate)
        if len(completions) > 1:
            raise ValueError("PA producer has ambiguous completed response builds")
        if completions:
            entries[key]["build_completion"] = freeze_file(completions[0], folder / "build_completion.json")
            frozen_records.append(entries[key]["build_completion"])
            component = next(row for row in load_json(completions[0])["components"] if row["cache_key"] == key)
            if reference := component.get("response_build_completion"):
                verify_record("original PA build completion", reference)
                entries[key]["original_build_completion"] = freeze_file(Path(reference["path"]), folder / "original_build_completion.json")
                frozen_records.append(entries[key]["original_build_completion"])
    path = destination / "handoffs.json"
    write_json_atomic(path, dict(schema_version=1, role="oatof_pa_producer_handoffs", run_id=run_root.name,
                                declared_cache_keys=sorted(expected_cache_keys), entries=entries))
    load_pa_producer_handoffs(path, run_root, expected_cache_keys=expected_cache_keys, store_capacity=store_capacity,
                              record_validator=verify_record, run_id_validator=validate_run_id)
    record = file_record(path)
    return {**record, "frozen_input_records": [*frozen_records, record]}
