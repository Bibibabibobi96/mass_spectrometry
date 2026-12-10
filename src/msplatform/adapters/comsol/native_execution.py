"""Shared source materialization and receipt checks for COMSOL operations."""
from __future__ import annotations
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.resources import RESOURCE_NAMES, resource_path
from msplatform.io.manifest_records import file_record
from msplatform.adapters.comsol.resources import LAUNCHER_RESOURCES, native_resource_path

def matlab_text(value: Path | str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def freeze_native_sources(session, matlab_resources) -> tuple[Path, list[dict]]:
    root = session.input_dir / "native_sources"
    matlab_resources = tuple(matlab_resources)
    if "comsolstartup.m" not in matlab_resources:
        matlab_resources += ("comsolstartup.m",)
    sources = [(Path(__file__).resolve(), Path("adapters/comsol/native_execution.py"))]
    sources.extend((native_resource_path(name), Path("adapters/comsol/matlab") / name) for name in matlab_resources)
    sources.extend((native_resource_path(name), Path("adapters/comsol/launcher") / name)
                   for name in sorted(LAUNCHER_RESOURCES))
    sources.extend((resource_path(name), Path("execution/resources") / name)
                   for name in sorted(RESOURCE_NAMES) if name.endswith(".ps1"))
    records = []
    for source, relative in sources:
        target = session.declare_file(root / "msplatform" / relative, "required_evidence")
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(source, target)
        record = file_record(target, "required_evidence")
        session.add_input("native_" + relative.as_posix().replace("/", "_").replace(".", "_"), record)
        records.append(record)
    return root / "msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1", records


def require_launcher_completion(path: Path, run_id: str) -> None:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    operations = value.get("operations")
    if (value.get("role") != "comsol_launcher_completion" or value.get("schema_version") != 1
            or value.get("run_id") != run_id or not isinstance(operations, list) or len(operations) != 1):
        raise ValueError("COMSOL launcher completion differs from the one declared attempt")
    observation = operations[0].get("observation", {})
    if (observation.get("exit_confirmed") is not True or observation.get("returncode") != 0
            or type(observation.get("process_id")) is not int or observation["process_id"] <= 0
            or type(observation.get("process_started_at_utc_ticks")) is not int
            or observation["process_started_at_utc_ticks"] <= 0):
        raise ValueError("COMSOL launcher has no successful native exit evidence")
    release = value.get("host_release", {})
    if release.get("error") is not None or (release.get("inherited") is not True
            and release.get("result", {}).get("status") != "released"):
        raise ValueError("COMSOL launcher host release is unconfirmed")


def validate_stopped_cold_launcher(path: Path, run_id: str) -> None:
    """Bind the COMSOL launcher format to the shared native writer validator."""
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    receipt = json.loads(path.read_text(encoding="utf-8-sig"))
    operations = receipt.get("operations")
    if (receipt.get("schema_version") != 1 or receipt.get("role") != "comsol_launcher_completion"
            or receipt.get("run_id") != run_id or not isinstance(operations, list) or len(operations) != 1
            or not isinstance(operations[0], dict) or not isinstance(operations[0].get("operation_id"), str)
            or not operations[0]["operation_id"].strip()
            or not isinstance(operations[0].get("observation"), dict)):
        raise ValueError("cold COMSOL launcher completion identity differs")
    operation = {"operation_id": operations[0]["operation_id"], "observation": operations[0]["observation"],
                 "resource_release_id": "comsol-launcher"}
    validate_writer_completion(writers_stopped=True, expected_operation_ids=(operation["operation_id"],),
        operations=[operation], resource_releases=[{"release_id": "comsol-launcher", "completion_receipt": receipt}],
        powershell_owner=True, require_process_identity=True)

@contextmanager
def observe_private_comsol_writer(session, completion: Path):
    """Retain private Store work until the launcher confirms its nested writer stopped."""
    from msplatform.execution.processes import ProcessExecutionError

    session.mark_native_work_writer_uncertain(True)
    try:
        yield
    except BaseException as primary:
        try:
            if not isinstance(primary, ProcessExecutionError) or primary.receipt.get("not_started") is not True:
                validate_stopped_cold_launcher(completion, session.run_id)
        except Exception as closeout:
            primary.add_note(f"Private COMSOL writer unconfirmed: {closeout}")
        else:
            session.mark_native_work_writer_uncertain(False)
        raise
    validate_stopped_cold_launcher(completion, session.run_id)
    session.mark_native_work_writer_uncertain(False)


def run_private_comsol_process(session, operation: str, *, completion: Path, bootstrap: Path, **options) -> None:
    """Meter scratch, verify the nested writer after launch, and retain sanctioned logs."""
    primary = None
    try:
        with ExitStack() as stopped:
            try:
                session.run_process(operation, run_in_native_work=True, **options)
            finally:
                # Marking uncertainty before spawn would block private work itself.
                stopped.enter_context(observe_private_comsol_writer(session, completion))
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            declare_launcher_diagnostics(session, bootstrap=bootstrap)
        except BaseException as error:
            if primary is None:
                raise
            primary.add_note(f"COMSOL diagnostic preservation failed: {error!r}")


def declare_runtime_files(session, directory: Path, *, bootstrap: Path) -> None:
    # Only the canonical launcher's two explicit storage trees and documented
    # diagnostic filenames are admitted. Other unexpected files fail owner audit.
    for name in ("comsol_tmp", "comsol_recovery"):
        root = directory / name
        if root.is_dir():
            for path in root.rglob("*"):
                if path.is_file():
                    session.declare_file(path, "solver_native_binary")
    declare_launcher_diagnostics(session, bootstrap=bootstrap)


def declare_launcher_diagnostics(session, *, bootstrap: Path) -> None:
    diagnostics = [Path(str(bootstrap) + ".launcher.attempt1." + stream + ".log")
                   for stream in ("stdout", "stderr")]
    diagnostics.extend(bootstrap.parent.glob("hs_err_pid*.log"))
    for path in diagnostics:
        if path.is_file():
            session.declare_file(path, "required_evidence")
