"""Read exact frozen MR corridor documents without touching native PA payloads.

This is a read-only receipt boundary for current and recorded four-file inputs;
it does not admit a source author for a new native execution.
"""
from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import ModelContractError

IDENTITY_NAME = "native_corridor_identity.json"
PLAN_NAME = "native_corridor_plan.json"
RECIPE_NAME = "native_corridor_response_recipe.json"
MANIFEST_NAME = "native_corridor_freeze_manifest.json"
FROZEN_NAMES = (IDENTITY_NAME, PLAN_NAME, RECIPE_NAME, MANIFEST_NAME)


def _parse_json(payload: bytes, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be a JSON object")
    return value


def _load_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ModelContractError(f"{label} is unreadable") from exc
    return _parse_json(payload, label=label)


def _sha256(value: object, *, label: str) -> str:
    text = str(value).upper()
    if len(text) != 64 or any(character not in "0123456789ABCDEF" for character in text):
        raise ModelContractError(f"{label} must be one SHA-256")
    return text


def read_frozen_corridor_inputs(directory: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, str]]:
    """Return documents and hashes from the same verified small-file bytes."""

    root = directory.resolve()
    if not root.is_dir() or root.is_symlink():
        raise ModelContractError("native corridor frozen input directory is invalid")
    if {path.name for path in root.iterdir()} != set(FROZEN_NAMES):
        raise ModelContractError("native corridor frozen input inventory differs")
    manifest = _load_json(root / FROZEN_NAMES[3], label="native corridor freeze manifest")
    if manifest.get("role") != "mrtof_native_corridor_frozen_inputs" or manifest.get("status") != "frozen":
        raise ModelContractError("native corridor freeze manifest identity differs")
    records = manifest.get("files")
    if not isinstance(records, list) or len(records) != 3 or {record.get("name") for record in records if isinstance(record, dict)} != set(FROZEN_NAMES[:3]):
        raise ModelContractError("native corridor freeze manifest inventory differs")
    payloads, hashes = {}, {}
    for record in records:
        if not isinstance(record, dict) or set(record) != {"name", "bytes", "sha256"}:
            raise ModelContractError("native corridor freeze file record differs")
        path = root / str(record["name"])
        try:
            if not path.is_file():
                raise OSError('not a file')
            payload = path.read_bytes()
        except OSError as exc:
            raise ModelContractError(f"native corridor frozen input identity differs: {path.name}") from exc
        digest = hashlib.sha256(payload).hexdigest().upper()
        if len(payload) != record['bytes'] or digest != _sha256(record['sha256'],label='freeze file hash'):
            raise ModelContractError(f"native corridor frozen input identity differs: {path.name}")
        payloads[path.name], hashes[path.name] = payload, digest
    identity = _parse_json(payloads[IDENTITY_NAME],label="native corridor identity")
    plan = _parse_json(payloads[PLAN_NAME],label="native corridor plan")
    recipe = _parse_json(payloads[RECIPE_NAME],label="native corridor response recipe")
    if plan.get("role") != "mrtof_analyzer_full_flight_native_corridor":
        raise ModelContractError("native corridor plan identity differs")
    recipes = recipe.get("response_recipes")
    if recipe.get("role") != "mrtof_native_corridor_response_recipe" or not isinstance(recipes, list) or [entry.get("local_id") for entry in recipes if isinstance(entry, dict)] != list(range(1, 9)):
        raise ModelContractError("native corridor response recipe differs")
    return identity, plan, recipe, hashes
