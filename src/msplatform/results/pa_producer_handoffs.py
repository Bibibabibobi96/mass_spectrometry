"""Read frozen PA producer handoffs and their public terminal evidence."""
from __future__ import annotations

from pathlib import Path

from msplatform.contracts.machine_contracts import load_json


def load_pa_producer_handoffs(path: Path, run_root: Path, *, expected_cache_keys: set[str], store_capacity: dict,
                              record_validator, run_id_validator) -> dict:
    """Validate frozen receipts using the caller's explicit execution contracts."""
    run_root = run_root.resolve()
    if not path.resolve().is_relative_to(run_root / "inputs"):
        raise ValueError("PA producer handoff map must be a frozen input of this run")
    document = load_json(path)
    if (document.get("schema_version") != 1 or document.get("role") != "oatof_pa_producer_handoffs"
            or document.get("run_id") != run_root.name or not isinstance(document.get("entries"), dict)
            or not document["entries"] or not isinstance(document.get("declared_cache_keys"), list)
            or document["declared_cache_keys"] != sorted(set(document["declared_cache_keys"]))
            or not set(document["entries"]) <= set(document["declared_cache_keys"])
            or not expected_cache_keys <= set(document["declared_cache_keys"])):
        raise ValueError("PA producer handoff map identity differs")
    result = {}
    for key, entry in document["entries"].items():
        records = {name: entry[name] for name in ("request", "owner_result")}
        for label, record in records.items():
            if not Path(record["path"]).resolve().is_relative_to(run_root / "inputs"):
                raise ValueError("PA producer handoff evidence must remain in frozen inputs")
            record_validator(label, record)
        request = load_json(Path(records["request"]["path"]))
        if (store_capacity.get("role") != "store_native_stage_capacity" or store_capacity.get("status") != "active"
                or not run_root.is_relative_to(Path(store_capacity.get("artifact_root", "")).resolve())):
            raise ValueError("PA producer handoff must use the active Store stage protecting this run")
        evidence = {}
        for name in ("transaction_record", "predecessor_manifest", "stopped_receipt"):
            record = request[name]
            if not Path(record["path"]).resolve().is_relative_to(run_root / "inputs"):
                raise ValueError("PA producer handoff evidence must remain in frozen inputs")
            record_validator(name, record)
            evidence[name] = load_json(Path(record["path"]))
        owner_result = load_json(Path(records["owner_result"]["path"]))
        transaction_record = evidence["transaction_record"]
        predecessor = (Path(transaction_record["producer"]["run_config_path"]).resolve().parent if "store_key" not in transaction_record
                       else Path(owner_result.get("run_directory", "")).resolve())
        if (owner_result.get("schema_version") != 1 or owner_result.get("role") != "run_artifact_workflow_result"
                or owner_result.get("stage") != "complete"
                or any(owner_result.get(flag) is not True for flag in ("terminal_published", "capacity_finalized", "lease_released"))
                or Path(owner_result.get("run_directory", "")).resolve() != predecessor
                or owner_result.get("stopped_payload_receipt") != evidence["stopped_receipt"]
                or evidence["transaction_record"]["cache_key"] != key):
            raise ValueError("PA stopped receipt is not the exact projection of the frozen public owner result")
        build_complete = False
        original_completion = None
        if proof := entry.get("build_completion"):
            if not Path(proof["path"]).resolve().is_relative_to(run_root / "inputs"):
                raise ValueError("PA producer completion must remain in frozen inputs")
            record_validator("producer build completion", proof)
            manifest_records = [*evidence["predecessor_manifest"].get("outputs", []),
                                *evidence["predecessor_manifest"].get("inputs", {}).values()]
            bound = [row for row in manifest_records if Path(row["path"]).resolve() == Path(proof["source_path"]).resolve()]
            if not bound or any(any(row.get(name) != proof[name] for name in ("bytes", "sha256")) for row in bound):
                raise ValueError("PA producer build completion is not bound by the predecessor manifest")
            build = load_json(Path(proof["path"]))
            components = [row for row in build.get("components", []) if row["cache_key"] == key]
            if (build.get("role") != "oatof_component_build_completion" or build.get("schema_version") != 1
                    or build.get("run_id") != predecessor.name or len(components) != 1):
                raise ValueError("PA producer build completion component identity differs")
            component = components[0]
            transaction = evidence["transaction_record"]
            original_completion = proof
            if reference := component.get("response_build_completion"):
                original_completion = entry["original_build_completion"]
                if (not Path(reference["path"]).resolve().is_relative_to(predecessor / "inputs")
                        or Path(original_completion["source_path"]).resolve() != Path(reference["path"]).resolve()
                        or not Path(original_completion["path"]).resolve().is_relative_to(run_root / "inputs")
                        or any(original_completion[name] != reference[name] for name in ("bytes", "sha256"))):
                    raise ValueError("PA original build reference differs from its frozen source")
                bound = [row for row in manifest_records if Path(row["path"]).resolve() == Path(reference["path"]).resolve()]
                if not bound or any(any(row.get(name) != reference[name] for name in ("bytes", "sha256")) for row in bound):
                    raise ValueError("PA original build reference is not bound by the predecessor manifest")
                record_validator("original PA build completion", original_completion)
                build = load_json(Path(original_completion["path"]))
                run_id_validator(build["run_id"])
                components = [row for row in build.get("components", []) if row["cache_key"] == key]
                if (build.get("schema_version") != 1 or build.get("role") != "oatof_component_build_completion"
                        or len(components) != 1 or components[0].get("response_build_completion")):
                    raise ValueError("PA original build proof must be a flat native completion, not a reference chain")
                component = components[0]
            if (component["response_ids"] != transaction["identity"]["basis_namespace"]["electrode_ids"]
                    or component["role"] != transaction["identity"]["geometry"]["role"]):
                raise ValueError("PA producer build completion response namespace differs")
            ids = component["response_build_operation_ids"]
            operations = build["operations"]
            by_id = {row["operation_id"]: row for row in operations}
            if len(by_id) != len(operations) or len(set(ids)) != len(ids):
                raise ValueError("PA producer build operation IDs are ambiguous")
            build_complete = bool(ids)
            for operation_id in ids:
                operation = by_id[operation_id]
                native, worker = operation["observation"], operation["managed_process_completion"]
                build_complete &= (native.get("exit_confirmed") is True and native.get("returncode") == 0
                    and worker.get("schema_version") == 1 and worker.get("role") == "repository_managed_python_completion"
                    and all(type(worker.get(name)) is int and worker[name] > 0 for name in (
                        "worker_process_id", "worker_started_at_utc_ticks", "launcher_process_id"))
                    and worker.get("exit_code") == 0 and all(worker.get(flag) is True for flag in (
                        "ownership_confirmed", "worker_exit_confirmed", "launcher_exit_confirmed", "stdout_drained", "stderr_drained")))
            if transaction["status"] == "prepared":
                verification = transaction["verification"]
                inherited_verification = False
                prior = transaction.get("producer_handoff", {}).get("request", {}).get("transaction_record")
                if prior:
                    bound = [row for row in manifest_records if Path(row["path"]).resolve() == Path(prior["path"]).resolve()]
                    if (Path(prior["path"]).resolve().is_relative_to(predecessor / "inputs") and bound
                            and all(all(row.get(name) == prior[name] for name in ("bytes", "sha256")) for row in bound)):
                        record_validator("prior prepared transaction", prior)
                        previous = load_json(Path(prior["path"]))
                        inherited_verification = (previous.get("status") == "prepared" and previous.get("cache_key") == key
                            and previous.get("identity") == transaction["identity"] and previous.get("verification") == verification)
                if "store_key" in transaction:
                    for record in manifest_records:
                        candidate = Path(record["path"])
                        if candidate.name != "transaction.json" or not candidate.is_file():
                            continue
                        previous = load_json(candidate)
                        if (previous.get("status") == "prepared" and previous.get("store_key") == transaction["store_key"]
                                and previous.get("identity") == transaction["identity"]
                                and previous.get("verification") == verification):
                            record_validator("prior prepared Store transaction", record)
                            inherited_verification = True
                            break
                # A later owner may have retried only publication. Its already
                # frozen prepared snapshot binds the unchanged original proof;
                # the public handoff still revalidates the actual script/log SHA.
                if not inherited_verification:
                    for path_key, hash_key in (("verifier_path", "verifier_sha256"), ("verification_output_path", "verification_output_sha256")):
                        matches = [row for row in manifest_records if Path(row["path"]).resolve() == Path(verification[path_key]).resolve()]
                        if not matches or any(row["sha256"] != verification[hash_key] for row in matches):
                            raise ValueError("Prepared PA verification is not bound by the predecessor manifest")
                        for record in matches:
                            record_validator("prepared PA verification", record)
        if key in expected_cache_keys:
            result[key] = dict(request_path=str(records["request"]["path"]), response_build_complete=build_complete,
                has_sealed_inventory=bool(evidence["transaction_record"]["files"]),
                response_build_completion=original_completion if build_complete else None)
    return result


