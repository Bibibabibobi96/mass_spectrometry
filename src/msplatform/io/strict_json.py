"""Small, fail-closed primitives for machine-contract JSON readers.

This module deliberately contains only representation checks.  Project
resolvers keep ownership of their identities, physical ranges, and cross-field
rules. Callers may select their public ValueError subtype with ``error_type``;
the same representation checks and field diagnostics apply.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


class StrictJsonError(ValueError):
    """Raised when a JSON value is not a strict machine-contract value."""


def require_exact_keys(
    value: dict[str, Any], expected: set[str], context: str,
    *, error_type: type[ValueError] = StrictJsonError,
) -> None:
    """Require an object to have exactly the declared keys."""

    actual = set(value)
    missing = sorted(expected - actual)
    unknown = sorted(actual - expected)
    if missing or unknown:
        raise error_type(
            f"{context} keys mismatch; missing={missing}, unknown={unknown}"
        )


def require_dict(value: Any, context: str, *,
                 error_type: type[ValueError] = StrictJsonError) -> dict[str, Any]:
    """Require a JSON object."""

    if not isinstance(value, dict):
        raise error_type(f"{context} must be an object")
    return value


def require_bool(value: Any, context: str, *,
                 error_type: type[ValueError] = StrictJsonError) -> bool:
    """Require a JSON boolean without accepting integer lookalikes."""

    if not isinstance(value, bool):
        raise error_type(f"{context} must be boolean")
    return value


def require_string(value: Any, context: str, *,
                   error_type: type[ValueError] = StrictJsonError) -> str:
    """Require a non-empty JSON string."""

    if not isinstance(value, str) or not value:
        raise error_type(f"{context} must be a non-empty string")
    return value


def require_number(
    value: Any,
    context: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    strict_minimum: bool = False,
    error_type: type[ValueError] = StrictJsonError,
) -> float:
    """Require a finite JSON number and apply caller-supplied bounds."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise error_type(f"{context} must be numeric")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise error_type(f"{context} must be finite") from exc
    if not math.isfinite(numeric):
        raise error_type(f"{context} must be finite")
    if minimum is not None:
        if strict_minimum and numeric <= minimum:
            raise error_type(f"{context} must be > {minimum}")
        if not strict_minimum and numeric < minimum:
            raise error_type(f"{context} must be >= {minimum}")
    if maximum is not None and numeric > maximum:
        raise error_type(f"{context} must be <= {maximum}")
    return numeric


def require_positive_integer(value: Any, context: str, *,
                             error_type: type[ValueError] = StrictJsonError) -> int:
    """Require a positive JSON integer without accepting booleans."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise error_type(f"{context} must be a positive integer")
    return value


def parse_json_object(payload: bytes, *, source: str,
                      error_type: type[ValueError] = StrictJsonError) -> dict[str, Any]:
    """Parse captured UTF-8 object JSON without duplicate or nonfinite values.

    Parsing is representation-only: project identities, units, scientific bounds
    and frozen byte identities remain the caller's responsibility.
    """

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise error_type(f"{source}: duplicate JSON key {key!r}")
            result[key] = value
        return result

    def finite_float(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise error_type(f"{source}: non-finite JSON number {token}")
        return value

    def reject_constant(token: str) -> None:
        raise error_type(f"{source}: non-finite JSON number {token}")

    try:
        value = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=unique_object,
                           parse_float=finite_float, parse_constant=reject_constant)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise error_type(f"cannot read {source}: {exc}") from exc
    return require_dict(value, source, error_type=error_type)


def load_json_object(path: Path, *,
                     error_type: type[ValueError] = StrictJsonError) -> dict[str, Any]:
    """Read and parse one strict machine-contract JSON object."""
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise error_type(f"cannot read {path}: {exc}") from exc
    return parse_json_object(payload, source=str(path), error_type=error_type)
