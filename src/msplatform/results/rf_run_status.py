"""Cold-read an explicitly selected RF Run and its frozen record identities."""

from __future__ import annotations

from pathlib import Path

from msplatform.io.manifest_records import verify_record
from msplatform.io.strict_json import load_json_object


TERMINAL_STATUSES = {"success", "failed", "interrupted", "superseded"}


def _verify_manifest(
    path: Path, *, project_id: str, run_id: str
) -> tuple[str, str]:
    manifest = load_json_object(path)
    status = manifest.get("status")
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"unsupported manifest status for {run_id}: {status!r}")
    if manifest.get("project") != project_id or manifest.get("run_id") != run_id:
        raise ValueError(f"manifest identity differs for {run_id}")
    verify_record("run_config", manifest["run_config"])
    run_config_path = Path(manifest["run_config"]["path"]).resolve()
    if run_config_path.parent != path.resolve().parent:
        raise ValueError(f"run_config escapes the run directory for {run_id}")
    run_config = load_json_object(run_config_path)
    if (
        run_config.get("project") != project_id
        or run_config.get("run_id") != run_id
    ):
        raise ValueError(f"run_config identity differs for {run_id}")
    for name, record in manifest.get("inputs", {}).items():
        verify_record(f"input {name}", record)
    for index, record in enumerate(manifest.get("outputs", []), start=1):
        verify_record(f"output {index}", record)
    return str(status).upper(), str(path.resolve())


def read_run_status(run_directory: Path | None, *, source_state: str | None,
                    project_id: str, run_id: str) -> tuple[str, str | None]:
    """Cold-read an explicitly selected source; never locate another source."""
    if source_state is None:
        if run_directory is not None:
            raise ValueError("An absent source cannot select a run directory")
        return "NOT_STARTED", None
    if not isinstance(run_directory, Path):
        raise TypeError("A selected run source requires an explicit Path")
    if source_state == "publishing":
        return "PRESENT_UNPUBLISHED", None
    if source_state in {"failed", "deleted", "deleting"}:
        return "UNAVAILABLE", None
    if source_state != "ready":
        raise ValueError("Unknown selected run source state")
    if not run_directory.is_dir():
        raise FileNotFoundError(f"Selected ready run directory is missing: {run_directory}")
    manifest_path = run_directory / "run_manifest.json"
    if not manifest_path.is_file():
        return "PRESENT_WITHOUT_MANIFEST", None
    return _verify_manifest(manifest_path, project_id=project_id, run_id=run_id)
