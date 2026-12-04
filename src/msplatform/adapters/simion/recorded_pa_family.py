"""Read exact archived flat PA manifests/receipts; never select or copy runtime inputs."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.adapters.simion.pa_identity import PAFamilyCacheError
from msplatform.adapters.simion import pa_family_records as _records
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record


def _frozen_document(record: Mapping[str, Any]):
    bound = validate_file_record(record, "recorded PA document")
    path = Path(record_path(bound))
    if not Path(bound["path"]).is_absolute():
        raise PAFamilyCacheError("recorded PA document requires its exact absolute manifest record")
    verify_record("recorded PA document", bound)
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict):
        raise PAFamilyCacheError("recorded PA document must be an object")
    return path, bound, document


def read_recorded_pa_family(manifest_record: Mapping[str, Any], *,
                            expected_cache_key: str | None = None,
                            expected_filenames: Sequence[str] | None = None,
                            verify_payload: bool = True) -> dict[str, Any]:
    """Verify one explicitly bound historical schema1/2 generation without mutation."""
    path, bound, document = _frozen_document(manifest_record)
    if path.name != _records.MANIFEST_NAME or document.get("schema_version") not in (1, 2):
        raise PAFamilyCacheError("recorded flat PA family requires its original schema1/2 manifest")
    result = _records.validate_pa_family_cache_generation(path.parent,
        expected_cache_key=expected_cache_key, expected_filenames=expected_filenames, verify_payload=verify_payload)
    verify_record("recorded PA document after reading", bound)
    return result


def read_recorded_pa_subset(manifest_record: Mapping[str, Any], filenames: Sequence[str], *,
                            expected_cache_key: str | None = None) -> dict[str, Any]:
    """Read exact detached historical members without opening unconsumed native siblings."""
    path, bound, document = _frozen_document(manifest_record)
    if path.name != _records.MANIFEST_NAME or document.get("schema_version") not in (1, 2):
        raise PAFamilyCacheError("recorded flat PA family requires its original schema1/2 manifest")
    result = _records.validate_pa_family_cache_subset(path.parent, filenames, expected_cache_key=expected_cache_key)
    verify_record("recorded PA document after reading", bound)
    return result


def read_recorded_pa_transaction(transaction_record: Mapping[str, Any]) -> dict[str, Any]:
    """Decode an exact old transaction for cold evidence; never resume its writer."""
    path, bound, document = _frozen_document(transaction_record)
    if document.get("schema_version") != 1 or "store_key" in document:
        raise PAFamilyCacheError("recorded flat PA transaction requires its original schema1 receipt")
    result = _records.read_pa_transaction_metadata(path, cache_key=document["cache_key"],
        identity=document["identity"], filenames=document["filenames"])
    verify_record("recorded PA transaction after reading", bound)
    return result
