"""SIMION standalone PA identity selection; byte-count checks never rehash payloads."""
from __future__ import annotations
import re
from pathlib import Path
from typing import Any, Mapping
from msplatform.io.file_identity import file_sha256
from msplatform.contracts.machine_contracts import ModelContractError

_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")

def require_standalone_pa(path: Path, expected_bytes: object, expected_sha: object, *, message: str) -> Path:
    """Check the native path and sealed identity without rehashing a large PA."""
    if (path.suffix.lower() != ".pa" or not isinstance(expected_bytes, int)
            or not isinstance(expected_sha, str) or _SHA256.fullmatch(expected_sha) is None
            or not path.is_file() or path.stat().st_size != expected_bytes):
        raise ModelContractError(message)
    return path


def component_source_record(
    role: str, request: Mapping[str, Any], *, project_id: str, read_document,
) -> dict[str, Any]:
    manifest_path = Path(str(request.get("manifest_path", ""))).resolve()
    manifest = read_document(manifest_path, f"{role} source manifest")
    if manifest.get("status") != "success" or manifest.get("project") != project_id:
        raise ModelContractError(f"{role} source manifest is not verified successful project evidence")
    pa_path = Path(str(request.get("pa_path", ""))).resolve()
    if pa_path.suffix.lower() != ".pa":
        raise ModelContractError(f"{role} must be a standalone .pa, not a PA-family member")
    records = manifest.get("outputs")
    if not isinstance(records, list):
        raise ModelContractError(f"{role} source manifest lacks outputs")
    matching = [record for record in records if isinstance(record, Mapping)
                and Path(str(record.get("path", ""))).resolve() == pa_path]
    if len(matching) != 1:
        raise ModelContractError(f"{role} PA is not uniquely bound by its source manifest")
    record = matching[0]
    expected_bytes = record.get("bytes")
    expected_sha = record.get("sha256")
    if (not isinstance(expected_bytes, int) or expected_bytes < 1
            or not isinstance(expected_sha, str) or _SHA256.fullmatch(expected_sha) is None):
        raise ModelContractError(f"{role} PA source record lacks a valid immutable identity")
    require_standalone_pa(pa_path, expected_bytes, expected_sha,
                          message=f"{role} PA byte count is unavailable or differs from its source record")
    return {
        "role": role,
        "source_kind": "mrtof_manifest",
        "pa_path": str(pa_path),
        "bytes": expected_bytes,
        "sha256": expected_sha.upper(),
        "source_manifest_path": str(manifest_path),
        "source_manifest_sha256": file_sha256(manifest_path),
    }
