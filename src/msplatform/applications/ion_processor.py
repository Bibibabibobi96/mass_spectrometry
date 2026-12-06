"""Admit IP scientific inputs and publish their actual managed native evaluation."""

from __future__ import annotations
from msplatform.contracts.stage_wire import request_stage_action

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.tool_paths import available_simion_2020_executable
from msplatform.results.ip_continuation import (
    require_bound_input as _bound_input, read_ip_json_object as _read,
)
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests, store_manifest_asset
from msplatform.execution.owner import run_managed_stage, current_managed_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import (
    file_record,
    record_path,
    require_completed_terminal_publication,
    verify_record,
    validate_file_record,
)

MODE = "native_electrode_functional"
OPERATION_ID = "evaluate_ion_processor"


def _native_stage_resource() -> Path:
    resource = files("msplatform.applications").joinpath("resources", "ion_processor_native_stage.ps1")
    if not resource.is_file():
        raise FileNotFoundError("installed IP native stage is missing")
    return Path(str(resource)).resolve(strict=True)


def _native_process_resource() -> Path:
    return native_resource_path("ip_native_process_support.ps1").resolve(strict=True)


def _launch_native_evaluation(
    session, *, inputs: Mapping[str, Any], profile: Mapping[str, Any],
    launcher_record: Mapping[str, Any], adapter_record: Mapping[str, Any],
):
    frozen = freeze_file(
        Path(launcher_record["path"]),
        session.input_dir / "ion_processor_native_stage.ps1",
        retention_role="required_evidence",
    )
    if any(frozen[name] != launcher_record[name] for name in ("bytes", "sha256")):
        raise ValueError("Frozen IP native launcher differs from its admitted source")
    frozen_adapter = freeze_file(
        Path(adapter_record["path"]),
        session.input_dir / "ip_native_process_support.ps1",
        retention_role="required_evidence",
    )
    if any(frozen_adapter[name] != adapter_record[name] for name in ("bytes", "sha256")):
        raise ValueError("Frozen IP SIMION process support differs from its admitted source")
    session.add_input("native_launcher", frozen)
    session.add_input("native_process_support", frozen_adapter)
    native_work = session.native_work_directory()
    arguments = [
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(launcher_record["path"]),
        "-RunId",
        session.run_id,
        "-PythonExe",
        str(session.context.python_executable),
        "-SimionExe",
        str(session.context.tools["simion"]),
        "-SourceProfile",
        inputs["source_profile"],
        "-ResourceProfileStoreRoot",
        inputs["resource_profile_store_root"],
        "-NativeWorkDirectory",
        str(native_work),
    ]
    for name, option in (
        ("configuration_directory", "-ConfigurationDirectory"),
        ("native_field_run", "-NativeFieldRun"),
        ("replay_manifest", "-WholeUnitReplayManifest"),
    ):
        if inputs.get(name) is not None:
            arguments.extend((option, str(inputs[name])))
    try:
        receipt = session.run_process(
            OPERATION_ID,
            executable=session.context.powershell_executable,
            arguments=arguments,
            role="SIMION",
            stage=OPERATION_ID,
            limits=profile["limits"],
            immutable_input_records=(
                file_record(session.input_dir / "runtime_profiles.json", "required_evidence"),
                file_record(session.input_dir / "ion_processor_native_inputs.json", "required_evidence"),
                launcher_record,
                frozen,
                adapter_record,
                frozen_adapter,
            ),
        )
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("IP native calculation failed; see its frozen summary and logs")
    except BaseException as failure:
        try:
            _preserve_ip_private_completion(session, native_work)
        except BaseException as secondary:
            failure.add_note(f"IP private sample recovery preservation failed: {secondary!r}")
        raise
    _declare_ip_stopped_aggregate(session)
    return receipt


