"""Canonical v1 name of an ordered Component identity sequence."""
import re


def assembly_name(component_ids: list[str]) -> str:
    """Generate the v1 name of a single ordered sequence, including repeats."""
    if not isinstance(component_ids, list) or not component_ids:
        raise ValueError("a nonempty component sequence is required")
    if any(not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", item) for item in component_ids):
        raise ValueError("component_id must be a lowercase ASCII identifier")
    return "__".join(component_ids)
