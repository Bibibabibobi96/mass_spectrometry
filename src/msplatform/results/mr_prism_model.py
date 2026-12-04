"""Read the sealed measured P model; no field payload or controller is opened."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.manifest_records import record_path, require_completed_terminal_publication, verify_record


def _object(path: Path, label: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ModelContractError(label + ' must be a JSON object')
    return value


def read_prism_model(manifest_path: Path, workpoint_contract: Mapping[str, Any]) -> tuple[dict[str, Any], Path]:
    """Decode the existing manifest-bound decision and its explicit real anchor.

    This is recorded evidence, not a new physics author or a qualification.
    Transport eligibility remains with the existing scientific controller.
    """
    manifest_path = Path(manifest_path).resolve(strict=True)
    require_completed_terminal_publication(manifest_path)
    manifest = _object(manifest_path, 'prior P decision manifest')
    if manifest.get('status') != 'success' or manifest.get('project') != 'multi_reflection_tof':
        raise ModelContractError('prior P decision manifest must be published successful evidence')
    inputs = manifest.get('inputs', {})
    for name in ('baseline_manifest', 'workpoint_contract'):
        if name not in inputs:
            raise ModelContractError(f'prior P decision is missing registered {name}')
        verify_record(name, inputs[name], base_dir=manifest_path.parent)
    if _object(record_path(inputs['workpoint_contract'], base_dir=manifest_path.parent), 'prior contract') != workpoint_contract:
        raise ModelContractError('prior P decision uses a different workpoint contract')
    decisions = []
    for record in manifest.get('outputs', []):
        path = record_path(record, base_dir=manifest_path.parent)
        if path.suffix.lower() == '.json':
            verify_record('prior P decision output', record, base_dir=manifest_path.parent)
            value = _object(path, 'prior P output')
            if value.get('role') == 'mrtof_prism_preclosure_decision':
                decisions.append(value)
    if len(decisions) != 1:
        raise ModelContractError('prior P manifest must register exactly one P decision')
    anchor = record_path(inputs['baseline_manifest'], base_dir=manifest_path.parent)
    if Path(decisions[0]['anchor_manifest']).resolve() != anchor.resolve():
        raise ModelContractError('prior P decision anchor differs from registered source')
    return decisions[0], anchor
