"""Explicit axisymmetric empty-enclosure High Mach gas-flow operation."""

from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version
import json
import base64
import hashlib
from pathlib import Path
from typing import Any, Mapping
from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import validate_gas_field
from msplatform.execution.inputs import freeze_file
from msplatform.execution.owner import validate_writer_completion
from msplatform.io.manifest_records import file_record, require_completed_terminal_publication, verify_record
from .native_execution import (
    declare_runtime_files,
    freeze_native_sources,
    matlab_text,
    require_launcher_completion,
)

PROJECT = "dual_cone_tandem_quadrupole"
RESOURCES = ("build_and_solve_axisymmetric_gas_flow.m", "run_axisymmetric_gas_flow.m", "comsolstartup.m")


def _execute(session, *, request, limits, parent):
    launcher, sources = freeze_native_sources(session, RESOURCES)
    inputs = {}
    for name, original in request["inputs"].items():
        target = session.declare_file(session.input_dir / (name + ".json"), "required_evidence")
        if name in request["author_snapshots"]:
            data = base64.b64decode(request["author_snapshots"][name], validate=True)
            if len(data) != original["bytes"] or hashlib.sha256(data).hexdigest().upper() != original["sha256"].upper():
                raise ValueError("gas-flow captured author differs from its identity: " + name)
            with target.open("xb") as stream:
                stream.write(data)
        else:
            verify_record("gas-flow authority " + name, original)
            freeze_file(Path(original["path"]), target)
        verify_record("frozen gas-flow authority " + name, dict(original, path=str(target)))
        inputs[name] = file_record(target, "required_evidence")
        session.add_input(name, inputs[name])
    science_author = inputs["science"]
    projected = session.declare_file(session.input_dir / "science_resolved.json", "required_evidence")
    projected.write_text(json.dumps(request["projected_science"], ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    inputs["science_author"] = science_author
    inputs["science"] = file_record(projected, "required_evidence")
    session.add_input("science_resolved", inputs["science"])
    native = session.run_dir / "comsol"
    native.mkdir()
    model = native / request["artifact_names"]["model"]
    if parent is not None:
        model = Path(parent["model"]["path"])
        session.add_input("resume_model", parent["model"])
        session.add_input("resume_manifest", parent["manifest"])
        session.add_input("resume_completion", parent["completion"])
    else:
        session.declare_file(model, "solver_native_binary")
    csv_path = session.declare_file(native / request["artifact_names"]["field_csv"], "required_evidence")
    metadata_path = session.declare_file(native / request["artifact_names"]["field_metadata"], "required_evidence")
    report = session.declare_file(native / "comsol_run_report.txt", "required_evidence")
    bootstrap = session.declare_file(session.log_dir / "gas_flow.bootstrap.log", "required_evidence")
    completion = session.declare_file(session.log_dir / "gas_flow.launcher.json", "required_evidence")
    task = session.declare_file(session.input_dir / "gas_flow.m", "required_evidence")
    args = [Path(inputs[name]["path"]) for name in ("science", "numerics", "geometry")]
    args += [native, "" if parent is None else model]
    matlab = launcher.parent.parent / "matlab"
    task.write_text(
        "addpath("
        + matlab_text(matlab)
        + ");\nrun_axisymmetric_gas_flow("
        + ",".join(matlab_text(value) for value in args)
        + ");\n",
        encoding="utf-8",
        newline="\n",
    )
    host = json.dumps(
        {
            name: str(getattr(session.context, name))
            for name in ("workspace", "python_executable", "host_state_path", "policy_path")
        }
    )
    runtime = session.run_dir / "comsol_runtime"
    runtime.mkdir()
    argv = [
        "-NoProfile",
        "-File",
        str(launcher),
        "-HostContextJson",
        host,
        "-WorkingDirectory",
        str(session.run_dir),
        "-ComsolLauncherPath",
        str(session.context.tools["comsol_launcher"]),
        "-MatlabRootPath",
        str(session.context.tools["matlab_root"]),
        "-TaskScript",
        str(task),
        "-ReportPath",
        str(bootstrap),
        "-StartupAttempts",
        "1",
        "-RunId",
        session.run_id,
        "-RunDir",
        str(runtime),
        "-CompletionPath",
        str(completion),
    ]
    guards = [*sources, *inputs.values(), file_record(task, "required_evidence")]
    if parent is not None:
        guards.append(parent["model"])
    try:
        primary = None
        try:
            session.run_process(
                "solve_gas_flow",
                executable=session.context.powershell_executable,
                arguments=argv,
                role="COMSOL",
                stage="solver",
                limits=limits,
                immutable_input_records=guards,
            )
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                declare_runtime_files(session, runtime, bootstrap=bootstrap)
            except BaseException as secondary:
                if primary is None:
                    raise
                primary.add_note(f"COMSOL runtime diagnostic preservation failed: {secondary!r}")
        for record in guards:
            verify_record("gas-flow immutable input", record)
        require_launcher_completion(completion, session.run_id)
        if "STATUS=PASS" not in bootstrap.read_text(encoding="utf-8-sig") or "STATUS=PASS" not in report.read_text(
            encoding="utf-8-sig"
        ):
            raise ValueError("Gas-flow task or launcher did not complete")
        validation = validate_gas_field(
            csv_path,
            metadata_path,
            Path(inputs["science"]["path"]),
            Path(inputs["numerics"]["path"]),
            Path(inputs["geometry"]["path"]),
        )
        data = dict(
            inputs,
            field_csv=file_record(csv_path, "required_evidence"),
            field_metadata=file_record(metadata_path, "required_evidence"),
        )
        metadata = dict(
            backend="comsol",
            model_id=request["model_id"],
            claim_scope=request["claim_scope"],
            field_type="axisymmetric_gas",
            source_status="not_requested",
            scientific_qualification="not_granted",
            validation=validation,
            resumed=parent is not None,
        )
        outputs = [csv_path, metadata_path, report] + ([] if parent is not None else [model])
        return dict(
            status="success",
            summary=metadata,
            output_paths=list(map(str, outputs)),
            required_output_paths=list(map(str, outputs)),
            retention_preserve_paths=[],
            manifest_extra_fields=dict(
                products=dict(
                    gas_field=dict(schema_version=1, kind="gas_field", status="complete", metadata=metadata, data=data)
                )
            ),
        )
    except BaseException as failure:
        try:
            if parent is None and model.is_file():
                failure.failure_output_paths = [model]
        except BaseException as secondary:
            failure.add_note(f"Gas model recovery identity preservation failed: {secondary!r}")
        raise


def read_gas_model(reference: Mapping[str, Any], expected_contracts: Mapping[str, Mapping[str, Any]]) -> dict:
    """Verify a published gas model and its stopped writer before re-export."""
    if set(reference) != {"manifest", "model", "completion"}:
        raise ValueError("Gas model resume requires explicit manifest, model and writer-completion records")
    if any(not Path(record["path"]).is_absolute() for record in reference.values()):
        raise ValueError("Gas model resume records require explicit absolute paths")
    manifest_record, model = dict(reference["manifest"]), dict(reference["model"])
    verify_record("gas model producer", manifest_record)
    location = Path(manifest_record["path"])
    require_completed_terminal_publication(location)
    manifest = json.loads(location.read_text(encoding="utf-8-sig"))
    if (
        type(manifest.get("schema_version")) is not int
        or manifest.get("schema_version") not in (1, 2)
        or manifest.get("role") != "simulation_run_manifest"
        or manifest.get("project") != "dual_cone_tandem_quadrupole"
        or manifest.get("mode") != "axisymmetric_gas_flow_screening"
        or manifest.get("status") not in {"success", "failed", "interrupted", "superseded"}
        or manifest.get("lifecycle_state") == "provisional"
    ):
        raise ValueError("Gas model resume requires a published terminal producer")
    if model.get("retention_role") != "solver_native_binary" or model not in manifest.get("outputs", []):
        raise ValueError("Gas model is not an exact published producer output")
    completion_record = dict(reference["completion"])
    if completion_record not in manifest.get("outputs", []):
        raise ValueError("Gas model writer completion is not a published producer output")
    verify_record("gas model writer completion", completion_record)
    completion = json.loads(Path(completion_record["path"]).read_text(encoding="utf-8-sig"))
    stage_wire_version(completion, "completion")
    if (
        any(completion.get(name) != manifest.get(name) for name in ("project", "run_id", "status"))
    ):
        raise ValueError("Gas model writer completion differs from its producer")
    writer = completion.get("writer_completion", {})
    operations, releases = writer.get("operations"), writer.get("resource_releases")
    if not isinstance(operations, list) or len(operations) != 1 or not isinstance(releases, list):
        raise ValueError("Gas model requires one native writer operation")
    validate_writer_completion(writers_stopped=True, expected_operation_ids=("solve_gas_flow",),
                               operations=operations, resource_releases=releases)
    for name in ("science", "numerics", "geometry", "environment", "species_data", "constants_data", "transport_data"):
        expected = expected_contracts[name]
        if not any(
            isinstance(record, dict)
            and record.get("exists") is True
            and all(record.get(key) == expected[key] for key in ("bytes", "sha256"))
            for record in manifest.get("inputs", {}).values()
        ):
            raise ValueError("Resume gas model lacks the current source contract: " + name)
    verify_record("gas resume model", model)
    return dict(model=model, manifest=manifest_record, completion=completion_record)
