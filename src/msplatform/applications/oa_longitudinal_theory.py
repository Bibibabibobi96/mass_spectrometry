"""Source-bound report for OA axial ideal analytic closure."""
from __future__ import annotations
import json
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError
from msplatform.assembly.models.oa_tof.axial_ideal import compute_axial_closure
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, guarded_input_records


def _package_resource(relative: str) -> Path:
    parts = Path(relative).parts
    if parts[:2] != ("src", "msplatform") or ".." in parts:
        raise PhysicsContractError(f"resource must be package-relative: {relative}")
    return Path(str(files("msplatform").joinpath(*parts[2:]))).resolve(strict=True)


def _load_json(path: Path) -> Mapping[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise PhysicsContractError(f"{path} must contain a JSON object")
    return payload


def analyze_axial_ideal_closure(contract_path: Path, *, output: Path | None = None) -> dict:
    """Read and hold the original three author resources for the Arm 8 receipt."""
    contract_path = contract_path.resolve(strict=True)
    contract_record = file_record(contract_path, 'required_evidence')
    outputs = () if output is None else (output,)
    with guarded_input_records((contract_record,), output_paths=outputs) as verify_contract:
        contract = _load_json(contract_path)
        verify_contract()
        resolved_path = _package_resource(contract['resolved_geometry_path'])
        profile_path = _package_resource(contract['layout_profile_registry_path'])
        records = [file_record(path, 'required_evidence') for path in (resolved_path, profile_path)]
        with guarded_input_records(records, output_paths=outputs) as verify_resources:
            resolved = _load_json(resolved_path)
            verify_resources()
            profiles = _load_json(profile_path)
            verify_resources()
            receipt = compute_axial_closure(contract, resolved, profiles, input_records={
                'contract': {'path': str(contract_path), 'sha256': contract_record['sha256']},
                'resolved_geometry': {'path': str(resolved_path), 'sha256': records[0]['sha256']},
                'layout_profile': {'registry_path': str(profile_path),
                    'registry_sha256': records[1]['sha256'], 'layout_profile_id': contract['layout_profile_id']},
            })
            verify_resources()
            verify_contract()
            if output is not None:
                write_json_atomic(output, receipt, allow_nan=False, replace=False)
            return receipt
