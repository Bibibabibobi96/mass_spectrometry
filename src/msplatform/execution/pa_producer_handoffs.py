"""Freeze exact PA producer handoffs under the existing active Store capacity."""
from contextlib import contextmanager
from pathlib import Path

from msplatform.contracts.machine_contracts import load_json
from msplatform.results.pa_producer_handoffs import load_pa_producer_handoffs


def plan_stopped_pa_producer_handoffs(store, pairs, *, expected_cache_keys, select_transaction):
    """Select only explicit, stopped v2 producers with a literal unfinished snapshot."""
    from msplatform.contracts.stage_wire import stage_wire_version
    from msplatform.io.manifest_records import file_record

    sources, records = {}, {}
    for transaction_path, result_path in pairs:
        transaction_path, result_path = Path(transaction_path).resolve(strict=True), Path(result_path).resolve(strict=True)
        key, transaction = select_transaction(transaction_path)
        if key not in expected_cache_keys or key in sources:
            raise ValueError('PA handoff key is absent or repeated in the component plan')
        result = load_json(result_path)
        if (stage_wire_version(result, 'result') != 2 or result.get('status') not in {'failed', 'interrupted'}
                or result.get('stage') != 'complete' or result.get('writers_confirmed') is not True):
            raise ValueError('PA handoff requires a completed stopped v2 source stage')
        manifest_record = result.get('manifest')
        candidate = load_json(Path(manifest_record['path']))
        snapshots = [item for item in candidate['outputs']
                     if Path(item['path']).name == 'pa_transaction_' + key + '.json']
        if len(snapshots) != 1:
            raise ValueError('PA stopped source lacks one literal transaction snapshot')
        snapshot = snapshots[0]
        with guard_pa_stopped_source(store, manifest_record, snapshot, transaction_path=transaction_path,
                expected_cache_key=key, select_transaction=select_transaction) as (manifest, stopped):
            if (manifest.get('status') != result['status']
                    or Path(result['run_directory']).resolve() != Path(manifest_record['path']).resolve().parent):
                raise ValueError('PA result and stopped source manifest differ')
            if stopped != transaction or stopped.get('files'):
                raise ValueError('only an unsealed stopped PA builder can currently be handed off')
        prior = dict(manifest=manifest_record, snapshot=snapshot, transaction_path=str(transaction_path))
        sources[key] = dict(transaction_path=str(transaction_path), owner_result_path=str(result_path), previous=prior)
        for path in (result_path, Path(manifest_record['path']), Path(snapshot['path'])):
            records[str(path)] = file_record(path, 'required_evidence')
    return dict(sources=list(sources.values()), source_records=list(records.values()),
                protected_paths=[], declared_cache_keys=sorted(expected_cache_keys), artifact_root=str(store.root))


@contextmanager
def guard_pa_stopped_source(store, manifest_record: dict, snapshot_record: dict, *,
                            transaction_path: Path, expected_cache_key: str, select_transaction):
    """Hold an exact manifest-bound PA transaction from a stopped Store stage.

    This authenticates source evidence only; it does not transfer a builder
    claim or authorize a native worker to write the transaction.
    """
    from msplatform.contracts.stage_wire import require_current_stage_wire
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.io.file_identity import guarded_file_identity

    with guard_stopped_store_evidence(store, manifest_record) as (manifest, hold):
        completion = next(item for item in manifest['outputs']
                          if Path(item['path']).name == 'execution_completion.json')
        require_current_stage_wire(load_json(Path(completion['path'])), 'completion')
        hold([snapshot_record])
        snapshot = load_json(Path(snapshot_record['path']))
        config = manifest.get('run_config')
        if not isinstance(config, dict):
            raise ValueError('PA predecessor lacks its original run configuration')
        producer = snapshot.get('producer')
        if (not isinstance(producer, dict) or set(producer) != {'run_config_path', 'run_config_sha256'}
                or not isinstance(producer['run_config_path'], str)
                or Path(producer['run_config_path']).resolve() != Path(config['path']).resolve()
                or str(producer['run_config_sha256']).upper() != str(config['sha256']).upper()):
            raise ValueError('PA transaction producer differs from the stopped stage')
        transaction_path = Path(transaction_path).resolve(strict=True)
        try:
            parts = transaction_path.relative_to(store.root).parts
        except ValueError as error:
            raise ValueError('PA transaction belongs to a different Store') from error
        if len(parts) != 5 or parts[:2] != ('assets', 'simion_pa_family') or parts[4] != 'transaction.json':
            raise ValueError('PA transaction is not an in-place Store family')
        with store._db() as db:
            row = db.execute("SELECT path,state FROM assets WHERE id=?", (parts[3],)).fetchone()
        if (row is None or row[0] != '/'.join(parts[:4]) or row[1] != 'publishing'
                or snapshot.get('owner') != parts[3]):
            raise ValueError('PA transaction asset ownership differs')
        with guarded_file_identity(Path(config['path']), expected_bytes=config['bytes'],
                                   expected_sha256=config['sha256']), guarded_file_identity(transaction_path):
            key, current = select_transaction(transaction_path)
            if (key != expected_cache_key or snapshot != current
                    or current.get('status') not in {'building', 'prepared'}):
                raise ValueError('PA transaction snapshot differs from the current unfinished builder')
            yield manifest, current


