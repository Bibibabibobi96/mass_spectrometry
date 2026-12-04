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
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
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


def _guard_static_sources(stack: ExitStack, binding_path: Path) -> None:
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
    inputs = set()
    from msplatform.io.manifest_records import record_path
    for value in config.get("inputs", {}).values():
        if isinstance(value, Mapping) and "path" in value:
            inputs.add(record_path(value, base_dir=session.artifact_run_dir))
        elif isinstance(value, str):
            path = Path(value)
            inputs.add(path.resolve() if path.is_absolute() else (session.artifact_run_dir / value).resolve())
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}
            and path.resolve() not in inputs]


def _execute(session: RunSession, *, artifact_store: Any, request: Mapping[str, Any],
             request_record: Mapping[str, Any], controller_record: Mapping[str, Any],
             retention: Mapping[str, Any], committed_new_bytes: int,
             transport_record: Mapping[str, Any], wire_record: Mapping[str, Any], native_family_binding=None) -> dict[str, Any]:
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
        binding_record = None
        if native_family_binding is not None:
            from msplatform.execution.recorded_file_removal import write_json_atomic
            binding_path = session.declare_file(session.input_dir/'native_family_binding.json', 'required_evidence')
            write_json_atomic(binding_path, native_family_binding)
            binding_record = file_record(binding_path, 'required_evidence')
            session.add_input('native_family_binding', binding_record)
            arguments.extend(('-NativeFamilyBindingPath', str(binding_path)))
        environment = {
            "MASS_SPECTROMETRY_OA_MR_CAPACITY_JSON": json.dumps(session.capacity_session, default=str),
            "MASS_SPECTROMETRY_OA_MR_ARTIFACT_STORE_ROOT": str(artifact_store.root),
            "MASS_SPECTROMETRY_OA_MR_RETENTION_JSON": json.dumps(retention),
        }
        receipt = session.run_process(OPERATION_ID,
            executable=session.context.powershell_executable, arguments=arguments,
            role="SIMION", stage="mrtof_flight",
            limits={"transient_run_directory_bytes": committed_new_bytes},
            environment=environment,
            immutable_input_records=(request_record, controller_record, transport_record, wire_record, frozen_request, frozen_controller, frozen_transport, frozen_wire, *([binding_record] if binding_record else [])))
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("OA–MR scientific controller failed; see its frozen summary and logs")
        summary_path = session.artifact_run_dir / "summary.json"
        summary = _read(summary_path)
        if summary.get("role") != "mrtof_finite_3d_two_prism_voltage_trial" or summary.get("status") != "success":
            raise ValueError("OA–MR controller did not publish its scientific success summary")
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary,
            output_paths=outputs, required_output_paths=[summary_path],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = _declare_payload(session)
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
        if request.get("field_binding_path"):
            _guard_static_sources(guards, Path(request["field_binding_path"]))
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
        committed = _native._native_peak(request, recording, read_document=_read)
        controller = _native._controller_path()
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
                if not request.get('field_binding_path'):
                    from msplatform.applications.mr_native_family import hold_native_family
                    publication = _read(Path(request['native_corridor_bank_run_path'])/'results/pa_family_cache_publication.json')
                    native_family_binding = guards.enter_context(hold_native_family(artifact_store,
                        request['native_family_manifest'], cache_key=publication['cache_key'],
                        generation_sha256=publication['generation_sha256']))
                    native_family_binding = dict(native_family_binding,
                        runtime_receipt=_read(Path(native_family_binding['family_receipt']['path']))['runtime_receipt'])
                    commitment.extend((request['native_family_manifest'], native_family_binding['family_receipt']))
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
                            native_family_binding=native_family_binding),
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
