"""Compose the independent OA–MR study with the existing native Store owner."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from functools import partial
from importlib.resources import files
import json
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.trajectory_recording import resolve_trajectory_recording
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import (
    current_managed_native_store,
    run_managed_stage,
    standalone_native_store,
)
from msplatform.execution.run_session import RunSession
from msplatform.execution.stage_sources import declare_stage_payload
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, validate_file_record
from msplatform.results.mr_batch_continuation import continuation_protection_projection
from msplatform.adapters.simion import oa_mr_transport as _native
from msplatform.io.manifest_records import verify_record

MODE = "oa_mr"
OPERATION_ID = "oa_mr"

_REQUIRED = (
    "run_id", "repository_root",
    "accelerator_component_contract_path", "accelerator_geometry_profile_id",
    "mirror_run_path", "stripe_run_path",
    "accelerator_provider_receipt_path", "composition_plan_path",
    "prism1_voltage_v", "prism2_voltage_v",
)
_OPTIONAL = {*_native._PATH_OPTIONS, *_native._VALUE_OPTIONS, *_native._SWITCH_OPTIONS, "inherited_host_resource_lease", "native_family_manifest"}


def _controller_path() -> Path:
    return (Path(str(files(__package__))) / "resources/oa_mr_continuous_stage.ps1").resolve(strict=True)


def _native_peak(request: Mapping[str, Any], contract: Mapping[str, Any], *, read_document) -> int:
    required = 0
    package = Path(str(files("msplatform"))).resolve(strict=True)
    selected_contract = request.get("contract_path") or str(
        package / "components/multi_reflection_tof/config/mr_physical_model_v2.json")
    names = [
        selected_contract, selected_contract, selected_contract, selected_contract,
        request["mirror_run_path"] + "/summary.json",
        request["stripe_run_path"] + "/summary.json",
        request["accelerator_provider_receipt_path"],
    ]
    provider = read_document(Path(request["accelerator_provider_receipt_path"]).resolve(strict=True))
    for key in ("provider_plan", "resolved_campaign"):
        names.append(provider[key]["path"])
    names.extend(str(package / relative) for relative in (
        "components/multi_reflection_tof/fixed_mirror_stripe_operating_point.py",
        "applications/oa_mr_trial.py", "applications/mr_batch_events.py",
        "applications/mr_bunch_source.py", "results/mr_bunch_source.py",
        "components/multi_reflection_tof/bunch_source.py",
        "components/multi_reflection_tof/bunch_timing.py",
        "contracts/source_phase_space.py", "adapters/simion/particle_source_wire.py",
        "adapters/simion/resources/mr_transport.lua",
        "adapters/simion/resources/voltage_waveforms.lua",
        "adapters/simion/resources/mirror_cycle_counter.lua",
        "adapters/simion/resources/mr_electrode_voltages.lua",
        "adapters/simion/resources/run_iob_flight.lua",
    ))
    for name in ("mirror_voltage_variation_path", "bunch_source_receipt_path"):
        if request.get(name):
            names.append(request[name])
    for name in names:
        if name:
            required += Path(name).resolve(strict=True).stat().st_size
    peak = max(required, 25 * 1024**2)
    peak += int(contract.get("output_budget_bytes", 0))
    return peak


def _completion_policy():
    from msplatform.adapters.simion import native_completion
    return native_completion


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"OA–MR request must be a JSON object: {path}")
    return value


def _request(path: Path) -> dict[str, Any]:
    request = _read(path)
    missing = [name for name in _REQUIRED if name not in request]
    unknown = sorted(set(request) - set(_REQUIRED) - _OPTIONAL)
    if missing or unknown:
        raise ValueError(f"OA–MR request fields differ; missing={missing}, unknown={unknown}")
    for name in _REQUIRED:
        if name not in {"prism1_voltage_v", "prism2_voltage_v"} and (
                not isinstance(request[name], str) or not request[name].strip()):
            raise ValueError(f"OA–MR request requires nonempty {name}")
    for name in _native._SWITCH_OPTIONS:
        if name in request and type(request[name]) is not bool:
            raise ValueError(f"OA–MR switch must be boolean: {name}")
    stripes = [request.get(name) for name in ('stripe1_voltage_v', 'stripe2_voltage_v')]
    if stripes != [None, None] and any(type(value) not in (int, float) or not math.isfinite(value) for value in stripes):
        raise ValueError('OA–MR stripe voltage overrides require two finite voltages')
    if request.get('field_binding_path'):
        if 'native_family_manifest' in request:
            raise ValueError('Static field binding cannot consume a native family manifest')
    elif 'native_family_manifest' not in request:
        raise ValueError('Native OA-MR flight requires an explicit native_family_manifest')
    if 'native_family_manifest' in request:
        validate_file_record(request['native_family_manifest'], 'native family producer manifest')
    lease = request.get("inherited_host_resource_lease")
    if lease is not None and not isinstance(lease, Mapping):
        raise ValueError("inherited_host_resource_lease must be an object")
    return request


def _guard_request_sources(stack: ExitStack, request: Mapping[str, Any]) -> None:
    """Bind small scientific authorities for the whole native controller lifetime."""
    def hold(path):
        target = Path(path).resolve(strict=True)
        record = file_record(target, "required_evidence")
        stack.enter_context(guarded_file_identity(target, expected_bytes=record["bytes"],
                                                  expected_sha256=record["sha256"]))
    for name in (
        "accelerator_provider_receipt_path", "composition_plan_path", "contract_path",
        "accelerator_pulse_schedule_path", "mirror_voltage_variation_path",
        "bunch_source_receipt_path", "local_scope_path", "native_system_runtime_bundle_path",
    ):
        if request.get(name):
            hold(request[name])
    for name in ("mirror_run_path", "stripe_run_path"):
        hold(Path(request[name]) / "summary.json")
        hold(Path(request[name]) / "run_manifest.json")
    receipt = Path(request["accelerator_provider_receipt_path"]).resolve(strict=True)
    provider = _read(receipt)
    hold(receipt.parent.parent / "run_manifest.json")
    for name in ("provider_plan", "resolved_campaign"):
        hold(provider[name]["path"])
    if request.get("bunch_source_receipt_path"):
        bunch = _read(Path(request["bunch_source_receipt_path"]))
        for name in ("state_table", "fly2"):
            if bunch.get(name, {}).get("path"):
                hold(bunch[name]["path"])
    if not request.get("field_binding_path"):
        bank_run = Path(request["native_corridor_bank_run_path"])
        hold(bank_run / "run_manifest.json")
        publication_path = bank_run / "results/pa_family_cache_publication.json"
        publication = _read(publication_path.resolve(strict=True))
        hold(publication_path)
        hold(Path(publication["generation_directory"]) / "cache_manifest.json")


def _hold_native_accelerator(stack: ExitStack, store, request, runtime_receipt, *,
                             claim_id_sink):
    """Hold the exact OA checkpoint selected by this native runtime bundle."""
    from msplatform.applications.oa_focus_controller import hold_focus_runtime_checkpoint
    from msplatform.applications.oa_mr_runtime import resolve_native_system_runtime_bundle
    from msplatform.execution.native_source_guard import guard_scientific_store_evidence

    bundle_path = request.get('native_system_runtime_bundle_path')
    if not bundle_path:
        raise ValueError('Native OA–MR flight requires a native system runtime bundle')
    bundle_path = Path(bundle_path)
    selected = resolve_native_system_runtime_bundle(bundle_path, native_corridor_runtime_receipt=runtime_receipt)
    receipt_path = selected['accelerator']
    if receipt_path != receipt_path.parent.parent / 'results/mrtof_runtime_receipt.json':
        raise ValueError('Native OA–MR accelerator must select the canonical OA provider receipt')
    manifest_path = receipt_path.parent.parent / 'run_manifest.json'
    manifest, hold = stack.enter_context(guard_scientific_store_evidence(
        store, file_record(manifest_path, 'required_evidence')))
    if (manifest.get('project'), manifest.get('mode')) != ('orthogonal_accelerator', 'component_focus_mr_handoff'):
        raise ValueError('Native OA–MR accelerator receipt has a different Store producer')
    outputs = [record for record in manifest['outputs']
               if Path(record['path']) == receipt_path and record.get('retention_role') == 'required_evidence']
    if len(outputs) != 1:
        raise ValueError('Native OA–MR accelerator receipt is not a unique sealed provider output')
    hold(outputs, outputs_only=True)
    # Match the claimed bytes to the already guarded bundle, not a substitute
    # receipt at the same path. The trial release/campaign is not the PA source.
    entry = next(item for item in _read(bundle_path)['components'] if item['role'] == 'accelerator')
    provider = _read(receipt_path)
    family = provider['pa_family']
    declaration = entry.get('provider_pa_family')
    trial = _read(Path(request['accelerator_provider_receipt_path']))['pa_family']
    keys = ('cache_key', 'generation_sha256')
    if (outputs[0]['sha256'].upper() != entry['provider_receipt_sha256'].upper()
            or not isinstance(declaration, Mapping) or not isinstance(trial, Mapping)
            or any(family[key] != declaration.get(key) or family[key] != trial.get(key) for key in keys)):
        raise ValueError('Native OA–MR accelerator differs from the declared OA PA family')
    private = provider['private_runtime_checkpoint']
    checkpoint = validate_file_record(dict(private['checkpoint'], exists=True), 'OA accelerator checkpoint')
    checkpoint_path = Path(checkpoint['path'])
    stack.enter_context(guarded_file_identity(checkpoint_path, expected_bytes=checkpoint['bytes'],
                                              expected_sha256=checkpoint['sha256']))
    origin, members = stack.enter_context(hold_focus_runtime_checkpoint(
        store, checkpoint_path, cache_key=family['cache_key'], generation_sha256=family['generation_sha256'],
        electrode_count=len(provider['standalone_response_bank']['response_ids']),
        defer_member_verification=True, claim_id_sink=claim_id_sink))
    controller = Path(members[0]['path'])
    if (private.get('member_count') != len(members)
            or Path(private['controller_path']).resolve(strict=True) != controller
            or Path(private['directory']).resolve(strict=True) != controller.parent):
        raise ValueError('Native OA–MR accelerator runtime path differs from the authenticated PA members')
    from msplatform.execution.native_source_guard import registered_store_stage

    producer_manifest = file_record(origin.parent.parent / 'run_manifest.json', 'required_evidence')
    _, original_asset_id, _ = registered_store_stage(store, producer_manifest)
    return dict(schema_version=1, provider=outputs[0], checkpoint=checkpoint, members=members), original_asset_id


def _guard_static_sources(stack: ExitStack, binding_path: Path) -> dict[str, Any]:
    """Hold the same sealed static field and response layers used by the controller."""
    from msplatform.applications.static_field_binding import load_binding
    binding = load_binding(binding_path.resolve(strict=True))
    mode = binding.get("mode", "comsol_static_scalar_v")
    paths = {binding_path.resolve()}

    def add(value):
        if value:
            paths.add(Path(value).resolve(strict=True))

    def add_component(component):
        for value in component.get("sources", {}).values():
            if value is not None:
                add(value)
        if mode == "native_static_pa":
            add(component.get("manifest"))
        else:
            add(component.get("export_manifest"))
        for window in component.get("refinement_windows", []):
            for value in window.get("sources", {}).values():
                if value is not None:
                    add(value)
            add(window.get("manifest") if mode == "native_static_pa" else window.get("export_manifest"))

    add_component(binding)
    add(binding.get("collision_geometry"))
    for instance in binding.get("instances", []):
        add(instance.get("pa_path"))
        add(instance.get("manifest"))
    for term in binding.get("response_terms", []):
        add(term.get("binding_path"))
        add_component(term["binding"])
    for path in sorted(paths, key=str):
        stack.enter_context(guarded_file_identity(path))
    return binding


def _typed_scalar_pa_budget(binding: Mapping[str, Any]) -> int:
    """Count only live private SIMION projections, not the canonical field assets."""
    from math import prod

    from msplatform.adapters.simion.lua_serialization import managed_scalar_groups
    from msplatform.adapters.simion.scalar_pa_payload import HEADER

    if binding.get("scalar_grid_format") is None:
        raise ValueError("OA–MR private scalar lowering requires the canonical HDF5 binding")
    maximum = (1 << 63) - 1
    total = 0
    for _, levels in managed_scalar_groups(binding):
        for level in levels:
            dimensions = level["grid"]["dimensions"]
            if (len(dimensions) != 3
                    or any(type(value) is not int or not 1 <= value <= (1 << 31) - 1
                           for value in dimensions)):
                raise ValueError("OA–MR private scalar lowering dimensions must be positive exact PA integers")
            pair_bytes = 2 * (HEADER.size + 8 * prod(dimensions))
            if pair_bytes > maximum - total:
                raise ValueError("OA–MR private scalar lowering byte budget exceeds signed int64")
            total += pair_bytes
    return total


def _lower_typed_scalar_runtime(session: RunSession, binding: Mapping[str, Any], binding_path: Path):
    from msplatform.adapters.simion.lua_serialization import managed_scalar_groups, managed_scalar_slots
    from msplatform.adapters.simion.scalar_pa_payload import lower_scalar_grid_to_private_pa

    _typed_scalar_pa_budget(binding)
    groups = managed_scalar_groups(binding)
    slots = managed_scalar_slots(groups)
    root = session.native_work_directory() / "oa_mr_scalar"
    root.mkdir()
    levels = []
    private_records = []
    for slot in slots:
        level = groups[slot["term_index"]][1][slot["level_index"]]
        directory = root / f"{slot['index']:03d}"
        directory.mkdir()
        source = level["records"]["scalar_grid"]
        records = lower_scalar_grid_to_private_pa(
            source, grid=level["grid"], sample_role=level["scalar_grid_role"],
            mask_sha256=level["mask_sha256"], directory=directory,
        )
        levels.append(dict(slot, **records))
        private_records.extend(records.values())
    descriptor = root / "transport.json"
    payload = dict(schema_version=1, role="oa_mr_private_scalar_transport",
                   run_id=session.run_id, binding_sha256=file_record(binding_path, "required_evidence")["sha256"],
                   levels=levels)
    with descriptor.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, allow_nan=False)
    descriptor_record = file_record(descriptor, "required_evidence")
    return descriptor_record, tuple(private_records)


def _confirm_private_scalar_stop(session: RunSession, descriptor: Mapping[str, Any]) -> None:
    receipt = Path(descriptor["path"]).with_name("writers_stopped.json")
    expected = dict(schema_version=1, role="oa_mr_private_scalar_writers_stopped",
                    run_id=session.run_id, transport_sha256=descriptor["sha256"])
    try:
        if receipt.is_symlink() or _read(receipt) != expected or not session.writers_stopped:
            raise ValueError("OA–MR private scalar stopped receipt does not match the launched controller")
    except BaseException:
        if session.writers_stopped:
            session.mark_native_work_writer_uncertain(True)
        raise


def _guard_continuation(stack: ExitStack, parent: Path, *, native_family_manifest=None) -> None:
    before = continuation_protection_projection(parent.resolve(strict=True))
    if native_family_manifest is not None:
        manifest = _read(parent/'run_manifest.json')
        record = validate_file_record(manifest.get('inputs', {}).get('native_family_binding'),
            'continuation native family binding')
        expected = parent.resolve(strict=True)/'inputs/native_family_binding.json'
        if Path(record['path']).resolve(strict=True) != expected:
            raise ValueError('Continuation native family binding is not its canonical frozen input')
        stack.enter_context(guarded_file_identity(expected, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        prior = validate_file_record(_read(expected).get('producer_manifest'), 'continuation family producer')
        if any(prior[key] != native_family_manifest[key] for key in ('path', 'bytes', 'sha256')):
            raise ValueError('Continuation must retain its exact native family producer')
    manifests = before["manifests"]
    for name, expected in manifests.items():
        path = Path(name).resolve(strict=True)
        record = file_record(path, "required_evidence")
        if record["sha256"].lower() != expected.lower():
            raise ValueError("Continuation manifest identity differs before Store admission")
        stack.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"],
                                                  expected_sha256=record["sha256"]))
    for name in before["files"]:
        stack.enter_context(guarded_file_identity(Path(name).resolve(strict=True)))
    after = continuation_protection_projection(parent.resolve(strict=True))
    if before != after:
        raise ValueError("Continuation protection projection changed during Store admission")


def _retain_native_gui_sources(session, request, store, accelerator_admission, accelerator_asset_id,
                               native_family_binding=None):
    """Keep the original fields through and beyond publication of a retained workbench."""
    receipt_path = session.artifact_run_dir / 'results/gui_workbench_receipt.json'
    if accelerator_asset_id is None or not receipt_path.is_file():
        return
    scope = current_managed_native_store()
    if scope is None or not scope['retain_source_assets']:
        return
    if scope['store'] is not store:
        raise ValueError('Retained native workbench requires the publishing Store')
    receipt = _read(receipt_path)
    if (receipt.get('role'), receipt.get('status')) != ('simion_gui_review_workbench', 'success'):
        raise ValueError('Retained native workbench receipt is not successful')
    if Path(receipt['source_accelerator_pa']) != Path(accelerator_admission['members'][0]['path']):
        raise ValueError('Retained native workbench changed its admitted accelerator source')

    from msplatform.execution.native_source_guard import registered_store_stage

    bundle = _read(Path(request['native_system_runtime_bundle_path']))
    dependencies = {item['role']: item for item in receipt['pa_dependencies']}
    asset_ids = {accelerator_asset_id}
    with ExitStack() as pending:
        if native_family_binding is not None:
            _, mr_asset_id, _ = registered_store_stage(store, native_family_binding['producer_manifest'])
            asset_ids.add(mr_asset_id)
            pending.enter_context(store.claim(mr_asset_id))
        for entry in bundle['components']:
            role = entry['role']
            if role not in ('global_fallback', 'detector'):
                continue
            pa_path = Path(entry['pa_path']).resolve(strict=True)
            dependency = dependencies[role]
            if (Path(dependency['path']).resolve(strict=True) != pa_path
                    or dependency['source'] != entry):
                raise ValueError('Retained native workbench changed its admitted ' + role + ' source')
            if not pa_path.is_relative_to(store.root):
                continue  # Explicit external dependency stays in the GUI receipt.
            manifest = file_record(Path(entry['source_manifest_path']), 'required_evidence')
            _, identity, _ = registered_store_stage(store, manifest)
            if manifest['sha256'].upper() != entry['source_manifest_sha256'].upper():
                raise ValueError('Retained native workbench changed its source manifest')
            asset, records = pending.enter_context(store.claim_with_records(identity))
            selected = records.get(pa_path.relative_to(asset).as_posix()) if pa_path.is_relative_to(asset) else None
            if (not selected or selected['bytes'] != entry['bytes']
                    or selected['sha256'].upper() != entry['sha256'].upper()):
                raise ValueError('Retained native workbench field is not its Store producer output')
            asset_ids.add(identity)
        # Bridge the original PA until the parent can commit its durable reference.
        pending.enter_context(store.claim(accelerator_asset_id))
        scope['lifetime'].enter_context(pending.pop_all())
    scope['required_source_assets'].update(asset_ids)


def _execute(session: RunSession, *, artifact_store: Any, request: Mapping[str, Any],
             request_record: Mapping[str, Any], controller_record: Mapping[str, Any],
             retention: Mapping[str, Any], committed_new_bytes: int,
             transport_record: Mapping[str, Any], wire_record: Mapping[str, Any], native_family_binding=None,
             accelerator_admission=None, accelerator_claim_ids=(), accelerator_asset_id=None,
             typed_scalar_binding=None) -> dict[str, Any]:
    try:
        frozen_request = freeze_file(Path(request_record["path"]),
            session.input_dir / "oa_mr_request.json", retention_role="required_evidence")
        session.add_input("oa_mr_request", frozen_request)
        frozen_controller = freeze_file(Path(controller_record["path"]),
            session.input_dir / "oa_mr_controller.ps1", retention_role="required_evidence")
        if any(frozen_controller[name] != controller_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen OA–MR controller differs from its admitted source")
        session.add_input("oa_mr_controller", frozen_controller)
        frozen_transport = freeze_file(Path(transport_record["path"]),
            session.input_dir / "oa_mr_transport.ps1", retention_role="required_evidence")
        if any(frozen_transport[name] != transport_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen OA–MR transport differs from its admitted source")
        session.add_input("oa_mr_transport", frozen_transport)
        frozen_wire = freeze_file(Path(wire_record["path"]),
            session.input_dir / "oa_mr_native_wire.py", retention_role="required_evidence")
        if any(frozen_wire[name] != wire_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen OA-MR native wire differs from its admitted source")
        session.add_input("oa_mr_native_wire", frozen_wire)
        arguments = ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(controller_record["path"]),
                     "-RunId", session.run_id, "-PythonExe", str(session.context.python_executable),
                     "-RepoRoot", request["repository_root"]]
        arguments.extend(_native._controller_arguments(request))
        if (simion := session.context.tools.get("simion")) is not None:
            arguments.extend(("-SimionExe", str(simion)))
        binding_record = None
        if native_family_binding is not None:
            from msplatform.execution.recorded_file_removal import write_json_atomic
            binding_path = session.declare_file(session.input_dir/'native_family_binding.json', 'required_evidence')
            write_json_atomic(binding_path, native_family_binding)
            binding_record = file_record(binding_path, 'required_evidence')
            session.add_input('native_family_binding', binding_record)
            arguments.extend(('-NativeFamilyBindingPath', str(binding_path)))
        admission_record = None
        if accelerator_admission is not None:
            admission_path = session.declare_file(session.input_dir / 'oa_accelerator_admission.json', 'required_evidence')
            admission_path.write_text(json.dumps(accelerator_admission, allow_nan=False) + '\n', encoding='utf-8')
            admission_record = file_record(admission_path, 'required_evidence')
            session.add_input('oa_accelerator_admission', admission_record)
            arguments.extend(('-AcceleratorAdmissionPath', str(admission_path),
                              '-AcceleratorAdmissionSha256', admission_record['sha256']))
        environment = {
            "MASS_SPECTROMETRY_OA_MR_CAPACITY_JSON": json.dumps(session.capacity_session, default=str),
            "MASS_SPECTROMETRY_OA_MR_ARTIFACT_STORE_ROOT": str(artifact_store.root),
            "MASS_SPECTROMETRY_OA_MR_RETENTION_JSON": json.dumps(retention),
        }
        private_descriptor = None
        private_records = ()
        if typed_scalar_binding is not None:
            private_descriptor, private_records = _lower_typed_scalar_runtime(
                session, typed_scalar_binding, Path(request["field_binding_path"]).resolve(strict=True))
            arguments.extend(("-PrivateScalarTransportSha256", private_descriptor["sha256"]))
        from msplatform.execution.native_artifact_controls import protect_native_source_claims
        with ExitStack() as live_process_guards:
            live_process_guards.enter_context(protect_native_source_claims(artifact_store, accelerator_claim_ids))
            if private_descriptor is not None:
                for private_record in (private_descriptor, *private_records):
                    live_process_guards.enter_context(guarded_file_identity(Path(private_record["path"]),
                        expected_bytes=private_record["bytes"], expected_sha256=private_record["sha256"]))
            try:
                receipt = session.run_process(OPERATION_ID,
                    executable=session.context.powershell_executable, arguments=arguments,
                    role="SIMION", stage="mrtof_flight",
                    limits={"transient_run_directory_bytes": committed_new_bytes},
                    environment=environment,
                    **({"run_in_native_work": True} if private_descriptor is not None else {}),
                    immutable_input_records=(request_record, controller_record, transport_record, wire_record,
                        frozen_request, frozen_controller, frozen_transport, frozen_wire,
                        *(record for record in (binding_record, admission_record) if record is not None)))
            except BaseException as process_error:
                if private_descriptor is not None:
                    try:
                        _confirm_private_scalar_stop(session, private_descriptor)
                    except BaseException as stop_error:
                        process_error.add_note("OA–MR private scalar work retained: " + repr(stop_error))
                raise
            if private_descriptor is not None:
                _confirm_private_scalar_stop(session, private_descriptor)
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("OA–MR scientific controller failed; see its frozen summary and logs")
        summary_path = session.artifact_run_dir / "summary.json"
        summary = _read(summary_path)
        if summary.get("role") != "mrtof_finite_3d_two_prism_voltage_trial" or summary.get("status") != "success":
            raise ValueError("OA–MR controller did not publish its scientific success summary")
        outputs = declare_stage_payload(session, declare_path_inputs=True)
        _retain_native_gui_sources(session, request, artifact_store, accelerator_admission,
                                   accelerator_asset_id, native_family_binding)
        return dict(status="success", summary=summary,
            output_paths=outputs, required_output_paths=[summary_path],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = declare_stage_payload(session, declare_path_inputs=True)
        except BaseException as secondary:
            failure.add_note(f"OA–MR failure evidence selection failed: {secondary!r}")
        raise


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("OA–MR Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("OA–MR native stage asset_id: " + str(asset_id))


def _run_oa_mr(*, context: ExecutionContext, artifact_store: Any, request_path: Path) -> dict[str, Any]:
    """Run one independent OA–MR native study under an explicit ArtifactStore."""
    request_path = Path(request_path).resolve(strict=True)
    request_record = file_record(request_path, "required_evidence")
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(request_path,
            expected_bytes=request_record["bytes"], expected_sha256=request_record["sha256"]))
        request = _request(request_path)
        _guard_request_sources(guards, request)
        typed_scalar_binding = None
        if request.get("field_binding_path"):
            field_binding = _guard_static_sources(guards, Path(request["field_binding_path"]))
            if "scalar_grid_format" in field_binding:
                if request.get("retain_gui_workbench"):
                    raise ValueError("Retained GUI reopening for typed OA–MR static fields is not yet qualified")
                typed_scalar_binding = field_binding
        if request.get("batch_continuation_run_path"):
            _guard_continuation(guards, Path(request["batch_continuation_run_path"]),
                native_family_manifest=request.get("native_family_manifest"))
        contract_path = Path(request.get("contract_path") or
            Path(str(files("msplatform.components.multi_reflection_tof"))) / "config/mr_physical_model_v2.json")
        model_input = read_current_physical_model(contract_path)
        guards.enter_context(guarded_file_identity(contract_path,
            expected_bytes=model_input.source_record["bytes"], expected_sha256=model_input.source_record["sha256"]))
        contract_document = model_input.document
        recording = resolve_trajectory_recording(contract_document) or {
            "retention_class": "compact", "reason": "", "output_budget_bytes": 0}
        retention = {"policy_version": 1, "class": recording["retention_class"],
                     "reason": recording.get("reason") or None}
        committed = _native_peak(request, recording, read_document=_read)
        if typed_scalar_binding is not None:
            committed += _typed_scalar_pa_budget(typed_scalar_binding)
            if committed > (1 << 63) - 1:
                raise ValueError("OA–MR native and private scalar byte budget exceeds signed int64")
        controller = _controller_path()
        controller_record = file_record(controller, "required_evidence")
        transport_record = file_record(_native.transport_path(), "required_evidence")
        wire_record = file_record(Path(_native.__file__).resolve(), "required_evidence")
        for record in (controller_record, transport_record, wire_record):
            guards.enter_context(guarded_file_identity(Path(record["path"]),
                expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        commitment = [request_record, file_record(contract_path, "required_evidence"), controller_record, transport_record, wire_record]
        if request.get("field_binding_path"):
            commitment.append(file_record(Path(request["field_binding_path"]).resolve(strict=True), "required_evidence"))
        scope = None
        parent = current_managed_native_store()
        if parent is not None and parent['store'] is not artifact_store:
            raise ValueError('OA–MR child must use the active parent Store')
        owner = (nullcontext() if parent is not None else standalone_native_store(
            artifact_store, task_key='oa-mr:' + request['run_id'], budget=committed))
        try:
            with owner as active:
                scope = parent if parent is not None else active
                native_family_binding = None
                accelerator_admission = None
                accelerator_claim_ids = []
                accelerator_asset_id = None
                if not request.get('field_binding_path'):
                    from msplatform.applications.mr_native_family import hold_native_family
                    publication = _read(Path(request['native_corridor_bank_run_path'])/'results/pa_family_cache_publication.json')
                    native_family_binding = guards.enter_context(hold_native_family(artifact_store,
                        request['native_family_manifest'], cache_key=publication['cache_key'],
                        generation_sha256=publication['generation_sha256']))
                    native_family_binding = dict(native_family_binding,
                        runtime_receipt=_read(Path(native_family_binding['family_receipt']['path']))['runtime_receipt'])
                    commitment.extend((request['native_family_manifest'], native_family_binding['family_receipt']))
                    if request.get('batch_continuation_run_path'):
                        # No PA bytes are consumed until the one continuation plan needs
                        # native work. A cold-only merge does not require PA admission.
                        with ExitStack() as pending:
                            try:
                                accelerator_admission, accelerator_asset_id = _hold_native_accelerator(
                                    pending, artifact_store, request, native_family_binding['runtime_receipt'],
                                    claim_id_sink=accelerator_claim_ids.append)
                            except (KeyError, FileNotFoundError, ValueError) as error:
                                accelerator_claim_ids.clear()
                                accelerator_admission = dict(schema_version=1, reason=str(error))
                            else:
                                guards.enter_context(pending.pop_all())
                    else:
                        accelerator_admission, accelerator_asset_id = _hold_native_accelerator(
                            guards, artifact_store, request, native_family_binding['runtime_receipt'],
                            claim_id_sink=accelerator_claim_ids.append)
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project="instrument_assembly", mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=request["run_id"],
                        payload=dict(workflow=MODE, request=_request_locator(request_path)),
                        committed_new_bytes=committed, commitment_inputs=commitment,
                        retention=retention, expected_operation_ids=(OPERATION_ID,),
                        operation_dependencies={},
                        action=partial(_execute, artifact_store=artifact_store, request=request, request_record=request_record,
                            controller_record=controller_record, retention=retention,
                            committed_new_bytes=committed, transport_record=transport_record, wire_record=wire_record,
                            native_family_binding=native_family_binding, accelerator_admission=accelerator_admission,
                            accelerator_claim_ids=tuple(accelerator_claim_ids), accelerator_asset_id=accelerator_asset_id,
                            typed_scalar_binding=typed_scalar_binding),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    if parent is None:
                        scope['reported_status'] = result['status']
                except BaseException as failure:
                    if parent is None:
                        scope['reported_status'] = 'failed'
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        return dict(result, run_id=request['run_id'], store_run_id=scope['parent_run_id'],
                    store_run_path=(str(scope['published_path']) if scope['published_path'] is not None else None),
                    native_stage_asset_ids=list(scope['produced']))


def _request_locator(path: Path) -> str:
    """Return the admitted original request locator for run metadata."""
    return str(path.resolve())


def execute(request, *, context: ExecutionContext, artifact_store: Any):
    """Consume the exact admitted scientific request through the sole Store action."""
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
    if type(request) is not OaMrContinuousFlightRequest:
        raise TypeError("expected OaMrContinuousFlightRequest")
    verify_record("OA–MR scientific request", request.request)
    return _run_oa_mr(context=context, artifact_store=artifact_store,
                      request_path=Path(request.request["path"]))
