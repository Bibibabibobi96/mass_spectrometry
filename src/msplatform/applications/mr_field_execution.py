"""Execute one explicitly selected MR field provider in the active Store scope."""
from __future__ import annotations

from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, Mapping
import csv
import json
import math
import re

from msplatform.execution import powershell_action as _powershell
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.io.file_identity import guarded_file_identity, publish_new_file
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.io.strict_json import load_json_object


_CROP_COLUMNS = (
    "stage", "kind", "index", "x_grid", "y_grid", "z_grid", "node_potential_v",
    "electrode", "potential_vc_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm",
    "surface_x", "surface_y", "surface_z",
)


def _read_crop_samples(wire, receipt):
    """Decode the ordered native witness without changing missing observations to zero."""
    import pyarrow as pa

    probes, surfaces = (receipt.get(name) for name in ("retained_sample_count", "fractional_witness_count"))
    if probes != 56 or type(probes) is not int or type(surfaces) is not int or surfaces < 0:
        raise ValueError("Invalid MR crop witness census")
    with wire.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        if tuple(next(reader, ())) != _CROP_COLUMNS:
            raise ValueError("Invalid MR crop witness header")
        rows = []
        for raw in reader:
            if len(raw) != len(_CROP_COLUMNS) or len(rows) >= 218 + 2 * surfaces:
                raise ValueError("Invalid MR crop witness row")
            stage, kind = raw[:2]
            indices = [int(value) for value in raw[2:6]]
            if raw[7] not in ("true", "false"):
                raise ValueError("Invalid MR crop electrode flag")
            values = [None if value == "" else float(value) for value in (raw[6], *raw[8:])]
            if values[0] is None or any(value is not None and not math.isfinite(value) for value in values):
                raise ValueError("Invalid MR crop sample value")
            fields = values[1:5]
            if any(value is None for value in fields) and any(value is not None for value in fields):
                raise ValueError("Incomplete MR crop field vector")
            rows.append((stage, kind, *indices, values[0], raw[7] == "true", *values[1:]))
    expected = [("full_solved", "original_face", i) for i in range(1, 51)]
    expected += [("before_crop", "retained_node" if i <= 50 else "mirror_interior", i) for i in range(1, 57)]
    for stage in ("after_crop", "after_reload"):
        expected.extend((stage, "retained_sample", i) for i in range(1, 57))
        expected.extend((stage, "fractional_witness", i) for i in range(1, surfaces + 1))
    if [row[:3] for row in rows] != expected:
        raise ValueError("Invalid MR crop witness phase/index order")
    for start in (106, 162 + surfaces):
        if [row[3:] for row in rows[start:start + 56]] != [row[3:] for row in rows[50:106]]:
            raise ValueError("MR crop before/after/reload probe differs")
    # Native fractional witnesses assert retained grid coordinates and surface
    # fractions; their separately recorded node potential/flag aren't that check.
    cropped_surface = [row[3:6] + row[12:15] for row in rows[162:162 + surfaces]]
    reloaded_surface = [row[3:6] + row[12:15] for row in rows[218 + surfaces:]]
    if cropped_surface != reloaded_surface:
        raise ValueError("MR crop after/reload fractional witness differs")
    types = (pa.string(), pa.string(), *(pa.int64() for _ in range(4)), pa.float64(), pa.bool_(),
             *(pa.float64() for _ in range(7)))
    schema = pa.schema([pa.field(name, dtype, nullable=i >= 8)
                        for i, (name, dtype) in enumerate(zip(_CROP_COLUMNS, types, strict=True))],
                       metadata={b"msplatform.kind": b"mr_native_crop_samples_v1"})
    return pa.Table.from_pylist([dict(zip(_CROP_COLUMNS, row, strict=True)) for row in rows], schema=schema)