def plan_pa_producer_handoffs(pairs: list[tuple[Path, Path]], *, expected_cache_keys: set[str], artifact_root: Path, select_transaction) -> dict:
    """Read explicit small owner inputs before admission; never inspect a PA."""
    from msplatform.io.manifest_records import file_record

    artifact_root = artifact_root.resolve(strict=True)
    sources, records, protected = {}, {}, set()
    for transaction_path, result_path in pairs:
        transaction_path, result_path = transaction_path.resolve(strict=True), result_path.resolve(strict=True)
        key, transaction = select_transaction(transaction_path, artifact_root)
        if key not in expected_cache_keys:
            raise ValueError("PA producer handoff key is absent from the compiled component plans")
        source = dict(transaction_path=str(transaction_path), owner_result_path=str(result_path))
        if key in sources:
            if sources[key] != source:
                raise ValueError("PA producer handoff has conflicting inputs for the same cache key")
            continue
        result = load_json(result_path)
        predecessor = (Path(transaction["producer"]["run_config_path"]).resolve().parent if "store_key" not in transaction
                       else Path(result.get("run_directory", "")).resolve())
        if (transaction["status"] not in {"building", "prepared"}
                or result.get("schema_version") != 1 or result.get("role") != "run_artifact_workflow_result"
                or result.get("stage") != "complete" or not isinstance(result.get("stopped_payload_receipt"), dict)
                or Path(result.get("run_directory", "")).resolve() != predecessor
                or any(result.get(flag) is not True for flag in ("terminal_published", "capacity_finalized", "lease_released"))):
            raise ValueError("PA producer handoff requires its completed public owner result and stopped payload receipt")
        protected.add(predecessor)
        for value in (transaction.get("verification") or {}).values():
            if not isinstance(value, str):
                continue
            try:
                parts = Path(value).resolve().relative_to(artifact_root).parts
            except (ValueError, OSError):
                continue
            if len(parts) >= 4 and parts[0] in {"components", "projects"} and parts[2] == "runs":
                protected.add(artifact_root.joinpath(*parts[:4]))
        for path in (transaction_path, result_path, predecessor / "run_manifest.json"):
            records[str(path)] = file_record(path)
            if records[str(path)]["exists"] is not True:
                raise ValueError("PA producer handoff requires its predecessor manifest")
        sources[key] = source
    return dict(sources=list(sources.values()), source_records=list(records.values()),
                protected_paths=[str(path) for path in sorted(protected)], declared_cache_keys=sorted(expected_cache_keys),
                artifact_root=str(artifact_root))
