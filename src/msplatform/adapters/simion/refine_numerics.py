"""Translate admitted SIMION Refine strategy to exact official options/identity.

This adapter policy reads no source contracts, records or native payloads.
"""
from __future__ import annotations

import math
from typing import Any, Mapping


def field_solve_order(levels: Mapping, *, root: str | None = None) -> list[str]:
    """Order independent trees by depth; a named root requires one connected tree."""
    roots = [label for label, level in levels.items() if level.get("parent_label") is None]
    if not levels or (root is not None and roots != [root]):
        raise ValueError("Field requires an independent root")
    children = {label: [] for label in levels}
    for label, level in levels.items():
        parent = level.get("parent_label")
        if parent is not None:
            if not isinstance(parent, str) or parent not in levels:
                raise ValueError(f"Missing field boundary parent for {label}")
            children[parent].append(label)
    depth = dict.fromkeys(roots, 0)
    pending = roots
    for parent in pending:
        for child in children[parent]:
            depth[child] = depth[parent] + 1
            pending.append(child)
    if len(depth) != len(levels):
        raise ValueError("Field boundary dependency contains a cycle")
    return sorted(levels, key=depth.__getitem__)


def resolve_native_refine_numerics(contract: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve contract-owned convergence and an explicitly declared skipped-point policy."""
    try:
        refine = contract["simion"]["numerical_profiles"]["native_static_field"]["refine"]
    except (KeyError, TypeError) as exc:
        raise ValueError("native field requires its numerical contract Refine profile") from exc
    if (not isinstance(refine, Mapping) or "convergence_v" not in refine
            or set(refine) - {"convergence_v", "skipped_point"}):
        raise ValueError("native Refine profile requires convergence_v and optional skipped_point")
    value = refine["convergence_v"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("native convergence_v must be finite and positive")
    result = dict(refine_stopping="contract_convergence", convergence_v=float(value))
    if "skipped_point" in refine:
        if type(refine["skipped_point"]) is not bool:
            raise ValueError("native Refine skipped_point must be Boolean")
        result["refine_skipped_point"] = refine["skipped_point"]
    return result


def native_refine_options(numerics: Mapping[str, Any]) -> dict[str, Any]:
    """Translate frozen numerical identity to the official pa:refine option names."""
    result = dict(convergence=numerics["convergence_v"])
    if "refine_skipped_point" in numerics:
        if type(numerics["refine_skipped_point"]) is not bool:
            raise ValueError("native Refine skipped_point must be Boolean")
        result["skipped_point"] = numerics["refine_skipped_point"]
    return result


def native_refine_identity_matches(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    """Keep an explicit Boolean strategy distinct from either another value or an undeclared default."""
    return (all(actual.get(key) == value for key, value in expected.items())
            and actual.get("refine_skipped_point") is expected.get("refine_skipped_point"))
