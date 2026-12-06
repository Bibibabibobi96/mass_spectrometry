"""Validate fractional RF PA identities, native completions and family inventory.

No manifest admission, ancestry traversal, publication or command execution lives here.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from msplatform.contracts.rf_pa_identity import validate_pa_core_inventory
from msplatform.io.strict_json import require_exact_keys, require_number


PROJECT = "rf_multipole_ion_optics"
CHECKPOINT_NAME = "simion_field_checkpoint.json"
ROLE = "multipole_simion_field_checkpoint"


def confirmed_native(record: dict[str, Any]) -> bool:
    observation = record.get("observation", {})
    if observation.get("exit_confirmed") is not True or type(observation.get("returncode")) is not int or observation["returncode"] != 0:
        return False
    for key in ("process_id", "process_started_at_utc_ticks"):
        if type(observation.get(key)) is not int or observation[key] <= 0:
            raise ValueError(f"RF native completion lacks its actual {key}")
    return True


def validate_identity(value: dict[str, Any]) -> dict[str, Any]:
    """Validate only the static native basis inputs, excluding source and Fly."""
    require_exact_keys(value, {"schema_version", "role", "gem_sha256", "gem_includes", "grid", "cell_mm",
        "surface", "response_ids", "simion_executable_sha256", "gem2pa_arguments",
        "refine_arguments"}, "RF field identity")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1 or value["role"] != "multipole_simion_field_identity":
        raise ValueError("RF field identity version or role differs")
    if not isinstance(value["gem_includes"], dict) or any(Path(name).name != name for name in value["gem_includes"]):
        raise ValueError("RF field GEM include names differ")
    for name, digest in [(name, value[name]) for name in ("gem_sha256", "simion_executable_sha256")] + list(value["gem_includes"].items()):
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789ABCDEF" for c in digest):
            raise ValueError(f"RF field {name} is invalid")
    if value["surface"] != "fractional":
        raise ValueError("RF checkpoint supports the existing fractional surface only")
    if len(value["grid"]) != 3 or any(type(n) is not int or n < 1 for n in value["grid"]):
        raise ValueError("RF field grid differs")
    if len(value["cell_mm"]) != 3:
        raise ValueError("RF field cell size differs")
    for n in value["cell_mm"]:
        if require_number(n, "RF field cell size") <= 0:
            raise ValueError("RF field cell size must be positive")
    ids = value["response_ids"]
    if not isinstance(ids, list) or not ids or any(type(n) is not int or n < 1 for n in ids) or ids != sorted(set(ids)):
        raise ValueError("RF field response namespace differs")
    for name, verb in (("gem2pa_arguments", "gem2pa"), ("refine_arguments", "refine")):
        arguments = value[name]
        if not isinstance(arguments, list) or not arguments or any(not isinstance(s, str) or not s for s in arguments) or verb not in arguments:
            raise ValueError(f"RF field {name} differs")
    return value


def _field_member_paths(stem: Path, response_ids: list[int]) -> list[Path]:
    return [Path(str(stem) + suffix) for suffix in
        (".pa#", ".pa0", *(f".pa{n}" for n in response_ids), ".pa-surf")]


def pa_core_from_records(
    controller: Path, response_ids: list[int], records: Iterable[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Project exact admitted producer records, without hashing or copying PA payloads."""
    expected = set(_field_member_paths(controller.with_suffix(""), response_ids))
    members = {}
    for record in records:
        path = Path(record["path"])
        if path not in expected:
            continue
        digest = record.get("sha256")
        if path.name in members or not isinstance(digest, str) or not digest.isascii():
            raise ValueError(f"Invalid or duplicate RF PA member identity: {path.name}")
        members[path.name] = {"bytes": record.get("bytes"), "sha256": digest.upper()}
    if set(members) != {path.name for path in expected}:
        raise ValueError("Incomplete RF PA core identity")
    return validate_pa_core_inventory(members, stem=controller.stem, response_ids=response_ids)


def prepared_family(iob: Path, identity: dict[str, Any], facts: dict[str, Any]) -> tuple[list[Path], bool]:
    """Check the actual fractional PA and optional native layout member inventory."""
    stem = iob.with_suffix("")
    family = _field_member_paths(stem, identity["response_ids"])
    layout_ready = (confirmed_native(facts.get("build_runtime_iob", {}))
        and confirmed_native(facts.get("inspect_runtime_iob", {})))
    members = family + ([iob, stem.with_suffix(".lua"), stem.with_suffix(".fly2"), stem.with_suffix(".con")] if layout_ready else [])
    if len(set(members)) != len(members) or any(not path.is_file() or path.is_symlink() for path in members):
        raise ValueError("RF producer field/IOB companion inventory is incomplete")
    return members, layout_ready


def validate_prepared_family(checkpoint: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Validate decoded native completion and the exact declared family inventory."""
    facts = {r.get("operation_id"): r for r in checkpoint["native_operations"]}
    if not confirmed_native(facts.get("refine", {})):
        raise ValueError("RF field checkpoint lacks confirmed native refine")
    controller = Path(checkpoint["controller_path"])
    stem = controller.with_suffix("")
    inventory = [str(path) for path in _field_member_paths(stem, expected["response_ids"])]
    if checkpoint["iob_path"] is not None:
        if not confirmed_native(facts.get("build_runtime_iob", {})) or checkpoint["iob_path"] != str(stem.with_suffix(".iob")):
            raise ValueError("RF field checkpoint lacks confirmed native layout")
        inventory += [str(stem.with_suffix(suffix)) for suffix in (".iob", ".lua", ".fly2", ".con")]
    if checkpoint["payload_paths"] != inventory:
        raise ValueError("RF field checkpoint payload inventory differs")
    return facts


if __name__ == "__main__":
    raise SystemExit("RF checkpoint commands require the application field reuse owner")
