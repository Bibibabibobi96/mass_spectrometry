"""Publish authenticated stopped joint-flight diagnostics through the shared Store owner."""
from __future__ import annotations
from pathlib import Path
from typing import Any
from functools import partial
from contextlib import ExitStack, contextmanager
from msplatform.contracts.trajectory_recording import resolve_trajectory_recording
from msplatform.io.manifest_records import freeze_file
from msplatform.results.historical_joint_source import guard_historical_measured_flight, guard_historical_joint_component, read_joint_json
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import validate_file_record, record_path, file_record as _file_record
from msplatform.execution.retention import classify_file
file_record = partial(_file_record, retention_classifier=classify_file)
from msplatform.results.mr_joint_output import _write
from msplatform.applications.mr_recorded_analysis import analyze_recorded_joint_flight


@contextmanager
def _guard_joint_sources(source_manifest: Path, ancestor_manifests: tuple[Path, ...], analysis_contract: Path | None, *, artifact_store):
    """Hold an explicitly declared, complete historical file graph before analysis.

    The supported graph contains only individually stopped joint and IP native
    component owners. Unknown owner versions and unresolved references fail closed.
    """
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    paths = [Path(source_manifest).resolve(strict=True), *(Path(p).resolve(strict=True) for p in ancestor_manifests)]
    if len(paths) != len(set(paths)):
        raise ValueError("duplicate historical owner manifest")
    with ExitStack() as stack:
        sources = []
        manifest_records = []
        for index, path in enumerate(paths):
            manifest = read_joint_json(path)
            identity = (manifest.get("project"), manifest.get("mode"))
            if index == 0 and identity != ("instrument_assembly", "prepared_joint"):
                raise ValueError("source must be a historical joint flight")
            if identity == ("instrument_assembly", "prepared_joint"):
                guard = guard_historical_measured_flight
            elif identity == ("dual_pressure_rectilinear_ion_processor", "native_electrode_functional"):
                guard = guard_historical_joint_component
            else:
                raise ValueError("unsupported historical ancestor identity")
            manifest_record = file_record(path, "required_evidence")
            stack.enter_context(guarded_file_identity(path, expected_bytes=manifest_record["bytes"],
                                                      expected_sha256=manifest_record["sha256"]))
            manifest = read_joint_json(path)
            if (manifest.get("project"), manifest.get("mode")) != identity:
                raise ValueError("joint source manifest identity changed")
            from msplatform.execution.native_source_guard import (store_manifest_asset,
                guard_ready_store_evidence, guard_stopped_store_evidence)
            from msplatform.contracts.stage_wire import stage_wire_version, request_stage_action
            from msplatform.results.historical_run import HistoricalRun
            asset_id = store_manifest_asset(artifact_store, path) if artifact_store is not None else None
            current = None
            if asset_id is not None:
                state = artifact_store.asset_status(asset_id)["state"]
                if state == "ready":
                    stack.enter_context(artifact_store.claim_verified(asset_id))
                    protected_manifest = manifest
                elif state == "failed":
                    protected_manifest, _ = stack.enter_context(guard_stopped_store_evidence(artifact_store, manifest_record))
                else:
                    raise ValueError("joint source Store stage is not terminal")
                request_record = validate_file_record(protected_manifest.get("inputs", {}).get("execution_request"), "joint stage request")
                request_path = record_path(request_record, base_dir=path.parent)
                stack.enter_context(guarded_file_identity(request_path, expected_bytes=request_record["bytes"],
                                                          expected_sha256=request_record["sha256"]))
                request = read_joint_json(request_path)
                if stage_wire_version(request, "request") == 2:
                    if state == "ready":
                        protected_manifest, _ = stack.enter_context(guard_ready_store_evidence(artifact_store, manifest_record))
                    config_record = validate_file_record(protected_manifest.get("run_config"), "joint stage config")
                    config_path = record_path(config_record, base_dir=path.parent)
                    if config_path != path.parent / "run_config.json":
                        raise ValueError("joint stage config path differs")
                    stack.enter_context(guarded_file_identity(config_path, expected_bytes=config_record["bytes"],
                                                              expected_sha256=config_record["sha256"]))
                    config = read_joint_json(config_path)
                    current = HistoricalRun(path.parent, protected_manifest, config, stack)
                    bound_request = current.input("execution_request")
                    completion = read_joint_json(Path(current.output("results/execution_completion.json")["path"]))
                    stage, _ = request_stage_action(request)
                    def same_identity(left, right):
                        return isinstance(left, dict) and isinstance(right, dict) and all(
                            left.get(key) == right.get(key) for key in ("path", "exists", "bytes", "sha256"))
                    if (stage_wire_version(completion, "completion") != 2
                            or any(stage.get(key) != protected_manifest.get(key) for key in ("run_id", "project", "mode"))
                            or any(config.get(key) != protected_manifest.get(key) for key in ("run_id", "project", "mode"))
                            or completion.get("run_id") != protected_manifest.get("run_id")
                            or completion.get("project") != protected_manifest.get("project")
                            or completion.get("status") != protected_manifest.get("status")
                            or not same_identity(completion.get("execution_request"), bound_request)
                            or not same_identity(completion.get("run_config"), config_record)):
                        raise ValueError("current joint source stage identity differs")
            if current is None:
                current = stack.enter_context(guard(manifest_record, writer_validator=validate_writer_completion))
            sources.append(current)
            manifest_records.append(manifest_record)
        root = sources[0]
        index_by_path = {}
        for source, manifest_record in zip(sources, manifest_records, strict=True):
            for name, record in source.manifest.get("inputs", {}).items():
                if isinstance(record, dict) and record.get("exists") is True:
                    index_by_path.setdefault(record_path(record, base_dir=source.root), []).append((source, "input", name, record))
            for record in source.manifest.get("outputs", []):
                if isinstance(record, dict) and record.get("exists") is True:
                    path = record_path(record, base_dir=source.root)
                    index_by_path.setdefault(path, []).append((source, "output", str(path.relative_to(source.root)), record))
            index_by_path.setdefault(source.root / "run_manifest.json", []).append((source, "manifest", None, manifest_record))
        held, visiting = set(), set()
        def hold(path, expected=None):
            path = Path(path).resolve(strict=True)
            choices = index_by_path.get(path, [])
            if not choices:
                raise ValueError("historical source file is not bound by an explicitly guarded manifest")
            identities = {(row[3]["bytes"], str(row[3]["sha256"]).upper()) for row in choices if row[3] is not None}
            if len(identities) > 1:
                raise ValueError("conflicting historical source file identities")
            if expected is not None:
                validate_file_record(expected, "historical analysis dependency")
                if not identities or (expected["bytes"], str(expected["sha256"]).upper()) not in identities:
                    raise ValueError("historical dependency differs from its owner manifest")
            if path in visiting:
                raise ValueError("historical dependency cycle")
            if path in held:
                return path
            row = choices[0]
            if row[1] == "input": row[0].input(row[2])
            elif row[1] == "output": row[0].output(row[2])
            held.add(path)
            if path.suffix.lower() == ".json" and row[1] != "manifest":
                if path.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError("unsupported large historical JSON dependency")
                visiting.add(path)
                document = read_joint_json(path)
                def visit(value):
                    if isinstance(value, dict):
                        if all(key in value for key in ("path", "exists", "bytes", "sha256")) and value.get("exists") is True:
                            child = record_path(value, base_dir=path.parent)
                            if child.suffix.lower() in {".pa", ".pa0", ".mph"}:
                                raise ValueError("unsupported native payload in analysis dependency graph")
                            hold(child, value)
                            return
                        for key, item in value.items():
                            if key in {"events_path", "trajectory_path"} and item:
                                candidate = Path(item)
                                hold(candidate if candidate.is_absolute() else path.parent / candidate)
                            elif key == "source_run" and item:
                                component = Path(item).resolve(strict=True)
                                matches = [owner for owner in sources if owner.root == component and
                                    owner.manifest.get("project") == "dual_pressure_rectilinear_ion_processor" and
                                    owner.manifest.get("mode") == "native_electrode_functional"]
                                if len(matches) != 1:
                                    raise ValueError("historical component owner was not explicitly guarded")
                                hold(component / "run_manifest.json")
                                hold(component / "simion/events.csv")
                                hold(component / "simion/samples.csv")
                            elif key == "authority" and isinstance(item, dict) and {"path", "field", "sha256"} <= item.keys():
                                authority = hold(path.parent / item["path"])
                                choices = index_by_path[authority]
                                if not any(row[3] is not None and str(row[3]["sha256"]).upper() == str(item["sha256"]).upper() for row in choices):
                                    raise ValueError("clock authority identity differs from its guarded manifest")
                            elif isinstance(item, str) and (Path(item).is_absolute() or key in {
                                    "export_manifest", "baseline_binding", "manifest", "pa_path",
                                    "scalar_pa", "surface", "source_descriptor_path"}):
                                candidate = Path(item)
                                candidate = candidate if candidate.is_absolute() else path.parent / candidate
                                if candidate.suffix.lower() in {".pa", ".pa0", ".mph"}:
                                    raise ValueError("unsupported native payload in analysis dependency graph")
                                if candidate.is_dir():
                                    if not any(candidate.resolve().is_relative_to(owner.root) for owner in sources):
                                        raise ValueError("unbound historical directory reference")
                                else:
                                    hold(candidate)
                            else:
                                visit(item)
                    elif isinstance(value, list):
                        for item in value: visit(item)
                visit(document)
                visiting.remove(path)
            return path
        preparation = hold(root.root / "results/prepared_joint_trial.json")
        merge_path = hold(root.root / "results/batch_log_merge_receipt.json")
        summary_path = hold(root.root / "summary.json")
        merged = read_joint_json(merge_path)
        merged_log = hold(record_path(merged["merged_log"], base_dir=merge_path.parent), merged["merged_log"])
        from msplatform.results.historical_joint_source import validate_joint_recorded_evidence
        validate_joint_recorded_evidence(root.manifest, root.config, read_joint_json(summary_path), read_joint_json(preparation), merged, run_id=root.root.name)
        contract = None
        contract_record = None
        if analysis_contract is not None:
            contract = Path(analysis_contract).resolve(strict=True)
            contract_record = file_record(contract, "required_evidence")
            stack.enter_context(guarded_file_identity(contract, expected_bytes=contract_record["bytes"],
                                                       expected_sha256=contract_record["sha256"]))
            if resolve_trajectory_recording(read_joint_json(contract)) is None:
                raise ValueError("Joint analysis requires the original retained-observation budget")
        yield dict(preparation=preparation, merged_log=merged_log, merge=merge_path, contract=contract,
                   contract_record=contract_record, source_status=root.manifest["status"], manifests=paths, held=held)