def _crop_action(session, *, crop_labels, **action):
    """Bind MR crop witnesses only after the actual native host owner released."""
    from pyarrow.parquet import write_table
    from msplatform.execution.recorded_file_removal import write_json_atomic

    if any(not isinstance(label, str) or re.fullmatch(r"[a-z][a-z0-9_]*", label) is None for label in crop_labels):
        raise ValueError("Invalid MR crop level labels")
    work = session.native_work_directory()
    stop_path = work / "crop_writer_stopped.json"

    def accept_stop():
        if not stop_path.is_file() or stop_path.is_symlink() or load_json_object(stop_path) != {
            "schema_version": 1, "role": "mr_crop_writer_stopped", "run_id": session.run_id
        }:
            raise ValueError("MR crop writer stop receipt is missing or invalid")
        session.mark_native_work_writer_uncertain(False)

    session.mark_native_work_writer_uncertain(True)
    try:
        summary = _powershell.invoke(session, **dict(action, arguments={
            **action["arguments"], "PrivateCropWork": str(work)
        }))
    except BaseException as failure:
        try:
            accept_stop()
            session.discard_native_work()
        except BaseException as cleanup:
            failure.add_note("MR crop scratch retained: " + str(cleanup))
        raise
    accept_stop()
    try:
        status = summary.get("status")
        if status not in {"success", "failed"}:
            raise ValueError("Invalid MR crop action status")
        if status == "success":
            completed = {label for label, item in summary["levels"].items() if item.get("crop_completed") is True}
            if completed != set(crop_labels):
                raise ValueError("MR completed crop levels differ from the selected plan")
            tables = {}
            for label in crop_labels:
                wire = work / f"{label}_crop_samples.csv"
                receipt = load_json_object(session.result_dir / f"{label}_crop_receipt.json")
                if wire.is_symlink() or receipt.get("status") != "PASS" or receipt.get("refine_after_crop") is not False:
                    raise ValueError("MR crop witness lacks the current successful native receipt")
                tables[label] = _read_crop_samples(wire, receipt)
            pending = {}
            for label, table in tables.items():
                temporary = work / f"{label}_crop_samples.parquet"
                write_table(table, temporary)
                pending[label] = temporary
            records = {}
            for label, temporary in pending.items():
                target = session.declare_file(session.result_dir / temporary.name, "required_evidence")
                publish_new_file(temporary, target)
                records[label] = file_record(target, "required_evidence",
                                             recorded_path=Path("results") / target.name)
            summary["crop_witnesses"] = records
            write_json_atomic(session.artifact_run_dir / "summary.json", summary)
        return _powershell.result(session, summary, "failed" if status == "failed" else "success", include_all=True)
    finally:
        session.discard_native_work()


def _corridor_action(session, *, request_path, compiled_plan, **action):
    """Own the whole stopped-writer scalar transfer, including every local window."""
    from msplatform.adapters.comsol.native_execution import observe_private_comsol_writer, validate_stopped_cold_launcher
    from msplatform.applications import mr_corridor_field

    mr_corridor_field.prepare(request_path, session.artifact_run_dir,
        repository_root=session.context.workspace, runner_path=action["script"],
        managed_session=session, compiled_plan=compiled_plan)
    prepared = [file_record(session.input_dir / name, "required_evidence")
                for name in ("request.json", "plan.json", "run_corridor_field_provider.ps1")]
    work = session.native_work_directory()
    completion = session.input_dir / "corridor.launcher.json"
    closeout_error = None

    def finish():
        nonlocal closeout_error
        if not completion.is_file():
            return  # The process error must survive pre-launch failure.
        try:
            validate_stopped_cold_launcher(completion, session.run_id)
            mr_corridor_field.finalize(session.artifact_run_dir, private_work=work, managed_session=session)
        except (OSError, KeyError, ValueError) as error:
            closeout_error = error

    try:
        with observe_private_comsol_writer(session, completion):
            try:
                summary = _powershell.invoke(session, **dict(action, arguments={
                    **action["arguments"], "PrivateScalarWork": str(work), "ManagedPrepared": True,
                }, source_records=[*action["source_records"], *prepared], after_process=finish))
            except BaseException as error:
                if closeout_error is not None:
                    error.add_note(f"Corridor closeout also failed: {closeout_error}")
                raise
            if closeout_error is not None:
                raise closeout_error
        status = summary["status"]
        value = _powershell.result(session, summary, status, include_all=True)
        if status == "success":
            target = session.input_dir / "field_samples.h5"
            value["required_output_paths"].append(target)
            value["manifest_extra_fields"] = dict(products=dict(samples=mr_corridor_field.samples_product(
                summary["result"], target)))
        return value
    finally:
        if session.writers_stopped:
            session.discard_native_work()


