"""Read exact historical Stripe authority records without executing the producer."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import named_manifest_record, record_path, verify_record
from msplatform.results.mr_physical_model import read_recorded_mr_model
from msplatform.contracts.machine_contracts import ModelContractError
_PROJECT_ID = "multi_reflection_tof"
_OPERATING_SEED_MODE = "dual_stripe_paper_theory_instance_seed"

def read_seed_authority_records(manifest_path: Path) -> dict[str, Any]:
    """Derive parameter authority from an integrity-checked managed seed run."""
    path = manifest_path.resolve()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ModelContractError(f"managed Stripe manifest is not readable JSON: {path}") from error
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 2:
        raise ModelContractError("managed Stripe authority input requires a schema-v2 manifest")
    if (
        manifest.get("status") != "success"
        or manifest.get("project") != _PROJECT_ID
        or manifest.get("mode") != _OPERATING_SEED_MODE
    ):
        raise ModelContractError("managed Stripe manifest has the wrong terminal status, project, or mode")
    try:
        verify_record("run_config", manifest["run_config"], base_dir=path.parent)
        for name, record in manifest.get("inputs", {}).items():
            verify_record(f"input {name}", record, base_dir=path.parent)
        for index, record in enumerate(manifest.get("outputs", []), start=1):
            verify_record(f"output {index}", record, base_dir=path.parent)
    except (AssertionError, KeyError, TypeError, ValueError) as error:
        raise ModelContractError(f"managed Stripe manifest integrity failed: {error}") from error
    summary_record = named_manifest_record(manifest.get("outputs"), "summary.json", error_type=ModelContractError)
    inputs = manifest.get("inputs", {})
    if "physical_model" in inputs:
        contract_record = named_manifest_record(inputs, "mr_physical_model_v2.json", error_type=ModelContractError)
        if inputs["physical_model"] != contract_record or "downstream_contract" in inputs:
            raise ModelContractError("current Stripe source requires only its physical_model input role")
        if any(Path(str(record.get("path", ""))).name == "simion_candidate_two_zone.json" for record in inputs.values() if isinstance(record, dict)):
            raise ModelContractError("Stripe source mixes current and recorded model identities")
    else:
        contract_record = named_manifest_record(inputs, "simion_candidate_two_zone.json", error_type=ModelContractError)
    summary_path = record_path(summary_record, base_dir=path.parent)
    contract_path = record_path(contract_record, base_dir=path.parent)
    try:
        source_summary = json.loads(summary_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ModelContractError("managed Stripe summary is not readable JSON") from error
    try:
        source_contract = read_recorded_mr_model(contract_path)
    except (OSError, json.JSONDecodeError) as error:
        raise ModelContractError("managed Stripe input contract is not readable JSON") from error
    if source_contract["schema_version"] != (2 if "physical_model" in inputs else 1):
        raise ModelContractError("Stripe source model contents differ from the declared identity")
    if (
        not isinstance(source_summary, dict)
        or source_summary.get("role") != "mrtof_dual_stripe_paper_theory_instance_specific_operating_seed_family"
    ):
        raise ModelContractError("managed Stripe summary has the wrong role")
    return dict(manifest=manifest, source_summary=source_summary, source_contract=source_contract, manifest_sha256=file_sha256(path), summary_sha256=str(summary_record.get("sha256", "")).upper())