def _declare_ip_stopped_aggregate(session: RunSession) -> None:
    from msplatform.results.ip_continuation import (
        IP_FLIGHT_COMPLETION, current_ip_collision_rng_record, current_ip_force_records,
        current_ip_sample_record, ip_flight_completion,
    )

    run = session.artifact_run_dir
    if not session.writers_stopped:
        raise ValueError("IP cannot declare an aggregate with an unconfirmed managed writer")
    observation = ip_flight_completion(run)
    if not observation["writers_stopped"] or not observation["native_completed"]:
        raise ValueError("IP aggregate requires a confirmed complete flight")
    sample = current_ip_sample_record(run)
    session.declare_file(Path(sample["path"]), "required_evidence")
    session.declare_file(Path(current_ip_collision_rng_record(run)["path"]), "required_evidence")
    model = _read(run / "inputs/resolved_model.json")
    if "extraction_force_audit" in model:
        for record in current_ip_force_records(run).values():
            session.declare_file(Path(record["path"]), "required_evidence")
    session.declare_file(run / "results/batch_merge_receipt.json", "required_evidence")
    session.declare_file(run / IP_FLIGHT_COMPLETION, "required_evidence")


def _preserve_ip_private_completion(session: RunSession, native_work: Path) -> None:
    """Keep unknown work private; promote only verified, closed incomplete batches."""
    from msplatform.applications.ip_batch_merge import preserve_incomplete_sample_batches
    from msplatform.results.ip_continuation import IP_FLIGHT_COMPLETION, ip_flight_completion

    if not session.writers_stopped:
        return
    run = session.artifact_run_dir
    observation = run / IP_FLIGHT_COMPLETION
    if not observation.is_file():
        if any(native_work.iterdir()):
            session.mark_native_work_writer_uncertain(True)
        return
    try:
        state = ip_flight_completion(run)
    except (OSError, ValueError):
        session.mark_native_work_writer_uncertain(True)
        raise
    if not state["writers_stopped"]:
        session.mark_native_work_writer_uncertain(True)
        return
    if state["native_completed"]:
        _declare_ip_stopped_aggregate(session)
    else:
        session.declare_file(observation, "required_evidence")
        for path in preserve_incomplete_sample_batches(run, native_work):
            session.declare_file(path, "required_evidence")


def _completion_policy():
    from msplatform.adapters.simion import native_completion

    return native_completion


def _runtime_profile(project: Path) -> tuple[Path, dict[str, Any]]:
    path = project / "config/runtime_profiles.json"
    registry = _read(path)
    if (
        registry.get("schema_version") != 1
        or registry.get("role") != "ion_processor_runtime_profiles"
        or registry.get("project_id") != "ion_processor"
    ):
        raise ValueError("Runtime profile identity differs")
    matches = [row for row in registry.get("profiles", []) if row.get("profile_id") == "native_functional"]
    if len(matches) != 1:
        raise ValueError("Exactly one native_functional runtime profile is required")
    profile = matches[0]
    if type(profile.get("retain_batch_trajectories")) is not bool:
        raise ValueError("Runtime profile retain_batch_trajectories must be boolean")
    memory = profile.get("native_field_query_memory_bytes")
    if type(memory) is not int or memory <= 0:
        raise ValueError("Native query memory declaration must be positive integer bytes")
    budget = profile.get("committed_new_bytes")
    if type(budget) is not int or budget <= 0:
        raise ValueError("Native Store reservation must be positive integer bytes")
    return path, profile


def _guard_terminal_manifest(stack: ExitStack, manifest: Path) -> dict[str, Any]:
    record = file_record(manifest.resolve(strict=True), "required_evidence")
    stack.enter_context(
        guarded_file_identity(manifest, expected_bytes=record["bytes"], expected_sha256=record["sha256"])
    )
    require_completed_terminal_publication(manifest)
    document = _read(manifest)
    if (
        document.get("project") != "ion_processor"
        or document.get("mode") != MODE
        or document.get("run_id") != manifest.parent.name
        or document.get("status") not in {"success", "failed"}
    ):
        raise ValueError("IP source must be an explicit terminal native functional run")
    return record