def run_provider(context: ExecutionContext, *, artifact_store: ArtifactStore,
                 kind: Literal['field_comsol', 'field_simion'], arguments: Mapping[str, Any],
                 policy: Mapping[str, Any], limits: Mapping[str, Any]) -> dict:
    """Admit the current request and launch its fixed native action, once."""
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if kind == 'field_comsol':
        from msplatform.applications import mr_corridor_field as provider
        resource = 'applications/resources/run_corridor_field_provider.ps1'
        mode, software = 'same_mesh_ps_field_provider', ['COMSOL=6.4', 'MATLAB=R2025b', 'Python 3.11']
        required = {'WorkspaceRoot', 'ArtifactRoot'}
    elif kind == 'field_simion':
        from msplatform.applications import mr_native_field as provider
        resource = 'applications/resources/run_native_static_field_provider.ps1'
        mode, software = 'native_static_field_provider', ['SIMION 2020', 'Python 3.11']
        required = {'HostContextJson'}
    else:
        raise ValueError('Unknown MR field provider kind')
    required |= {'RequestPath', 'RunId', 'Approved', 'PythonExe'}
    if set(arguments) != required or arguments['Approved'] is not True:
        raise ValueError('MR field child requires its exact approved action arguments')
    script = Path(str(files('msplatform').joinpath(resource))).resolve(strict=True)
    request_path = Path(arguments['RequestPath']).resolve(strict=True)
    request_record = file_record(request_path, 'required_evidence')
    with guarded_file_identity(request_path, expected_bytes=request_record['bytes'],
                               expected_sha256=request_record['sha256']):
        plan = provider.compile_request(json.loads(request_path.read_text(encoding='utf-8-sig')))
        budget = int(plan['committed_new_bytes' if kind == 'field_simion' else 'artifact_budget_bytes'])
        retention = (dict(plan['artifact_retention']) if kind == 'field_comsol' else
            dict(policy_version=1, **{'class': 'solver_review'},
                 reason='Native static PA payloads retained for downstream consumers.'))
        # RunId belongs to the Store descriptor; neither native action accepts it.
        native_arguments = {name: value for name, value in arguments.items() if name != 'RunId'}
        bridge_record = file_record(Path(_powershell.__file__), 'required_evidence')
        provider_action_record = file_record(Path(__file__), 'required_evidence')
        records = [request_record, file_record(Path(provider.__file__), 'required_evidence'),
                   provider_action_record, bridge_record]
        crop_labels = [
            label for label in plan.get("execution_order", ())
            if kind == "field_simion"
            and ("crop" in plan["levels"][label] or plan["operation"] == "crop_view")
            and "reuse_source" not in plan["levels"][label]
        ]
        if kind == "field_comsol":
            native_arguments.pop("RequestPath")
            invoke = partial(_corridor_action, request_path=request_path, compiled_plan=plan)
            action_record = provider_action_record
        elif crop_labels:
            invoke, action_record = partial(_crop_action, crop_labels=crop_labels), provider_action_record
        else:
            invoke, action_record = partial(_powershell.action, include_all=True), bridge_record
        return run_managed_stage(context,
            descriptor=dict(project='multi_reflection_tof', mode=mode, software=software),
            run_id=arguments['RunId'], payload=dict(store_managed=True, scientific_child=mode),
            committed_new_bytes=budget,
            commitment_inputs=[policy, file_record(script, 'required_evidence'), *records],
            retention=retention, expected_operation_ids=['field_action'], operation_dependencies={},
            action=partial(invoke, operation_id='field_action', script=script,
                arguments=native_arguments, limits=limits, source_records=records,
                stage='mr_native_condition'),
            action_record=action_record,
            protected_paths=[request_path], use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)
