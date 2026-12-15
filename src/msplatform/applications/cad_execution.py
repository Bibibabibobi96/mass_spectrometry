"""Owned STEP export action and installed worker; no process or lifecycle owner."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from msplatform.io.manifest_records import file_record, verify_record
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.cadquery.step import step_export_filename

WORKER_CODE = "from msplatform.applications.cad_execution import export_worker;import sys;export_worker(sys.argv[1], sys.argv[2])"
_REQUEST_FIELDS = {"schema_version", "role", "snapshot_record", "options_record", "representation",
                   "run_directory", "step_path", "report_path", "projection"}
_PROJECTION_FIELDS = {"filename", "members", "names", "root_name", "local_component", "parent_instance_ids",
                      "selected_instance_ids", "node_names", "representation", "step_options", "neutral_members"}


def _write_new(path: Path, value: Mapping) -> None:
    encoded = json.dumps(dict(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(encoded)


def _inside(path, root: Path) -> Path:
    value = Path(path)
    if not value.is_absolute() or not value.resolve().is_relative_to(root):
        raise ValueError("CAD path escapes its owned run")
    return value.resolve()


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _projection_sha256(projection, snapshot_record, options_record):
    return canonical_json_sha256(dict(projection=projection, snapshot_sha256=snapshot_record["sha256"],
                                      options_sha256=options_record["sha256"]))


def read_step_projection(request, *, snapshot, options, filename, representation,
                         snapshot_record, options_record):
    """Decode the exact owner-admitted neutral projection without a provider."""
    if (not isinstance(request, dict) or set(request) != _REQUEST_FIELDS
            or type(request["schema_version"]) is not int or request["schema_version"] != 2
            or request["role"] != "assembly_step_export_request"
            or request["representation"] != representation):
        raise ValueError("unsupported CAD worker request")
    for key, record in (("snapshot_record", snapshot_record), ("options_record", options_record)):
        declared = request[key]
        if (not isinstance(declared, dict) or declared.get("bytes") != record["bytes"]
                or str(declared.get("sha256", "")).upper() != record["sha256"].upper()):
            raise ValueError("CAD projection input differs from its manifest-bound record")
    carrier = request["projection"]
    if (not isinstance(carrier, dict) or set(carrier) != _PROJECTION_FIELDS
            or carrier["filename"] != filename or carrier["representation"] != representation
            or carrier["step_options"] != options or type(carrier["local_component"]) is not bool
            or carrier["local_component"] != (snapshot.get("cad_target") == "component")
            or carrier["neutral_members"] != snapshot.get("neutral_source", {}).get("members", {})):
        raise ValueError("CAD projection differs from its frozen snapshot or options")
    members, names = carrier["members"], carrier["names"]
    if (not isinstance(members, list) or not members or not isinstance(names, list)
            or len(members) != len(names) or not all(isinstance(name, str) and name for name in names)
            or len({name.casefold() for name in names}) != len(names)):
        raise ValueError("CAD projection requires one unique label per admitted member")
    keys = [(row["instance_id"], row["member_id"]) for row in members]
    if len(set(keys)) != len(keys):
        raise ValueError("CAD projection contains duplicate member identities")
    return dict(carrier, names=dict(zip(keys, names, strict=True)))


def export_worker(path: str | Path, expected_projection_sha256: str) -> None:
    """Consume the frozen request using installed imports; no solver/GUI/source."""
    from msplatform.adapters.cadquery.step import export_assembly_step

    path = Path(path).resolve()
    request = _read(path)
    if (not isinstance(request, dict) or set(request) != _REQUEST_FIELDS
            or type(request["schema_version"]) is not int or request["schema_version"] != 2
            or request["role"] != "assembly_step_export_request"):
        raise ValueError("unsupported CAD worker request")
    root = Path(request["run_directory"])
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("CAD request requires its existing owned run")
    root = root.resolve()
    _inside(path, root)
    if path != root / "inputs/cad_export_request.json":
        raise ValueError("CAD request does not belong to its original run inputs")
    step, report = (_inside(request[name], root) for name in ("step_path", "report_path"))
    inputs = []
    for name in ("snapshot_record", "options_record"):
        record = request[name]
        if not isinstance(record, dict):
            raise ValueError("CAD request input record is missing")
        input_path = _inside(record["path"], root)
        verify_record(name, record)
        inputs.append(input_path)
    if len({path, step, report, *inputs}) != 5 or step.exists() or report.exists():
        raise FileExistsError("CAD export refuses existing or overlapping destinations")
    snapshot, options = map(_read, inputs)
    if step != root / 'results' / step_export_filename(options) or report != root / 'results/cad_export_report.json':
        raise ValueError('CAD output differs from its owned destination')
    carrier = request["projection"]
    if _projection_sha256(carrier, request["snapshot_record"], request["options_record"]) != expected_projection_sha256:
        raise ValueError("CAD projection differs from its owner binding")
    source_projection = read_step_projection(request, snapshot=snapshot, options=options,
        filename=step.name, representation=request["representation"],
        snapshot_record=request["snapshot_record"], options_record=request["options_record"])
    neutral = _owned_neutral_paths(root, snapshot)
    extra = {'neutral_paths': neutral} if neutral else {}
    projection = export_assembly_step(source_projection, destination=step, **extra)
    if not step.is_file() or step.stat().st_size == 0:
        raise FileNotFoundError("CAD exporter produced no STEP")
    _write_new(report, dict(schema_version=1, role="owned_assembly_step_export",
        snapshot_record=request["snapshot_record"], options_record=request["options_record"],
        step_record=file_record(step, "solver_native_binary"), projection=projection))
    print("ASSEMBLY_STEP_EXPORT=PASS", flush=True)


def _owned_neutral_paths(root: Path, snapshot: Mapping) -> dict:
    if snapshot.get('cad_target') != 'frozen_engineering':
        return {}
    import re
    inputs = {}
    for key in snapshot['neutral_source']['members']:
        if not isinstance(key, str) or re.fullmatch(r'[a-z][a-z0-9_]{0,95}', key) is None:
            raise ValueError('Invalid exact STEP body identity')
        path = root / 'inputs' / 'neutral' / (key + '.step')
        if path.is_symlink() or path.resolve() != path:
            raise ValueError('Exact neutral STEP must be owned, not a link')
        inputs[key] = _inside(path, root)
    return inputs


def execute_cad_export(session, *, snapshot: Mapping, representation: str, projection: Mapping,
                       options: Mapping, limits: Mapping, neutral_sources=None) -> dict:
    """Freeze one complete snapshot and delegate transport to the real RunSession."""
    if session.expected_operation_ids != ("export_step",):
        raise ValueError("CAD action requires exactly its admitted export_step operation")
    filename = step_export_filename(options)
    root = session.artifact_run_dir.resolve()

    def owned(path: Path, role: str) -> Path:
        target = session.canonical_path(path)
        _inside(target, root)
        session.declare_file(target, role)
        return target

    assembly = owned(session.input_dir / "cad_assembly.json", "required_evidence")
    option_path = owned(session.input_dir / "cad_options.json", "required_evidence")
    request_path = owned(session.input_dir / "cad_export_request.json", "required_evidence")
    step = owned(session.result_dir / filename, "solver_native_binary")
    report = owned(session.result_dir / "cad_export_report.json", "required_evidence")
    if any(path.exists() for path in (assembly, option_path, request_path, step, report)):
        raise FileExistsError("CAD action refuses existing inputs or outputs")
    _write_new(assembly, snapshot)
    _write_new(option_path, options)
    records = {"assembly_snapshot": file_record(assembly, "required_evidence"),
               "export_options": file_record(option_path, "required_evidence")}
    neutral = _owned_neutral_paths(root, snapshot)
    if set(neutral) != set(neutral_sources or ()):
        raise ValueError('Owned exact STEP source copy closure differs')
    if neutral:
        from msplatform.io.manifest_records import freeze_file
        for key, path in neutral.items():
            declared = snapshot['neutral_source']['members'][key]['content']
            source = neutral_sources[key]
            verify_record('claimed exact STEP body', dict(declared, path=str(source)))
            target = owned(path, 'solver_native_binary')
            target.parent.mkdir(parents=True, exist_ok=True)
            frozen = freeze_file(source, target, retention_role='solver_native_binary')
            if (frozen['bytes'], frozen['sha256']) != (declared['bytes'], declared['sha256'].upper()):
                raise AssertionError(f'manifest copied exact STEP body SHA-256 or byte count changed: {target}')
            records['neutral_' + key] = dict(path=str(target), exists=frozen['exists'],
                bytes=frozen['bytes'], sha256=frozen['sha256'], retention_role='solver_native_binary')
    carrier = dict(projection, names=[projection["names"][(row["instance_id"], row["member_id"])]
                                      for row in projection["members"]])
    projection_sha = _projection_sha256(carrier, records["assembly_snapshot"], records["export_options"])
    _write_new(request_path, dict(schema_version=2, role="assembly_step_export_request", projection=carrier,
        snapshot_record=records["assembly_snapshot"], options_record=records["export_options"],
        representation=representation, run_directory=str(root), step_path=str(step), report_path=str(report)))
    records["export_request"] = file_record(request_path, "required_evidence")
    for name, record in records.items():
        session.add_input("cad_" + name, record)
    session.run_process("export_step", executable=session.context.python_executable,
        arguments=["-c", WORKER_CODE, str(request_path), projection_sha], role="GATE", stage="cad_export",
        limits=limits, immutable_input_records=list(records.values()))
    for name, record in records.items():
        verify_record(name, record)
    stdout = session.log_dir / "operation_0001.stdout.log"
    if b"ASSEMBLY_STEP_EXPORT=PASS" not in stdout.read_bytes().splitlines():
        raise ValueError("CAD export completion marker is missing")
    if not step.is_file() or step.stat().st_size == 0 or not report.is_file():
        raise FileNotFoundError("CAD action is missing its actual STEP or report")
    value = _read(report)
    if (not isinstance(value, dict) or set(value) != {"schema_version", "role", "snapshot_record",
            "options_record", "step_record", "projection"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["role"] != "owned_assembly_step_export"
            or value["snapshot_record"] != records["assembly_snapshot"]
            or value["options_record"] != records["export_options"]):
        raise ValueError("CAD export report differs from the frozen request")
    if value["step_record"].get("path") != str(step):
        raise ValueError("CAD report STEP path differs from its owned destination")
    verify_record("CAD STEP", value["step_record"])
    projection = value["projection"]
    expected_structure = ("component_member" if snapshot.get("cad_target") == "component"
                          else "assembly_component_member")
    if projection.get("structure") != expected_structure:
        raise ValueError("CAD report structure differs from its owned geometry target")
    if (type(projection.get("schema_version")) is not int or projection["schema_version"] != 1
            or projection.get("role") != "assembly_step_projection"
            or projection.get("representation") != representation or projection.get("options") != dict(options)
            or projection.get("length_unit") != "mm" or Path(projection.get("step_path", "")).resolve() != step):
        raise ValueError("CAD projection report differs from its requested export")
    records.update(step=file_record(step, "solver_native_binary"), report=file_record(report, "required_evidence"))
    metadata = dict(representation=representation, length_unit="mm", source_status="not_requested",
        field_status="not_solved", refine_calls=0, fly_calls=0, gui_calls=0,
        scientific_qualification="not_granted")
    if neutral:
        metadata["engineering_source_asset_id"] = snapshot["neutral_source"]["asset_id"]
    return dict(status="success", summary=metadata, output_paths=[str(step), str(report)],
        required_output_paths=[str(step), str(report)], retention_preserve_paths=[],
        manifest_extra_fields={"products": {"cad_geometry": dict(schema_version=1,
            kind="cad_geometry", status="complete", metadata=metadata, data=records)}})


def publish_step(context, artifact_store, snapshot, options, projection, *, neutral_sources=None):
    """Bind the admitted projection to one managed export and open the published product."""
    from datetime import datetime
    from functools import partial
    from uuid import uuid4

    from msplatform.contracts.machine_contracts import ContractError
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.results import artifacts as artifact_reader

    filename = projection['filename']
    stage, authority = read_stage_policy(context, "export_cad", required_roles=("solver_native_binary",))
    if stage.get("runtime"):
        raise ContractError("The STEP exporter has no additional runtime mode")
    if artifact_store is None:
        from msplatform.execution.owner import current_managed_native_store
        if current_managed_native_store() is None:
            raise ContractError('CAD export requires an explicit ArtifactStore or protected parent scope')
    source = file_record(Path(__file__).resolve(), "required_evidence")
    snapshot_sources = []
    if "cad_target" not in snapshot:
        from msplatform.assembly import factory, resolve_assembly
        snapshot_sources = [file_record(Path(module.__file__), "required_evidence")
                            for module in (factory, resolve_assembly)]
    result = run_managed_stage(context,
        descriptor=dict(project="instrument_assembly", mode="cad_only", software=["CadQuery", "OCCT"]),
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__build__cad__assembly-" + uuid4().hex[:12],
        payload=dict(action="export_cad", assembly=snapshot, options=options, stage_policy=stage),
        committed_new_bytes=stage["limits"]["transient_run_directory_bytes"], commitment_inputs=[authority, *snapshot_sources],
        retention=stage["artifact_retention"], expected_operation_ids=("export_step",),
        operation_dependencies={"export_step": ()},
        action=partial(execute_cad_export, snapshot=snapshot, representation=options["representation"], projection=projection,
            options={name: options[name] for name in ("write_pcurves", "precision_mode", "name") if name in options}, limits=stage["limits"],
            **({'neutral_sources': neutral_sources} if neutral_sources else {})),
        action_record=source, completion_api=no_particle_batch_completion_api,
        expected_relative_paths=("results/" + filename, "results/cad_export_report.json"),
        **({'artifact_store': artifact_store} if artifact_store is not None else {}))
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "cad_geometry"}, expected_kind="cad_geometry")