def _field_store_owner(store: Any, manifest: Path):
    """Resolve only the explicitly recorded Store owner, without reading payload."""
    manifest = manifest.resolve()
    asset_id = store_manifest_asset(store, manifest)
    if asset_id is None or manifest.name != "run_manifest.json":
        raise ValueError("IP native field requires a ready source in the explicit Store")
    status = store.asset_status(asset_id)
    registered = store.native_run_status(manifest.parent.name)
    expected = store.root.joinpath(*manifest.relative_to(store.root).parts[:4])
    if (registered is None or registered["asset_id"] != asset_id
            or Path(status["path"]).resolve() != expected):
        raise ValueError("IP native field source must be a registered Store stage")
    return manifest, asset_id, status


def _guard_native_field_metadata(stack: ExitStack, store: Any, manifest: Path):
    manifest, asset_id, status = _field_store_owner(store, manifest)
    if status["state"] != "ready":
        raise ValueError("IP native field source must be a registered ready Store stage")
    # The existing PA guard verifies every heavy byte at native use. Holding the
    # ready asset plus its sealed manifest projection must not repeat that read.
    asset_path, sealed = stack.enter_context(store.claim_with_records(asset_id))
    asset = asset_path.resolve(strict=True)
    expected = store.root.joinpath(*manifest.relative_to(store.root).parts[:4])
    if asset != expected or asset != Path(status["path"]).resolve(strict=True):
        raise ValueError("IP native field Store owner differs")

    def sealed_member(record):
        path = record_path(record).resolve(strict=True)
        if not path.is_relative_to(asset):
            raise ValueError("IP native field record escapes its Store owner")
        known = sealed.get(path.relative_to(asset).as_posix())
        if (not known or known["bytes"] != record["bytes"]
                or str(known["sha256"]).upper() != str(record["sha256"]).upper()):
            raise ValueError("IP native field record differs from its sealed Store identity")
        return path
    record = file_record(manifest, "required_evidence")
    sealed_member(record)
    _guard_terminal_manifest(stack, manifest)
    document = _read(manifest)
    available = [document["run_config"], *document["inputs"].values(), *document["outputs"]]
    for relative in ("run_config.json", "inputs/resolved_model.json", "inputs/numerics.json",
                     "simion/processor.gem", "logs/refine.log"):
        target = manifest.parent/relative
        matches = [item for item in available if record_path(item, base_dir=manifest.parent) == target]
        if len(matches) != 1:
            raise ValueError("IP native field must bind one metadata member: " + relative)
        item = dict(matches[0], path=str(target))
        sealed_member(item)
        stack.enter_context(guarded_file_identity(target, expected_bytes=item["bytes"], expected_sha256=item["sha256"]))
    return record, asset_id, document, sealed_member


def _retain_native_field_asset(store, asset_id):
    scope = current_managed_native_store()
    if scope is not None:
        if scope["store"] is not store:
            raise ValueError("IP native field Store differs from the current managed scope")
        scope["required_source_assets"].add(asset_id)


def guard_native_field_source(stack: ExitStack, store: Any, manifest: Path) -> dict[str, Any]:
    """Authorize actual field adoption; keep its ready owner through publication."""
    from msplatform.results.ip_native_field import read_native_field_family
    record, asset_id, document, sealed_member = _guard_native_field_metadata(stack, store, manifest)
    for member in read_native_field_family(record_path(record).parent, document):
        sealed_member(member)  # metadata/stat only; sole PA byte guard stays at native use.
    _retain_native_field_asset(store, asset_id)
    return record


def _guard_replay_field_owner(stack: ExitStack, store: Any, manifest: Path):
    """Hold an available logical owner, leaving unused PA admission to classification."""
    manifest, asset_id, status = _field_store_owner(store, manifest)
    if status["state"] != "ready":
        return None, asset_id
    record, _, _, _ = _guard_native_field_metadata(stack, store, manifest)
    return record, asset_id


