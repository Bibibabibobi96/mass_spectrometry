"""Expand explicit parameter values without execution or scientific defaults."""
from __future__ import annotations

import copy
from itertools import product
from collections.abc import Mapping


def expand_parameters(base: Mapping, *, mode: str, axes: Mapping | None = None,
                      pairs: list[dict] | None = None) -> tuple[dict, ...]:
    """Freeze product, equal-length zip or explicit paired values over existing paths.

    Dotted paths address mapping fields and decimal list indices. Values retain
    their declared units; the receiving domain validator checks every result.
    Overlapping paths fail rather than depending on override order.
    """
    if not isinstance(base, Mapping):
        raise ValueError("parameter base must be a mapping")
    if mode == "pairs":
        if axes is not None or not isinstance(pairs, list) or not pairs:
            raise ValueError("pairs requires a nonempty explicit list and no axes")
        rows = pairs
        if any(not isinstance(row, dict) or not row for row in rows):
            raise ValueError("each pair must contain explicit parameter values")
        if any(set(row) != set(rows[0]) for row in rows):
            raise ValueError("explicit pairs must specify the same parameters")
    elif mode in ("product", "zip"):
        if pairs is not None or not isinstance(axes, Mapping) or not axes:
            raise ValueError("product/zip requires nonempty axes and no pairs")
        if any(not isinstance(values, list) or not values for values in axes.values()):
            raise ValueError("each parameter axis must be a nonempty list")
        if mode == "zip" and len({len(values) for values in axes.values()}) != 1:
            raise ValueError("zip axes must have equal lengths")
        values = product(*axes.values()) if mode == "product" else zip(*axes.values(), strict=True)
        rows = [dict(zip(axes, row, strict=True)) for row in values]
    else:
        raise ValueError("parameter mode must be product, zip or pairs")
    results = []
    for row in rows:
        names = list(row)
        if any(not isinstance(name, str) or not name or any(not part for part in name.split('.')) for name in names):
            raise ValueError("parameter paths must be nonempty dotted names")
        if any(a != b and b.startswith(a + '.') for a in names for b in names):
            raise ValueError("overlapping parameter paths")
        document = copy.deepcopy(dict(base))
        for name, value in row.items():
            target = document
            parts = name.split('.')
            for index, part in enumerate(parts):
                key = int(part) if isinstance(target, list) and part.isascii() and part.isdecimal() else part
                if not ((isinstance(target, dict) and key in target)
                        or (isinstance(target, list) and type(key) is int and part == str(key) and key < len(target))):
                    raise ValueError(f"unknown parameter path: {name}")
                if index == len(parts) - 1:
                    target[key] = copy.deepcopy(value)
                else:
                    target = target[key]
        results.append(document)
    return tuple(results)
