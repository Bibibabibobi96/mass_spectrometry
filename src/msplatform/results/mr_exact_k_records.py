"""Read exact-K terminal records and their immutable provenance without executing science."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import named_manifest_record, record_path, verify_record
from msplatform.results.mr_physical_model import read_recorded_mr_model

def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} is not readable JSON: {path}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def read_exact_k_records(manifest_path: Path) -> dict[str, Any]:
    """Verify every original input/output record before selecting the data closure."""
    path = manifest_path.resolve()
    manifest_dir = path.parent
    manifest = _load_json(path, "exact-K run manifest")
    if (
        manifest.get("schema_version") != 2
        or manifest.get("project") != "multi_reflection_tof"
        or manifest.get("mode") != "analytic_mirror_exact_k_operating_point"
        or manifest.get("status") != "success"
    ):
        raise ValueError("exact-K manifest has the wrong identity or terminal status")
    try:
        verify_record("run_config", manifest["run_config"], base_dir=manifest_dir)
        for name, record in manifest.get("inputs", {}).items():
            verify_record(f"input {name}", record, base_dir=manifest_dir)
        for index, record in enumerate(manifest.get("outputs", []), start=1):
            verify_record(f"output {index}", record, base_dir=manifest_dir)
    except (AssertionError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"exact-K manifest integrity failed: {error}") from error
    summary_record = named_manifest_record(manifest.get("outputs"), "summary.json", "exact-K summary")
    summary_path = record_path(summary_record, base_dir=manifest_dir)
    summary = _load_json(summary_path, "exact-K summary")
    version = summary.get("schema_version")
    if type(version) is not int or version not in (2, 3):
        raise ValueError("exact-K summary has an unsupported model identity version")
    current = version == 3
    filename = "mr_physical_model_v2.json" if current else "simion_candidate_two_zone.json"
    forbidden = "simion_candidate_two_zone.json" if current else "mr_physical_model_v2.json"
    if any(Path(str(record.get("path", ""))).name == forbidden
           for record in manifest.get("inputs", {}).values() if isinstance(record, dict)):
        raise ValueError("exact-K manifest mixes current and recorded model identities")
    contract_record = named_manifest_record(manifest.get("inputs"), filename, "frozen physical model")
    if current and (manifest["inputs"].get("physical_model") != contract_record
                    or "candidate_contract" in manifest["inputs"]):
        raise ValueError("exact-K current manifest requires only the physical_model input role")
    contract_path = record_path(contract_record, base_dir=manifest_dir)
    model = read_recorded_mr_model(contract_path)
    if model["schema_version"] != (2 if current else 1):
        raise ValueError("exact-K model contents differ from the declared identity version")
    parent_record = named_manifest_record(
        manifest.get("inputs"), "parent_mirror_run_manifest.json", "parent mirror manifest"
    )
    return dict(manifest=manifest, manifest_path=path, manifest_sha256=file_sha256(path),
        contract_record=contract_record, parent_record=parent_record, summary_record=summary_record,
        contract_path=contract_path, summary_path=summary_path, model_identity_version=version)


def read_exact_k_summary(records: dict[str, Any], *, expected_status: str) -> dict[str, Any]:
    """Read the original summary and require its exact recorded ancestry."""
    contract_record, parent_record = records["contract_record"], records["parent_record"]
    summary = _load_json(records["summary_path"], "exact-K summary")
    current = records["model_identity_version"] == 3
    scientific_status = summary.get("scientific_status") if current else summary.get("status")
    if (
        type(summary.get("schema_version")) is not int
        or summary.get("schema_version") != records["model_identity_version"]
        or summary.get("role") != "mrtof_exact_k_mirror_energy_operating_point"
        or (current and summary.get("status") != "success")
        or scientific_status != expected_status
        or summary.get("qualification") != "solver_neutral_2d_system_selection__not_simion_voltage_authority"
    ):
        raise ValueError("exact-K summary is not an accepted solver-neutral Candidate")
    identity = summary.get("input")
    if not isinstance(identity, dict):
        raise ValueError("exact-K summary lacks input identity")
    key = "physical_model" if current else "contract"
    forbidden = "contract" if current else "physical_model"
    if forbidden in identity:
        raise ValueError("exact-K summary mixes current and recorded model identities")
    summary_contract = identity.get(key)
    summary_parent = identity.get("mirror_manifest")
    if not isinstance(summary_contract, dict) or not isinstance(summary_parent, dict):
        raise ValueError("exact-K summary input identity is incomplete")
    if (
        str(summary_contract.get("sha256", "")).upper()
        != str(contract_record.get("sha256", "")).upper()
        or str(summary_parent.get("sha256", "")).upper()
        != str(parent_record.get("sha256", "")).upper()
    ):
        raise ValueError("exact-K summary hash chain differs from its manifest")
    return summary