def _replay_native_field_manifest(replay_source: Mapping[str, Any]) -> Path:
    """Read the actual frozen producer's field owner, not a filesystem search."""
    root = record_path(replay_source["manifest_record"]).parent
    records = replay_source["manifest"]["inputs"]
    model_path = _bound_input(records, root, root/"inputs/resolved_model.json")
    field = _read(model_path)["native_field"]
    directory = Path(field["directory"])
    manifest = Path(field["source_manifest"]) if field.get("source_manifest") else directory.parent/"run_manifest.json"
    if not directory.is_absolute() or not manifest.is_absolute() or directory.resolve() != manifest.parent.resolve()/"simion":
        raise ValueError("IP replay native field owner differs from its frozen directory")
    return manifest


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    config = _read(session.run_config)
    for value in config.get("inputs", {}).values():
        if isinstance(value, str):
            path = Path(value)
            if not path.is_absolute():
                path = session.artifact_run_dir / path
            if path.is_file() and str(path) not in session.file_roles:
                session.declare_file(path, classify_file(path))
    inputs = {
        record_path(record, base_dir=session.artifact_run_dir)
        for record in config.get("inputs", {}).values()
        if isinstance(record, Mapping) and "path" in record
    }
    inputs.update(
        Path(value).resolve() if Path(value).is_absolute() else (session.artifact_run_dir / value).resolve()
        for value in config.get("inputs", {}).values()
        if isinstance(value, str)
    )
    return [
        path
        for path in session.artifact_run_dir.rglob("*")
        if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"} and path.resolve() not in inputs
    ]


def _execute(
    session: RunSession, *, inputs, profile, launcher_record, adapter_record, replay_source=None, field_source_asset=None
):
    try:
        if replay_source is not None and replay_source.get('required_source_assets'):
            scope = current_managed_native_store()
            if scope is None or scope['store'].root.resolve() != Path(replay_source['source_store_root']).resolve():
                raise ValueError('IP replay source Store differs from the managed execution scope')
            scope['required_source_assets'].update(replay_source['required_source_assets'])
        budget = freeze_file(
            Path(profile["source_path"]),
            session.input_dir / "runtime_profiles.json",
            retention_role="required_evidence",
        )
        session.add_input("runtime_profiles", budget)
        resolved = dict(inputs)
        if replay_source is not None and resolved["configuration_directory"] is None:
            configuration = session.input_dir / "replay_configuration"
            configuration.mkdir(parents=True, exist_ok=False)
            source_root = record_path(replay_source["manifest_record"]).parent
            records = replay_source["manifest"]["inputs"]
            for name in (
                "baseline",
                "gas_environment",
                "numerics",
                "source",
                "acceptance",
                "native_operating_point",
                "diagnostics",
                "field_diagnostics",
                "coordinate_transform",
                "geometry_sources",
                "source_parameter_sources",
                "component_matching_derivation",
            ):
                source = source_root / "inputs" / (name + ".json")
                matches = {
                    str(record_path(record, base_dir=source_root)): record
                    for record in records.values()
                    if isinstance(record, dict)
                    and "path" in record
                    and record_path(record, base_dir=source_root) == source
                }
                if not matches:
                    if name in {"geometry_sources", "source_parameter_sources", "component_matching_derivation"}:
                        continue
                    raise ValueError("IP replay source lacks frozen configuration: " + name)
                record = next(iter(matches.values()))
                verify_record("IP replay " + name, record, base_dir=source_root)
                target_name = (
                    "source_exploration" if name == "source" and inputs["source_profile"] == "exploration" else name
                )
                frozen = freeze_file(
                    source, configuration / (target_name + ".json"), retention_role="required_evidence"
                )
                if any(frozen[key] != record[key] for key in ("bytes", "sha256")):
                    raise ValueError("IP replay configuration changed: " + name)
                session.add_input("replay_configuration_" + name, frozen)
            resolved["configuration_directory"] = str(configuration)
        snapshot = session.input_dir / "ion_processor_native_inputs.json"
        write_json_atomic(
            snapshot,
            dict(
                schema_version=1,
                role="ion_processor_native_inputs",
                producer="ion_processor_native_evaluation",
                parameters=resolved,
            ),
        )
        session.add_input("ion_processor_native_inputs", file_record(snapshot, "required_evidence"))
        try:
            _launch_native_evaluation(
                session, inputs=resolved, profile=profile, launcher_record=launcher_record, adapter_record=adapter_record
            )
        finally:
            if field_source_asset and (session.input_dir/"native_field_consumption.json").is_file():
                scope = current_managed_native_store()
                if scope is not None:
                    _retain_native_field_asset(scope["store"], field_source_asset)
        summary_path = session.artifact_run_dir / "summary.json"
        summary = _read(summary_path)
        if summary.get("role") != "ion_processor_functional_summary":
            raise ValueError("Missing physical summary")
        outputs = _declare_payload(session)
        return dict(
            status="success",
            summary=summary,
            output_paths=outputs,
            required_output_paths=[summary_path],
            retention_preserve_paths=[],
            manifest_extra_fields={},
        )
    except BaseException as failure:
        try:
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"IP failure evidence selection failed: {secondary!r}")
        raise


