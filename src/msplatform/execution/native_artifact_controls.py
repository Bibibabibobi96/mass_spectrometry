"""Associate already-held Store controls with the current native call chain."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


_SCOPE = ContextVar("native_artifact_scope", default=None)
_STAGE_WRITER = ContextVar("native_artifact_stage_writer", default=None)


@contextmanager
def protect_native_stage_writer(store, *, parent_run_id: str, stage_run_id: str, claim_id: str):
    """Distinguish the current producer from inherited and borrowed controls."""
    token = _STAGE_WRITER.set((store, parent_run_id, stage_run_id, claim_id))
    try:
        yield
    finally:
        _STAGE_WRITER.reset(token)


def native_stage_writer_for_process(scope, *, run_id: str, run_directory: Path):
    writer = _STAGE_WRITER.get()
    if writer is None:
        return None
    store, parent, stage, claim = writer
    if scope["store"] is not store or scope["run_id"] != parent or stage != run_id or claim not in scope["claim_ids"]:
        raise ValueError("native process differs from its active stage writer")
    return stage, claim, run_directory


@contextmanager
def protect_native_controls(store, *, run_id: str, claim_ids: tuple[str, ...],
                            reservation_ids: tuple[str, ...], work_directory: Path):
    """Associate an already held Store writer and controls with one native call chain."""
    token = _SCOPE.set({"store": store, "run_id": run_id, "claim_ids": claim_ids,
                        "reservation_ids": reservation_ids, "work_directory": Path(work_directory)})
    try:
        yield
    finally:
        _SCOPE.reset(token)


def current_native_artifact_scope():
    """Return this execution context's explicit Store controls, if any."""
    return _SCOPE.get()


@contextmanager
def protect_native_source_claims(store, claim_ids: tuple[str, ...]):
    """Add already-held source claims to the current native owner's binding."""
    if not claim_ids:
        yield
        return
    scope = current_native_artifact_scope()
    if scope is None or scope['store'] is not store:
        raise ValueError('native source claims require an active owner of the same Store')
    with protect_native_controls(store, run_id=scope['run_id'],
            claim_ids=(*scope['claim_ids'], *claim_ids),
            reservation_ids=scope['reservation_ids'], work_directory=scope['work_directory']):
        yield
