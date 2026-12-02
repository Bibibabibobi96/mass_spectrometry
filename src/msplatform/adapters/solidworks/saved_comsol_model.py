"""Export one identity-bound saved OA model inside an existing managed owner."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256, guarded_file_identity

PREFIX = "src/msplatform/"
EXPORT_SOURCES = tuple(PREFIX + name for name in (
    "adapters/solidworks/saved_comsol_model.py",
    "adapters/solidworks/resources/ms_export_oatof_to_solidworks.m",
    "adapters/solidworks/resources/export_oatof_cad_step.m",
    "adapters/solidworks/resources/oatof_cad_export_manifest.m",
    "adapters/solidworks/resources/import_step_to_solidworks.m",
    "adapters/solidworks/import_step_to_solidworks.py",
    "adapters/solidworks/installation.py",
    "adapters/comsol/launcher/run_comsol_r2025b.ps1",
    "adapters/comsol/matlab/oatof_paths.m",
    "adapters/comsol/matlab/oatof_assert_historical_output_protected.m",
))


@dataclass(frozen=True)
class SavedModelCadExportRequest:
    model_record: Mapping[str, Any]
    output_dir: Path
    artifact_root: Path
    python_executable: Path


def export_saved_model(request: SavedModelCadExportRequest, *, source_root: Path,
                       source_records: Mapping[str, Mapping[str, Any]], host_context: Mapping[str, Any],
                       run_id: str, execution_directory: Path, task_path: Path, report_path: Path,
                       completion_path: Path, log_path: Path, run_command: Callable[..., None]) -> dict[str, str]:
    """Use admitted code and caller-owned launch/completion; create no Run or Store.

    ``run_command(command, log, completion, role, environment)`` is supplied by
    the existing execution owner. Its exception and stopped-writer facts remain
    authoritative; this adapter neither retries nor publishes anything.
    """
    missing = set(EXPORT_SOURCES) - source_records.keys()
    if missing:
        raise ValueError(f"saved-model CAD export lacks frozen sources: {sorted(missing)}")
    source_root = source_root.resolve(strict=True)
    implementation = PREFIX + "adapters/solidworks/saved_comsol_model.py"
    if file_sha256(__file__) != str(source_records[implementation]["sha256"]).upper():
        raise ValueError("saved-model CAD implementation differs from its frozen source")
    with ExitStack() as guards:
        for name in EXPORT_SOURCES:
            record = source_records[name]
            expected = source_root / name
            actual = expected.resolve(strict=True)
            if not actual.is_relative_to(source_root) or Path(record["path"]).resolve(strict=True) != actual:
                raise ValueError("saved-model CAD source record differs from its frozen root")
            guards.enter_context(guarded_file_identity(expected, expected_bytes=record["bytes"],
                                                       expected_sha256=record["sha256"]))
        model = Path(request.model_record["path"])
        guards.enter_context(guarded_file_identity(model, expected_bytes=request.model_record["bytes"],
                                                   expected_sha256=request.model_record["sha256"]))
        if not request.python_executable.is_file() or not host_context:
            raise ValueError("saved-model CAD export requires explicit Python and host context")
        if task_path.exists():
            raise ValueError("saved-model CAD task already exists")
        task_path.parent.mkdir(parents=True, exist_ok=True)
        matlab = source_root / "src/msplatform/adapters/comsol/matlab"
        solidworks = source_root / "src/msplatform/adapters/solidworks/resources"
        from msplatform.execution.run_paths import project_native_run_path
        def quote(value: Path) -> str:
            return "'" + project_native_run_path(str(value)).replace("'", "''") + "'"
        task_path.write_text(
            "addpath(" + quote(matlab) + "," + quote(solidworks) + ");\n"
            "ms_export_oatof_to_solidworks(string(getenv('OATOF_CANDIDATE_MODEL_PATH')),"
            "string(getenv('OATOF_CANDIDATE_CAD_DIR')),false,"
            "ArtifactRoot=string(getenv('OATOF_CANDIDATE_ARTIFACT_ROOT')),"
            "CompletionReportPath=string(getenv('COMSOL_BOOTSTRAP_REPORT')));\n",
            encoding="utf-8", newline="\n")
        guards.enter_context(guarded_file_identity(task_path))
        environment = {
            "OATOF_CANDIDATE_MODEL_PATH": str(model),
            "OATOF_CANDIDATE_CAD_DIR": str(request.output_dir),
            "OATOF_CANDIDATE_ARTIFACT_ROOT": str(request.artifact_root),
            "OATOF_CANDIDATE_PYTHON_EXECUTABLE": str(request.python_executable),
        }
        command = ["pwsh.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(source_root / "src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1"),
            "-HostContextJson", json.dumps(dict(host_context)), "-WorkingDirectory", str(execution_directory),
            "-TaskScript", str(task_path), "-ReportPath", str(report_path), "-RunId", run_id,
            "-RunDir", str(execution_directory), "-CompletionPath", str(completion_path)]
        run_command(command, log_path, completion_path, "comsol_launcher_completion", environment)
        if not report_path.is_file() or "STATUS=PASS" not in report_path.read_text(encoding="utf-8", errors="replace"):
            raise RuntimeError(f"required PASS report is missing or failed: {report_path}")
        cad_report = request.output_dir / "oaTOF_solidworks_export_report.json"
        if not cad_report.is_file():
            raise RuntimeError(f"candidate CAD report is missing: {cad_report}")
        return {"report": str(report_path), "cad_report": str(cad_report)}