def _evaluate(
    *,
    source_profile,
    configuration_directory,
    native_field_run,
    replay_source,
    context: ExecutionContext,
    artifact_store,
    run_id,
):
    if source_profile not in {"functional", "exploration"}:
        raise ValueError("source_profile must be functional or exploration")
    simion = available_simion_2020_executable(context.tools.get("simion"))
    if simion is None:
        raise ValueError("IP evaluation requires the explicit available SIMION 2020 executable")
    project = Path(str(files("msplatform.components.ion_processor"))).resolve(strict=True)
    budget_path, profile = _runtime_profile(project)
    configuration = (
        (configuration_directory or project / "config").resolve(strict=True)
        if replay_source is None or configuration_directory
        else None
    )
    committed = profile["committed_new_bytes"]
    if native_field_run is not None:
        source_name = "source_exploration.json" if source_profile == "exploration" else "source.json"
        count = _read(configuration / source_name)["particle_count"]
        if type(count) is not int or count < 0:
            raise ValueError("IP source particle_count must be a nonnegative integer")
        committed = max(2 * 1024**3, count * 50 * 1024**2 + 256 * 1024**2)
    replay_manifest = record_path(replay_source["manifest_record"]) if replay_source else None
    inputs = dict(
        source_profile=source_profile,
        configuration_directory=str(configuration) if configuration else None,
        native_field_run=str(native_field_run.resolve(strict=True)) if native_field_run else None,
        replay_manifest=str(replay_manifest) if replay_manifest else None,
        resource_profile_store_root=str(artifact_store.root),
    )
    launcher_record = file_record(_native_stage_resource(), "required_evidence")
    adapter_record = file_record(_native_process_resource(), "required_evidence")
    with ExitStack() as guards:
        sources = []
        field_manifest = (Path(native_field_run).resolve(strict=True)/"run_manifest.json"
                          if native_field_run is not None else
                          _replay_native_field_manifest(replay_source) if replay_source else None)
        field_source_asset = None
        if field_manifest is not None:
            if replay_source:
                field_record, field_source_asset = _guard_replay_field_owner(guards, artifact_store, field_manifest)
                if field_record is not None:
                    sources.append(field_record)
            else:
                sources.append(guard_native_field_source(guards, artifact_store, field_manifest))
                field_source_asset = store_manifest_asset(artifact_store, field_manifest)
        for record in (
            file_record(budget_path, "required_evidence"),
            file_record(Path(__file__), "required_evidence"),
            launcher_record,
            adapter_record,
        ):
            path = Path(record["path"])
            guards.enter_context(
                guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"])
            )
            sources.append(record)
        if replay_source and not any(record_path(item) == record_path(replay_source["manifest_record"]) for item in sources):
            sources.append(replay_source["manifest_record"])
        return run_managed_stage(
            context,
            artifact_store=artifact_store,
            descriptor=dict(project="ion_processor", mode=MODE, software=["SIMION 2020", "Python 3.11"]),
            run_id=run_id,
            payload=dict(native_calculation="ion_processor", parameters=inputs),
            committed_new_bytes=committed,
            commitment_inputs=sources,
            retention=dict(
                policy_version=1, **{"class": profile["retention_class"]}, reason=profile["retention_reason"]
            ),
            expected_operation_ids=(OPERATION_ID,),
            operation_dependencies={},
            action=partial(
                _execute,
                inputs=inputs,
                profile=dict(profile, source_path=str(budget_path)),
                launcher_record=launcher_record,
                adapter_record=adapter_record,
                replay_source=replay_source,
                field_source_asset=field_source_asset,
            ),
            action_record=file_record(Path(__file__), "required_evidence"),
            completion_api=_completion_policy,
            use_short_execution_path=True,
        )