def freeze_pa_producer_handoffs(run_root: Path, handoff_plan: dict, *, expected_cache_keys: set[str],
                                store_capacity: dict, select_transaction) -> dict:
    """Freeze explicit transaction/result pairs; retain raw Result provenance."""
    from msplatform.contracts.artifact_naming import validate_run_id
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
    if sources and all('previous' in source for source in sources):
        return _freeze_stopped_handoffs(run_root, handoff_plan, expected_cache_keys=expected_cache_keys,
                                        store_capacity=store_capacity, select_transaction=select_transaction)
    destination = run_root / "inputs/pa_producer_handoffs"
    destination.mkdir()
    entries, frozen_records = {}, []
    artifact_root = Path(handoff_plan["artifact_root"]).resolve(strict=True)
    if artifact_root != Path(store_capacity["artifact_root"]).resolve(strict=True):
        raise ValueError("PA handoff source belongs to a different Store")
    for source in sources:
        if set(source) != {"transaction_path", "owner_result_path"}:
            raise ValueError("PA handoff requires explicit transaction and public owner-result paths")
        transaction_path = Path(source["transaction_path"]).resolve(strict=True)
        key, transaction = select_transaction(transaction_path)
        if key not in expected_cache_keys or key in entries:
            raise ValueError("PA handoff transaction is not a unique selected governed component")
        owner_result_document = load_json(Path(source["owner_result_path"]))
        if "store_key" not in transaction:
            raise ValueError("PA handoff requires a current Store transaction")
        predecessor = Path(owner_result_document.get("run_directory", "")).resolve()
        if not predecessor.is_relative_to(artifact_root / "assets/native_stage"):
            raise ValueError("PA predecessor must belong to this Store")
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


def _freeze_stopped_handoffs(run_root, plan, *, expected_cache_keys, store_capacity, select_transaction):
    from msplatform.contracts.artifact_naming import validate_run_id
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.retention import file_record, verify_record

    if Path(plan['artifact_root']).resolve(strict=True) != Path(store_capacity['artifact_root']).resolve(strict=True):
        raise ValueError('PA handoff source belongs to a different Store')
    destination = run_root / 'inputs/pa_producer_handoffs'
    destination.mkdir()
    entries, frozen = {}, []
    for source in plan['sources']:
        previous = source['previous']
        key, transaction = select_transaction(Path(source['transaction_path']))
        if key not in expected_cache_keys or key in entries or transaction.get('files'):
            raise ValueError('PA stopped builder differs from its unsealed plan')
        folder = destination / key
        folder.mkdir()
        evidence = {}
        for name, original in (('result', source['owner_result_path']),
                               ('manifest', previous['manifest']['path']), ('snapshot', previous['snapshot']['path'])):
            record = freeze_file(Path(original), folder / (name + '.json'), retention_role='required_evidence')
            planned = next((item for item in plan['source_records'] if Path(item['path']).resolve() == Path(original).resolve()), None)
            if planned is None or any(record[field] != planned[field] for field in ('bytes', 'sha256')):
                raise ValueError('frozen stopped PA source changed after planning')
            evidence[name] = record
            frozen.append(record)
        entries[key] = evidence
    path = destination / 'handoffs.json'
    write_json_atomic(path, dict(schema_version=2, role='oatof_pa_producer_handoffs', run_id=run_root.name,
                                 declared_cache_keys=sorted(expected_cache_keys), entries=entries))
    load_pa_producer_handoffs(path, run_root, expected_cache_keys=expected_cache_keys, store_capacity=store_capacity,
                              record_validator=verify_record, run_id_validator=validate_run_id)
    record = file_record(path, 'required_evidence')
    return {**record, 'frozen_input_records': [*frozen, record]}
