"""Guarded immutable source/checkpoint reuse for ideal OA source calculations."""
from __future__ import annotations

import hashlib
import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import scipy

from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.retention import file_record, verify_record
from msplatform.execution.context import python_runtime_version

PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"

def _write_json(path: Path, value: Any) -> None:
    """Use the shared atomic writer with the original strict finite-JSON policy."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    write_json_atomic(path, value, allow_nan=False)

def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()

def _reuse_case(previous: Path | None, case: dict[str, Any], identity: str, destination: Path, *,
                frozen_inputs: dict,
                settings: AnalysisSettings) -> dict[str, Any] | None:
    if previous is None:
        return None
    path = previous / "results" / f"{case['case_id']}.json"
    if not path.is_file():
        return None
    document = load_json(path)
    if document["identity"] != identity or document["case"] != case or document["record_sha256"] != _digest({k: v for k, v in document.items() if k != "record_sha256"}):
        raise ValueError(f"checkpoint identity/content mismatch: {path}")
    if "derived_from" in document:
        raise ValueError("retired projected checkpoint is unsupported; start a new comparison")
    record = document["particles"]
    if Path(record["path"]).suffix.lower() != ".parquet":
        raise ValueError("retired checkpoint particle format is unsupported; start a new comparison")
    if Path(record["path"]).name != record["path"]:
        raise ValueError("checkpoint particle file must be local to results")
    verify_record("checkpoint particles", record, base_dir=path.parent)
    shutil.copy2(path.parent / record["path"], destination / record["path"])
    shutil.copy2(path, destination / path.name)
    return document

def _source_references(previous: Path | None) -> list[dict]:
    """Use only current-format checkpoints; retired formats require a new run."""
    if previous is None:
        return []
    previous = Path(previous).resolve(strict=True)
    manifest = previous / "run_manifest.json"
    if not manifest.is_file():
        raise ValueError("resume source lacks its bound terminal manifest")
    parent = load_json(previous / "run_config.json")
    if ("numerical_case" not in parent.get("input_sha256", {})
            or "legacy_numerical_projection" in parent.get("inputs", {})
            or parent.get("legacy_external_case_inputs")):
        raise ValueError("retired ideal-source resume is unsupported; start a new comparison without --resume-from")
    return [{"manifest_record": file_record(manifest),
             "protected_paths": [str(previous)], "protected_cache_keys": []}]

@contextmanager
def _guard_resume_source(previous: Path | None, store: Any):
    """Hold an explicit historical source or its Store asset through publication."""
    if previous is None:
        yield ()
        return
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.io.file_identity import guarded_file_identity
    record = file_record(previous / "run_manifest.json", "required_evidence")
    manifest_path = Path(record["path"]).resolve(strict=True)
    if not manifest_path.is_relative_to(store.root / "assets"):
        with guarded_file_identity(manifest_path, expected_bytes=record["bytes"],
                                   expected_sha256=record["sha256"]):
            yield ()
        return
    parts = manifest_path.relative_to(store.root).parts
    if len(parts) < 6 or parts[:2] != ("assets", "native_stage"):
        raise ValueError("resume source Store identity differs")
    asset_id = store.asset_id_at_path(Path(*parts[:4]))
    if asset_id is None:
        raise ValueError('resume source has no registered Store asset')
    state = store.asset_status(asset_id)["state"]
    if state == "ready":
        with store.claim_verified(asset_id) as asset_root:
            if asset_root != store.root.joinpath(*parts[:4]):
                raise ValueError("resume source Store owner differs")
            yield (asset_id,)
        return
    if state != "failed":
        raise ValueError("resume source Store stage is not terminal")
    with guard_stopped_store_evidence(store, record) as (manifest, hold_records):
        hold_records(manifest["outputs"])
        yield ()

def _numerical_identity(input_sha256: dict[str, str], *, seed: int) -> str:
    """Preserve the original scientific/config/seed/environment dependency set.

    The whole frozen provider and engineering policy are execution provenance;
    neither is silently promoted to a numerical or modern-resume dependency.
    """
    numerical_inputs = {name: value for name, value in input_sha256.items()
                        if name not in {"entrypoint", "ideal_source_comparison_plot"}}
    return _digest({"inputs": numerical_inputs, "seed": seed,
                    "python": python_runtime_version(), "numpy": np.__version__,
                    "scipy": scipy.__version__})