def _joint_analysis_action(session, *, inputs):
    output = session.result_dir / "recorded_diagnostics"
    try:
        analysis_contract = inputs["contract"]
        if analysis_contract is not None:
            frozen_contract = session.declare_file(
                session.artifact_run_dir / "inputs/analysis_contract.json", "required_evidence")
            frozen_record = freeze_file(analysis_contract, frozen_contract, retention_role="required_evidence")
            if any(frozen_record[key] != inputs["contract_record"][key] for key in ("bytes", "sha256")):
                raise ValueError("Frozen analysis contract differs from its admitted source")
            session.add_input("analysis_contract", file_record(frozen_contract, "required_evidence"))
            analysis_contract = frozen_contract
        report = analyze_recorded_joint_flight(inputs["preparation"], inputs["merged_log"], output,
            merge_receipt=inputs["merge"], analysis_contract=analysis_contract)
        provenance = session.declare_file(session.result_dir / "historical_source.json", "required_evidence")
        _write(provenance, dict(schema_version=1, role="historical_joint_analysis_source",
            source_execution_status=inputs["source_status"], source_manifests=[str(path) for path in inputs["manifests"]],
            source_qualification="recorded_analysis_only"))
        paths = [path for path in output.rglob("*") if path.is_file()] + [provenance]
        for path in paths: session.declare_file(path, "required_evidence")
        return dict(status="success", summary=dict(source_execution_status=inputs["source_status"],
                    scientific_status=report["status"], qualification="recorded_analysis_only"),
                    output_paths=list(map(str, paths)), required_output_paths=list(map(str, paths)),
                    retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as error:
        paths = [path for path in output.rglob("*") if path.is_file()] if output.exists() else []
        for path in paths: session.declare_file(path, "required_evidence")
        error.failure_output_paths = paths
        raise


def publish_joint_analysis(context, *, source_manifest: Path, ancestor_manifests: tuple[Path, ...],
                           analysis_contract: Path | None, artifact_store, committed_new_bytes: int,
                           run_id: str, retention: dict) -> dict[str, Any]:
    """Publish a stopped historical measured-flight analysis under one Store owner.

    All explicitly named source owners and their dependency records remain held
    until publication completes. Unsupported or incomplete source evidence fails
    before an analysis run begins; no original scientific status is changed.
    An explicit post-hoc contract is write-protected, copied into this run and
    consumed only from that frozen copy.
    """
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError("committed_new_bytes must be a positive integer")
    with _guard_joint_sources(source_manifest, ancestor_manifests, analysis_contract, artifact_store=artifact_store) as inputs:
        authorities = [file_record(path, "required_evidence") for path in inputs["manifests"]]
        if inputs["contract_record"] is not None:
            authorities.append(inputs["contract_record"])
        with standalone_native_store(artifact_store, task_key="historical-joint:" + run_id,
                                     budget=committed_new_bytes) as scope:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project="instrument_assembly", mode="historical_joint_analysis", software=["Python"]),
                run_id=run_id, payload=dict(analysis_only=True, source_execution_status=inputs["source_status"]),
                committed_new_bytes=committed_new_bytes,
                commitment_inputs=authorities,
                retention=retention, expected_operation_ids=[], operation_dependencies={},
                action=partial(_joint_analysis_action, inputs=inputs),
                action_record=file_record(Path(__file__), "required_evidence"),
                completion_api=no_particle_batch_completion_api)
            if result.get("status") != "success":
                raise RuntimeError("historical joint analysis failed: " + str(result.get("status")))
        artifact_store.inspect_run(scope["parent_run_id"])
        from msplatform.execution.native_source_guard import guard_historical_run
        with guard_historical_run(result["manifest"], expected_project="instrument_assembly",
                                  expected_mode="historical_joint_analysis") as published:
            receipt_path = Path(published.output("results/recorded_diagnostics/diagnostics_receipt.json")["path"])
            receipt = read_joint_json(receipt_path)
            for item in receipt["outputs"]:
                path = record_path(item)
                relative = str(path.relative_to(published.root))
                record = published.output(relative)
                if (record["bytes"], record["sha256"].upper()) != (item["bytes"], item["sha256"].upper()):
                    raise ValueError("published diagnostic record differs from its manifest")
            source_provenance = read_joint_json(Path(published.output("results/historical_source.json")["path"]))
            if source_provenance["source_execution_status"] != inputs["source_status"]:
                raise ValueError("published historical source status differs")
        return dict(result, store_run_id=scope["parent_run_id"], store_run_path=str(scope["published_path"]),
                    diagnostics=receipt)
