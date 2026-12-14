"""Admit managed trace publications through ArtifactStore for cold inspection."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.results.managed_trace import read_managed_trace as _read_managed_trace
from msplatform.storage import ArtifactStore


def inspect_results(run_id: str, *, artifact_root: str | Path) -> dict[str, Any]:
    """Admit one managed publication before cold scientific payload interpretation."""
    store = ArtifactStore(artifact_root, create=False)
    run_id = store.resolve_run_id(run_id)
    state = store.run_status(run_id)
    if state["publication_status"] != "ready":
        return {"run_state": state, "summary": None}
    path = store.inspect_run(run_id)
    return {"run_path": str(path), "run_state": state, **_read_managed_trace(path)}
