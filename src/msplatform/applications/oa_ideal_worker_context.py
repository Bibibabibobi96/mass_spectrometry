"""Frozen-provider origin and active capacity admission shared by scientific pool workers."""
from __future__ import annotations
import json
import os
import sys
from pathlib import Path
from msplatform.contracts.machine_contracts import load_json

_WORKER_ORIGIN_REPORTED = False
_BOUND_SCIENTIFIC_REQUEST: dict | None = None


def _require_store_capacity(capacity: dict) -> None:
    if capacity.get("role") != "store_native_stage_capacity" or capacity.get("status") != "active":
        raise ValueError("OA scientific execution requires its active Store capacity")


def _bind_scientific_worker_request(request: dict | None) -> None:
    """Bind the explicit verified request in this worker or actual pool child."""
    global _BOUND_SCIENTIFIC_REQUEST, _WORKER_ORIGIN_REPORTED
    _BOUND_SCIENTIFIC_REQUEST = request
    _WORKER_ORIGIN_REPORTED = False


def _verify_scientific_worker_origin() -> None:
    """Bind actual scientific and ProcessPool workers to the selected frozen provider."""
    global _WORKER_ORIGIN_REPORTED
    request = _BOUND_SCIENTIFIC_REQUEST
    if request is None:
        return  # Direct pure scientific calls do not claim managed worker evidence.
    package = load_json(Path(request["package_receipt"]["path"]))
    roots = [Path(root).resolve() for root in package["package_roots"]]
    origins = {}
    for name, module in list(sys.modules.items()):
        if name == "msplatform" or name.startswith("msplatform."):
            source = getattr(module, "__file__", None)
            if source is None or not any(Path(source).resolve().is_relative_to(root) for root in roots):
                raise ValueError("scientific worker loaded a foreign canonical provider: " + name)
            origins[name] = str(Path(source).resolve())
    if not _WORKER_ORIGIN_REPORTED:
        print("OA_TOF_WORKER_ORIGIN=" + json.dumps({"pid": os.getpid(), "modules": origins}, sort_keys=True), flush=True)
        _WORKER_ORIGIN_REPORTED = True
