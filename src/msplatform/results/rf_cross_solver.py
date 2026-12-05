"""Read explicit, verified RF comparison sources without selecting executable code."""
from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path

from msplatform.analysis.numerical_observables import resolve_primary_state
from msplatform.io.manifest_records import record_path
from msplatform.io.rf_transport_observations import uses_canonical_transport_tables


def load_json_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"RF source JSON must be an object: {path}")
    return value


def config_input_path(config: dict, name: str, *, run: Path) -> Path:
    if not isinstance(config.get("inputs"), Mapping) or name not in config["inputs"]:
        raise ValueError(f"Source run config lacks input {name}.")
    value = config["inputs"][name]
    if isinstance(value, Mapping):
        return record_path(value, base_dir=run).resolve(strict=True)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Source config input path differs: {name}")
    path = Path(value)
    if not path.is_absolute():
        path = Path(config["project_root"])/path
    return path.resolve(strict=True)


def read_comparison_source(path: Path, *, verify_manifest, solver: str | None = None, mode: str | None = None) -> dict:
    """The caller holds the Store claim/historical records through publication."""
    verify_manifest(path, require_status="success", require_project="rf_multipole_ion_optics")
    manifest = load_json_object(path)
    run = path.parent
    config_path = record_path(manifest["run_config"], base_dir=run).resolve(strict=True)
    config = load_json_object(config_path)
    for key in ("run_id", "project", "mode"):
        if config.get(key) != manifest.get(key):
            raise ValueError(f"Source manifest and run config {key} differ.")
    if uses_canonical_transport_tables(config):
        if solver not in {"SIMION", "COMSOL"} or mode != "transport_no_collision":
            raise ValueError("typed finite RF source is not an interface readiness record")
        state = resolve_primary_state(manifest, config, solver, run=run)
        return dict(manifest=manifest, config=config, config_path=config_path, run=run, state=state)
    state = (run/"results/particle_state.csv").resolve(strict=True)
    matches = [record for record in manifest.get("outputs", [])
        if record_path(record, base_dir=run).resolve() == state]
    if len(matches) != 1:
        raise ValueError("RF comparison source must declare its exact particle-state output")
    return dict(manifest=manifest, config=config, config_path=config_path, run=run, state=state)



def _historical_comparison_v2_mode(document: dict) -> str:
    """Decode the exact recorded schema2 field; never author or select execution."""
    if type(document.get("schema_version")) is not int or document["schema_version"] != 2 or "mode" in document:
        raise ValueError("historical RF comparison schema2 identity differs")
    value = document.get("workflow")
    if not isinstance(value, str):
        raise ValueError("historical RF comparison mode is missing")
    return value


def validate_comparison_result(document: dict, role: str, mode: str) -> None:
    """Admit current scientific results or an exact immutable schema2 record."""
    if not isinstance(document, dict):
        raise ValueError(f"{mode} comparison result identity is invalid")
    version = document.get("schema_version")
    if type(version) is not int:
        raise ValueError(f"{mode} comparison result identity is invalid")
    if version == 3:
        selected = document.get("mode")
        if "workflow" in document:
            raise ValueError("current RF comparison has mixed result identities")
    elif version == 2:
        selected = _historical_comparison_v2_mode(document)
    else:
        raise ValueError(f"{mode} comparison result identity is invalid: unsupported schema")
    if (document.get("role") != role or selected != mode or document.get("execution_status") != "success"
            or document.get("status") not in {"PASS", "FAIL", "NOT_EVALUATED"}
            or not isinstance(document.get("gates"), dict)):
        raise ValueError(f"{mode} comparison result identity is invalid")



def validate_recorded_event_columns(table: Mapping, expected_columns: list[str]) -> None:
    """Preserve CSV's exact declared column order after its single row decoding."""
    if table:
        columns = list(next(iter(table.values())))
        if columns != expected_columns:
            raise ValueError(f"particle-state columns differ: {columns}")
