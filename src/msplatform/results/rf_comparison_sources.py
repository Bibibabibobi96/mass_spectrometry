"""Read the original RF run, diagnostic receipt and exact recorded state table."""

from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256 as _sha256
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.io.strict_json import load_json_object as _load_json


def matches_recorded_analysis_capability(manifest, run_directory, *, recorded_sha256, capability):
    """Cold-verify the scientific definition stored by the exact prior writer."""
    record = manifest.get("inputs", {}).get("analysis_capability_catalog")
    if not isinstance(record, dict) or not isinstance(recorded_sha256, str):
        return False
    path = record_path(record, base_dir=run_directory).resolve()
    if path != run_directory.resolve() / "inputs" / "analysis_capabilities.json":
        return False
    verify_record("recorded RF analysis capability", record, base_dir=run_directory)
    if record["sha256"].upper() != recorded_sha256.upper():
        return False
    document = _load_json(path)
    if (document.get("schema_version") != 1
            or document.get("role") != "multipole_campaign_analysis_capability_catalog"):
        return False
    matched = [item for item in document["capabilities"] if item["capability_id"] == capability["capability_id"]]
    if len(matched) != 1:
        return False
    definition = dict(matched[0])
    routing = definition.pop("consumer", None)
    analysis_owner = {
        "multipole_exit_state_comparison_v1": "msplatform.workflows.rf_campaign_analysis",
        "multipole_source_model_comparison_v1": "msplatform.workflows.rf_source_model_comparison",
    }[capability["capability_id"]]
    return (definition == capability and isinstance(routing, dict)
            and set(routing) == {"analysis_module", "plot_module"} and routing["analysis_module"] == analysis_owner
            and routing["plot_module"] in {"msplatform.workflows.rf_exit_state_plot", "msplatform.applications.rf_exit_diagnostic"})


def read_comparison_source(
    status_row: dict[str, Any],
    row: dict[str, Any],
    capability: dict[str, Any],
    *,
    campaign_id: str,
    campaign_sha256: str,
) -> tuple[str, str, dict[str, Any] | None]:
    if status_row["status"] == "NOT_STARTED":
        return "PENDING", "source run is not present", None
    if status_row["status"] != "SUCCESS":
        return "FAILED", status_row.get("reason", f"source run status is {status_row['status']}"), None
    manifest_path = Path(status_row["manifest"]).resolve()
    run_dir = manifest_path.parent
    try:
        manifest = _load_json(manifest_path)
        config = _load_json(record_path(manifest["run_config"], base_dir=run_dir))
        if manifest.get("role") != capability["input_roles"]["source_run_manifest"]:
            raise ValueError("source run manifest role differs")
        provenance = config.get("provenance", {})
        parameters = config.get("parameters", {})
        expected = (
            provenance.get("runtime_selection_kind") == "campaign_experiment"
            and provenance.get("campaign_id") == campaign_id
            and provenance.get("campaign_sha256") == campaign_sha256
            and provenance.get("experiment_id") == row["experiment_id"]
            and parameters.get("experiment_id") == row["experiment_id"]
        )
        if not expected:
            raise ValueError("source run campaign binding differs")
        figure_records = [
            record
            for record in manifest.get("outputs", [])
            if record_path(record, base_dir=run_dir).name
            == "exit_state_diagnostics.json"
        ]
        if len(figure_records) != 1:
            raise ValueError("source figure manifest output is not unique")
        figure_path = record_path(figure_records[0], base_dir=run_dir)
        if not figure_path.is_relative_to(run_dir):
            raise ValueError("source figure manifest escapes its run")
        figure = _load_json(figure_path)
        if (
            figure.get("role") != capability["input_roles"]["source_figure_manifest"]
            or len(figure.get("series", [])) != 1
        ):
            raise ValueError("source figure manifest identity differs")
        series = figure["series"][0]
        if series.get("run_id") != row["authorized_run_id"]:
            raise ValueError("source figure run identity differs")
        state_record = series.get("canonical_state", {})
        state_path = Path(str(state_record.get("path", "")))
        if not state_path.is_absolute():
            state_path = figure_path.parent / state_path
        state_path = state_path.resolve()
        if not state_path.is_file() or not state_path.is_relative_to(run_dir):
            raise ValueError("source state is missing or escapes its run")
        state_sha256 = _sha256(state_path)
        if state_sha256 != str(state_record.get("sha256", "")).upper():
            raise ValueError("source state SHA-256 differs")
        state_outputs = [
            record
            for record in manifest.get("outputs", [])
            if record_path(record, base_dir=run_dir) == state_path
        ]
        if len(state_outputs) != 1:
            raise ValueError("source state is not uniquely frozen by its run manifest")
    except (AssertionError, KeyError, OSError, TypeError, ValueError) as error:
        return "FAILED", str(error), None
    return (
        "READY",
        "verified success source run",
        {
            "experiment_id": row["experiment_id"],
            "project_id": row["project_id"],
            "run_id": row["authorized_run_id"],
            "run_manifest_path": str(manifest_path),
            "figure_manifest_path": str(figure_path),
            "state_path": str(state_path),
            "state_sha256": state_sha256,
        },
    )
