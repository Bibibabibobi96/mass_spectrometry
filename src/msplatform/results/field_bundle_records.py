"""Read the unique, complete frontend members of an opened field bundle."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from msplatform.results.artifacts import OpenedArtifact



def require_frontend_field_members(selected: OpenedArtifact, *, domains: Sequence[str], members: set[str]) -> None:
    """Verify recorded member identity and filenames against admitted fields."""
    bindings = selected.metadata.get('frontend_members')
    if (not isinstance(bindings, Mapping) or set(bindings) != set(domains)
            or any(not isinstance(rows, Mapping) or set(rows) != members for rows in bindings.values())):
        raise ValueError('field bundle lacks expected domain working-point members')
    consumed = set()
    for domain, rows in bindings.items():
        for member, row in rows.items():
            if not isinstance(row, Mapping) or not isinstance(row.get('data_key'), str):
                raise ValueError('field member binding is incomplete')
            key = row['data_key']
            if key in consumed:
                raise ValueError('field members cannot reuse one payload identity')
            consumed.add(key)
            selected.data_record(key)
            stem = 'frontend' if domain == 'parent' else 'frontend_entrance_refinement'
            if selected.data_path(key).name != stem + '.' + member + '.pa':
                raise ValueError('field member filename differs from the native bank contract')