def evaluate_ion_processor(request, *, context, artifact_store, run_id):
    return _evaluate(
        source_profile=request.source_profile,
        configuration_directory=request.configuration_directory,
        native_field_run=request.native_field_run,
        replay_source=None,
        context=context,
        artifact_store=artifact_store,
        run_id=run_id,
    )


def replay_whole_units(request, *, context, artifact_store, run_id):
    record = validate_file_record(request.source_manifest, "IP whole-unit replay source")
    path = record_path(record).resolve(strict=True)
    verify_record("IP whole-unit replay manifest", record)
    asset = store_manifest_asset(artifact_store, path)
    if asset is None or path.name != "run_manifest.json":
        raise ValueError("IP replay requires an exact current producer in the explicit Store")
    with guard_store_manifests(artifact_store, [record]) as source_assets:
        manifest = _read(path)
        if (
            manifest.get("project") != "ion_processor"
            or manifest.get("mode") != MODE
            or manifest.get("run_id") != path.parent.name
            or manifest.get("status") not in {"success", "failed"}
        ):
            raise ValueError("IP whole-unit source identity differs")
        registered = artifact_store.native_run_status(path.parent.name)
        if registered is None or registered["asset_id"] != asset:
            raise ValueError("IP replay source is not the registered native producer")
        records = manifest["inputs"]
        native_input = _bound_input(records, path.parent, path.parent / "inputs/ion_processor_native_inputs.json")
        current = _read(record_path(native_input, base_dir=path.parent))
        if (
            current.get("schema_version") != 1
            or current.get("role") != "ion_processor_native_inputs"
            or current.get("producer") != "ion_processor_native_evaluation"
        ):
            raise ValueError("IP replay producer differs")
        execution_input = _bound_input(records, path.parent, path.parent / "inputs/execution_request.json")
        execution = _read(record_path(execution_input, base_dir=path.parent))
        stage, action = request_stage_action(execution)
        source_entry = action.get("source_entrypoint", {})
        frozen_entry = action.get("entrypoint", {})
        if (
            stage.get("project") != "ion_processor"
            or stage.get("mode") != MODE
            or stage.get("run_id") != path.parent.name
            or execution.get("expected_operation_ids") != [OPERATION_ID]
            or execution.get("payload", {}).get("native_calculation") != "ion_processor"
            or not Path(source_entry.get("path", "")).as_posix().endswith("/msplatform/applications/ion_processor.py")
            or any(source_entry.get(name) != frozen_entry.get(name) for name in ("bytes", "sha256"))
        ):
            raise ValueError("IP replay requires the current managed native producer")
        verify_record("IP replay frozen application", frozen_entry, base_dir=path.parent)
        from msplatform.results.ip_continuation import (
            IP_FLIGHT_COMPLETION, continuation_protection_paths,
            require_resumable_ip_flight,
        )

        _bound_input(dict(enumerate(manifest["outputs"])), path.parent, path.parent / IP_FLIGHT_COMPLETION)
        require_resumable_ip_flight(path.parent)

        all_records = dict(enumerate([*manifest["inputs"].values(), *manifest["outputs"]]))
        for required in (
            path.parent / "inputs/resolved_model.json",
            path.parent / "results/simion_execution_batch_plan.json",
        ):
            _bound_input(all_records, path.parent, required)
        roots = continuation_protection_paths(path.parent)
        ancestors = [
            file_record(root / "run_manifest.json", "required_evidence") for root in roots if root != path.parent
        ]
        with guard_store_manifests(artifact_store, ancestors) as ancestor_assets:
            return _evaluate(
                source_profile=current["parameters"]["source_profile"],
                configuration_directory=request.configuration_directory,
                native_field_run=None,
                replay_source=dict(manifest_record=record, manifest=manifest,
                    source_store_root=str(artifact_store.root.resolve()),
                    required_source_assets=tuple(sorted(set(source_assets)|set(ancestor_assets)))),
                context=context,
                artifact_store=artifact_store,
                run_id=run_id,
            )
