"""Recorded schema2/3 source-receipt fixture codec; not a current producer."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.contracts.machine_contracts import ModelContractError




def _particle_source_record(
    path: Path, particle_source: dict[str, Any], count_key: str,
    source_profile_id: str | None = None,
) -> dict[str, Any]:
    """Bind the sole standard-beam source to SIMION's one-based ion identities."""
    count = particle_source[count_key]
    if type(count) is not int or count <= 0:
        raise ModelContractError("particle source count must be a positive integer")
    particle_ids = list(range(1, count + 1))
    identity = json.dumps(particle_ids, separators=(",", ":")).encode("utf-8")
    return {"filename": path.name, "sha256": file_sha256(path).lower(),
            "particle_count_contract_key": count_key, "particle_count": count,
            "source_profile_id": source_profile_id,
            "expected_particle_ids": particle_ids,
            "expected_particle_ids_sha256": hashlib.sha256(identity).hexdigest()}
