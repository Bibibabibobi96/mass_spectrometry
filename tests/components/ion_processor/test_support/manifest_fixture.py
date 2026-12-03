"""Fixture-only selection of inert outputs for the public manifest publisher."""
from pathlib import Path
import json
from msplatform.execution.manifest_publication import publish_run_manifest, resolve_path
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api


def publish_fixture_manifest(run: Path, status: str) -> dict:
    """Publish explicitly inert test payloads through the existing shared publisher."""
    if status not in {"success", "failed"}:
        raise ValueError("native run requires a terminal status")
    config = json.loads((run/"run_config.json").read_text(encoding="utf-8-sig"))
    project_root = Path(config["project_root"]).resolve() if config.get("project_root") else None
    input_paths = {resolve_path(value, run.resolve(), project_root)
                   for value in config.get("inputs", {}).values() if isinstance(value, str)}
    outputs = sorted(path for path in run.rglob("*") if path.is_file()
                     and path.resolve() not in input_paths
                     and path.name not in {"run_manifest.json", "run_config.json"}
                     and not path.name.startswith("."))
    return publish_run_manifest(run/"run_config.json", status,
                                software=["SIMION 2020", "Python 3.11"], output_paths=outputs, retention_api=_manifest_retention_api)
