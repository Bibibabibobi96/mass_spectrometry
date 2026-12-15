"""Read and bind the explicit clock-authority files without discovering a workspace."""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from msplatform.contracts.clock import bind_clock_authority_identity, validate_clock_authority_structure
from msplatform.contracts.machine_contracts import SCHEMA_DIR
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import read_verified_bytes

SCHEMA_PATH = SCHEMA_DIR / 'canonical_clock_authority.schema.json'
FROZEN_PACKAGE_RESOURCES = ('contracts/schemas/canonical_clock_authority.schema.json',)


def validate_clock_authority(contract_path: Path, repository_root: Path) -> dict[str, Any]:
    """Validate the clock schema, contained authority path and actual file SHA."""
    contract = json.loads(contract_path.read_text(encoding='utf-8-sig'))
    return _validate_clock_document(contract, repository_root)


def _validate_clock_document(contract: dict, repository_root: Path, *, authority_sha256: str | None = None) -> dict[str, Any]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
    validate_clock_authority_structure(contract, schema)
    authority_path = (repository_root / contract['authority']['path']).resolve()
    root = repository_root.resolve()
    if authority_path != root and root not in authority_path.parents:
        raise ValueError('clock authority path escapes the repository')
    if not authority_path.is_file():
        raise ValueError('clock authority file is missing')
    return bind_clock_authority_identity(contract, file_sha256(authority_path) if authority_sha256 is None else authority_sha256)


def validate_clock_reference(reference: Mapping, *, label: str = 'clock') -> tuple[Path, bytes, dict[str, Any]]:
    """Validate an explicit frozen contract and authority under its original data root."""
    if not isinstance(reference, Mapping) or set(reference) != {'contract', 'authority', 'data_root'}:
        raise ValueError(f'{label} authority requires contract/authority records and explicit data_root')
    root = Path(reference['data_root'])
    if not root.is_absolute() or any(not Path(reference[key]['path']).is_absolute() for key in ('contract', 'authority')):
        raise ValueError(f'{label} authority paths must be explicit absolute paths')
    payload = read_verified_bytes(label + ' contract', dict(reference['contract']))
    contract = json.loads(payload.decode('utf-8-sig'))
    pointer = Path(contract['authority']['path'])
    if pointer.is_absolute():
        raise ValueError('owned model clock profile requires a relative authority path; original contract is not rewritten')
    authority = (root / pointer).resolve()
    if authority != Path(reference['authority']['path']).resolve() or not authority.is_relative_to(root.resolve()):
        raise ValueError('model epoch record differs from the actual contract authority path')
    authority_bytes = read_verified_bytes(label + ' authority', dict(reference['authority']))
    receipt = _validate_clock_document(contract, root, authority_sha256=str(reference['authority']['sha256']).upper())
    return authority.relative_to(root.resolve()), authority_bytes, receipt
