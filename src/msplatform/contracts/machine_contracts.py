"""Shared JSON Schema loading and deterministic validation helpers."""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from jsonschema import Draft202012Validator
    from referencing import Registry

from msplatform.io.file_identity import file_sha256


SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
sha256 = file_sha256


class ContractError(ValueError):
    """Raised when a machine contract fails structural or semantic validation."""


class ModelContractError(ValueError):
    """Raised when a physical model contract is invalid."""


def coerce_finite(value: Any, label: str) -> float:
    """Parse a measured value or text token as a finite real number."""
    if isinstance(value, bool):
        raise ModelContractError(f"{label} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ModelContractError(f"{label} must be finite") from error
    if not math.isfinite(result):
        raise ModelContractError(f"{label} must be finite")
    return result


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def pointer_value(document: dict[str, Any], pointer: str) -> Any:
    value: Any = document
    for token in pointer.lstrip("/").split("/"):
        value = value[token.replace("~1", "/").replace("~0", "~")]
    return value


@lru_cache(maxsize=1)
def schema_registry() -> Registry:
    """Build the immutable repository schema registry once per Python process."""
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    registry = Registry()
    for path in sorted(SCHEMA_DIR.glob("*.schema.json")):
        schema = load_json(path)
        Draft202012Validator.check_schema(schema)
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return registry


def _schema_path(schema_name: str | Path) -> Path:
    """Resolve a shared schema name or an explicitly owned schema file."""

    path = Path(schema_name)
    return path if path.is_absolute() else SCHEMA_DIR / path


@lru_cache(maxsize=None)
def _schema_validator(schema_path: str) -> Draft202012Validator:
    # Basic JSON/error/hash users (including the stdlib scheduler) do not need
    # schema engines. Actual validation still requires the declared packages.
    from jsonschema import Draft202012Validator
    from referencing import Resource

    path = Path(schema_path)
    schema = load_json(path)
    Draft202012Validator.check_schema(schema)
    registry = schema_registry()
    if path.parent != SCHEMA_DIR:
        # Integration-owned schemas may split active and archival contracts into
        # a local tree. Register that tree as one ownership unit so a current
        # schema can explicitly reuse an archival reader without promoting its
        # historic versions to the shared/common registry.
        for candidate in sorted(path.parent.rglob("*.schema.json")):
            candidate_schema = load_json(candidate)
            Draft202012Validator.check_schema(candidate_schema)
            registry = registry.with_resource(
                candidate_schema["$id"], Resource.from_contents(candidate_schema)
            )
    return Draft202012Validator(schema, registry=registry)


def validate_schema(instance: Any, schema_name: str | Path) -> None:
    """Validate against a shared schema name or an explicitly owned schema path."""

    validator = _schema_validator(str(_schema_path(schema_name).resolve()))
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.absolute_path))
    if not errors:
        return
    messages = []
    for error in errors:
        location = ".".join(str(item) for item in error.absolute_path) or "<root>"
        messages.append(f"{location}: {error.message}")
    raise ContractError("; ".join(messages))


def validate_composition_plan_contract(plan: dict) -> None:
    """Admit only the current explicitly versioned composition plan."""
    if not isinstance(plan, dict) or type(plan.get("schema_version")) is not int:
        raise ContractError("composition plan requires an explicit integer schema version")
    version = plan["schema_version"]
    if version != 9:
        raise ContractError("current composition plan requires version 9")
    validate_schema(plan, f"composition_plan_v{version}.schema.json")
