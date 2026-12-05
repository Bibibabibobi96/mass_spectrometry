"""Associate already-held Store controls with the current native call chain."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


_SCOPE = ContextVar("native_artifact_scope", default=None)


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
