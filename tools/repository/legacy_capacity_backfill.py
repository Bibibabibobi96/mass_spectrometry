"""Read-only snapshots and audits of historical artifact evidence.

This module does not plan or apply deletion, resume disposal, mutate leases, or
remove caches/runs. ArtifactStore owns current retention and collection.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from msplatform.execution import capacity_protection as protection
from msplatform.io.file_identity import file_sha256


TERMINAL = {"success", "completed", "failed", "interrupted", "cancelled", "aborted"}


def read_capacity_baseline_measurement(path: Path | None, expected_sha256: str | None) -> int | None:
    """Validate a small historical gate receipt, never as a payload identity."""
    if path is None and expected_sha256 is None:
        return None
    if path is None or expected_sha256 is None or not protection.CACHE_KEY.fullmatch(expected_sha256):
        raise ValueError("capacity baseline receipt requires a valid SHA-256")
    if not path.is_file() or path.is_symlink() or file_sha256(path).lower() != expected_sha256.lower():
        raise ValueError("capacity baseline receipt identity differs")
    document = _load_object(path)
    if document is None or document.get("role") != "artifact_capacity_gate":
        raise ValueError("capacity baseline receipt role differs")
    value = document.get("measured_after_bytes", document.get("estimated_upper_bound_after_bytes"))
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("capacity baseline receipt lacks a valid measured byte count")
    return value


def _load_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _load_cache_identity_object(path: Path) -> dict[str, Any] | None:
    """Read cache identity without hiding storage permission failures."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        raise
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _published_cache_identity(pointer_path: Path) -> tuple[str, str] | None:
    """Return one closed current cache identity without hashing its payload."""
    key = pointer_path.parent.name.lower()
    if not protection.CACHE_KEY.fullmatch(key):
        return None
    pointer = _load_cache_identity_object(pointer_path)
    if pointer is None:
        return None
    declared_key = pointer.get("cache_key")
    if declared_key is not None and str(declared_key).lower() != key:
        return None
    relative = pointer.get("generation_relative_path")
    if isinstance(relative, str):
        relative_path = Path(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return None
        generation = relative_path.name
        manifest_path = pointer_path.parent / relative_path / "cache_manifest.json"
    else:
        generation = pointer.get("generation_sha256")
        if not isinstance(generation, str):
            return None
        manifest_path = pointer_path.parent / "generations" / generation / "cache_manifest.json"
    manifest = _load_cache_identity_object(manifest_path)
    if manifest is None:
        return None
    role = str(manifest.get("role", ""))
    schema_version = manifest.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        return None
    if (str(manifest.get("cache_key", "")).lower() != key
            or str(manifest.get("generation_sha256", "")) != generation):
        return None
    if schema_version < 3 and not (schema_version >= 1 and role == "simion_pa_family_cache"):
        return None
    return key, role


def _published_pa_cache_key(pointer_path: Path) -> str | None:
    identity = _published_cache_identity(pointer_path)
    if identity is None:
        return None
    key, role = identity
    if role != "simion_pa_family_cache" and not role.endswith("_pa_cache"):
        return None
    return key


def _current_generation_pointers(root: Path) -> list[Path]:
    """Enumerate pointer files while tolerating concurrently removed children."""
    pointers: list[Path] = []
    def visit(directory: Path) -> None:
        try:
            entries = os.scandir(directory)
        except FileNotFoundError:
            return
        with entries:
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        visit(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False) and entry.name == "current_generation.json":
                        pointers.append(Path(entry.path))
                except FileNotFoundError:
                    continue
    visit(root)
    return pointers


def snapshot_published_pa_cache_keys(root: Path) -> dict[str, Any]:
    """Freeze all valid PA-family publications visible at run startup."""
    root = root.absolute()
    if not root.is_dir():
        raise ValueError("artifact root must exist")
    keys = sorted({key for pointer in _current_generation_pointers(root)
                   if (key := _published_pa_cache_key(pointer)) is not None})
    return {"schema_version": 1, "role": "artifact_capacity_published_pa_cache_protection_snapshot",
        "artifact_root": str(root),
        "captured_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "protected_cache_keys": keys, "protected_cache_key_count": len(keys)}


def _run_directories(root: Path) -> tuple[Path, ...]:
    """Return only registered ``projects/<project>/runs/<run_id>`` directories."""
    projects_root = root.absolute() / "projects"
    if not projects_root.is_dir():
        return ()
    runs: list[Path] = []
    for project_dir in projects_root.iterdir():
        run_root = project_dir / "runs"
        if not project_dir.is_dir() or not run_root.is_dir():
            continue
        runs.extend(run_dir.absolute() for run_dir in run_root.iterdir()
                    if run_dir.is_dir() and not run_dir.is_symlink())
    return tuple(sorted(runs))


def audit_checkpoint_terminalization(root: Path) -> dict[str, Any]:
    """Report terminal summaries that still lack a terminal manifest."""
    root = root.absolute()
    if not root.is_dir():
        raise ValueError("artifact root must exist")
    findings: list[dict[str, Any]] = []
    for run_dir in _run_directories(root):
        summary = _load_object(run_dir / "summary.json")
        if summary is None:
            continue
        summary_status = str(summary.get("status", "")).lower()
        manifest_path = run_dir / "run_manifest.json"
        manifest = _load_object(manifest_path)
        if manifest is not None:
            manifest_status = str(manifest.get("status", "")).lower() or "invalid_or_missing_status"
        elif manifest_path.exists():
            manifest_status = "unreadable_or_invalid"
        else:
            manifest_status = "missing"
        if manifest_status in TERMINAL and summary_status not in TERMINAL:
            findings.append({"run_path": str(run_dir),
                "summary_status": summary_status or "invalid_or_missing_status",
                "manifest_status": manifest_status, "status": "terminal_manifest_summary_status_debt",
                "reason": "terminal manifest remains authoritative; the present non-terminal summary is legacy status debt requiring explicit review"})
            continue
        if summary_status not in TERMINAL or manifest_status in TERMINAL:
            continue
        findings.append({"run_path": str(run_dir), "summary_status": summary_status,
            "manifest_status": manifest_status, "status": "explicit_terminalization_required",
            "terminalization_entrypoint": "Write-VerifiedRunManifest/Write-TerminalRunRecord",
            "reason": "terminal summary is diagnostic only; inspect the actual run, outputs, references, and provenance before verified manifest terminalization"})
    return {"schema_version": 1, "role": "artifact_checkpoint_terminalization_audit",
        "artifact_root": str(root), "finding_count": len(findings), "findings": findings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", required=True, type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--snapshot-published-pa-cache-keys", action="store_true")
    actions.add_argument("--audit-checkpoint-terminalization", action="store_true")
    args = parser.parse_args()
    if args.snapshot_published_pa_cache_keys:
        result = snapshot_published_pa_cache_keys(args.artifact_root)
    else:
        result = audit_checkpoint_terminalization(args.artifact_root)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
