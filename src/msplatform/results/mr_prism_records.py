"""Read exact current or sealed historical prism model records without executing transport."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any
from msplatform.io.manifest_records import record_path, require_completed_terminal_publication, verify_record
from msplatform.results.mr_physical_model import read_recorded_mr_model

MODES = {
    "two_prism_segmented_voltage_branch_coverage": ("mrtof_two_prism_segmented_voltage_branch_coverage", "coverage_complete"),
    "two_prism_segmented_voltage_branch_continuation": ("mrtof_two_prism_segmented_voltage_branch_continuation", "continuation_complete"),
}


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Prism record must be a JSON object")
    return value


def _model_record(manifest: dict) -> tuple[dict, int]:
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        raise ValueError("Prism manifest lacks input records")
    present = [key for key in ("physical_model", "downstream_contract") if key in inputs]
    if len(present) != 1:
        raise ValueError("Prism manifest requires one exclusive model input role")
    key = present[0]
    record = inputs[key]
    version = 2 if key == "physical_model" else 1
    expected = "mr_physical_model_v2.json" if version == 2 else "simion_candidate_two_zone.json"
    if not isinstance(record, dict) or Path(str(record.get("path", ""))).name != expected:
        raise ValueError("Prism model filename differs from its identity version")
    opposite = "simion_candidate_two_zone.json" if version == 2 else "mr_physical_model_v2.json"
    if any(isinstance(item, dict) and Path(str(item.get("path", ""))).name == opposite for item in inputs.values()):
        raise ValueError("Prism manifest mixes model member versions")
    return record, version


def _summary_record(manifest: dict) -> dict:
    records = manifest.get("outputs")
    if not isinstance(records, list):
        raise ValueError("Prism manifest lacks output records")
    matches = [record for record in records if isinstance(record, dict) and Path(str(record.get("path", ""))).name == "summary.json"]
    if len(matches) != 1:
        raise ValueError("Prism manifest requires exactly one summary record")
    return matches[0]


def _identity(manifest: dict, version: int) -> None:
    projects = ("multi_reflection_tof",) if version == 2 else ("multi_reflection_tof", "parallel_mirror_dual_stripe_mr_tof")
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 2
            or manifest.get("mode") not in MODES or manifest.get("project") not in projects
            or manifest.get("status") != "success"):
        raise ValueError("Prism manifest has an unsupported identity")


def _summary_identity(summary: dict, manifest: dict, model_record: dict, *, require_managed_completion: bool = False) -> None:
    role, completion = MODES[manifest['mode']]
    if summary.get('status') == 'success':
        scientific_complete = summary.get('scientific_status') == completion
    else:
        # Original standalone scientific summaries are exact archived data.
        # They never admit a fresh managed continuation, even with a v2 model.
        scientific_complete = summary.get('status') == completion and 'scientific_status' not in summary
        if scientific_complete and require_managed_completion:
            raise ValueError('Historical scientific summary is read-only; current execution requires managed success and explicit scientific completion')
    if (type(summary.get('schema_version')) is not int or summary['schema_version'] != 1
            or summary.get('role') != role or not scientific_complete
            or str(summary.get('inputs', {}).get('contract_sha256', '')).upper() != str(model_record.get('sha256', '')).upper()):
        raise ValueError('Prism summary differs from its model or scientific identity')


def read_prism_records(manifest_path: Path, *, require_current: bool = False) -> dict[str, Any]:
    """Verify the complete declared record set; legacy v1 is data-only admission."""
    path = Path(manifest_path).resolve(strict=True)
    require_completed_terminal_publication(path)
    manifest = _read(path)
    model_record, version = _model_record(manifest)
    _identity(manifest, version)
    if require_current and version != 2:
        raise ValueError("Current prism execution requires physical_model schema 2; historical source is read-only")
    verify_record("prism run configuration", manifest["run_config"], base_dir=path.parent)
    config = _read(record_path(manifest["run_config"], base_dir=path.parent))
    if type(config.get("schema_version")) is not int or config["schema_version"] != 2 or any(config.get(key) != manifest.get(key) for key in ("run_id", "project", "mode")):
        raise ValueError("Prism configuration and manifest identities differ")
    for key, record in manifest["inputs"].items():
        verify_record("prism input " + key, record, base_dir=path.parent)
    for record in manifest.get("outputs", []):
        verify_record("prism output", record, base_dir=path.parent)
    model_path = record_path(model_record, base_dir=path.parent)
    key = "physical_model" if version == 2 else "downstream_contract"
    configured_inputs = config.get("inputs", {})
    if not isinstance(configured_inputs, dict) or set(configured_inputs) & {"physical_model", "downstream_contract"} != {key}:
        raise ValueError("Prism configuration and manifest model roles differ")
    configured = configured_inputs[key]
    configured_record = {"path": configured} if isinstance(configured, str) else configured
    if not isinstance(configured_record, dict) or record_path(configured_record, base_dir=record_path(manifest["run_config"], base_dir=path.parent).parent) != model_path:
        raise ValueError("Prism configured model path differs from its manifest record")
    model = read_recorded_mr_model(model_path)
    if model["schema_version"] != version:
        raise ValueError("Prism model bytes differ from the declared identity version")
    summary_record = _summary_record(manifest)
    summary = _read(record_path(summary_record, base_dir=path.parent))
    _summary_identity(summary, manifest, model_record, require_managed_completion=require_current)
    if manifest["mode"] == "two_prism_segmented_voltage_branch_continuation":
        parent = _read(record_path(manifest["inputs"]["parent_coverage_run_manifest"], base_dir=path.parent))
        parent_model, parent_version = _model_record(parent)
        _identity(parent, parent_version)
        parent_summary_record = _summary_record(parent)
        frozen_summary_record = manifest["inputs"]["parent_coverage_summary"]
        if (parent["mode"] != "two_prism_segmented_voltage_branch_coverage" or parent_version != version
                or str(parent_model.get("sha256", "")).upper() != str(model_record.get("sha256", "")).upper()
                or str(parent_summary_record.get("sha256", "")).upper() != str(frozen_summary_record.get("sha256", "")).upper()
                or str(summary["inputs"].get("coverage_summary_sha256", "")).upper() != str(frozen_summary_record.get("sha256", "")).upper()):
            raise ValueError("Prism continuation changed its bound coverage ancestry")
        _summary_identity(_read(record_path(frozen_summary_record, base_dir=path.parent)), parent, model_record, require_managed_completion=require_current)
    return dict(model_input_version=version, mode=manifest["mode"],
        model_record=dict(model_record, path=str(model_path)),
        summary_record=dict(summary_record, path=str(record_path(summary_record, base_dir=path.parent))))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--require-current", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(read_prism_records(args.manifest, require_current=args.require_current)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
