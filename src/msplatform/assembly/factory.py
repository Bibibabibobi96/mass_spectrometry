"""Validated assembly construction from explicit compositions and provider objects."""
from __future__ import annotations

from collections.abc import Mapping

from msplatform.components.model import ResolvedComponent
from .model import Assembly


def assemble(composition: Mapping[str, object], components: Mapping[str, ResolvedComponent], *,
             local_scope: Mapping[str, object] | None = None) -> Assembly:
    """Compile the explicit parent composition through the canonical assembly validator."""
    return Assembly._from_composition(composition, components, local_scope=local_scope)
