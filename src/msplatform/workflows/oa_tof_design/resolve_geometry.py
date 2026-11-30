"""Resolve OA-TOF file inputs and generate or verify resolved geometry."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.backends.simion.tof_geometry import resolve_oatof_contract_documents
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.io.file_identity import file_sha256 as _sha256

PROJECT_ROOT = Path(__file__).resolve().parents[2] / "components/single_reflection_oa_tof"
BASELINE_PATH = PROJECT_ROOT / "config/baseline.json"
MODE_PATH = PROJECT_ROOT / "config/modes/current_design.json"
NUMERICS_PATH = PROJECT_ROOT / "config/solver_numerics.json"
RESOLVED_PATH = PROJECT_ROOT / "config/resolved_geometry.json"


def resolve_contract_documents(baseline, mode, numerics, *, input_identity):
    return resolve_oatof_contract_documents(
        baseline, mode, numerics, input_identity=input_identity)


def _input_label(path: Path, run_role: str, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return f"run_input:{run_role}"


def resolve_contract(
    baseline_path: Path = BASELINE_PATH,
    mode_path: Path = MODE_PATH,
    numerics_path: Path = NUMERICS_PATH,
    *,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    baseline_path = Path(baseline_path)
    mode_path = Path(mode_path)
    numerics_path = Path(numerics_path)
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    mode = json.loads(mode_path.read_text(encoding="utf-8"))
    numerics = json.loads(numerics_path.read_text(encoding="utf-8"))
    return resolve_contract_documents(baseline, mode, numerics, input_identity={
        "baseline": _input_label(baseline_path, "candidate_baseline.json", project_root),
        "baseline_sha256": _sha256(baseline_path),
        "mode": _input_label(mode_path, "candidate_science_mode.json", project_root),
        "mode_sha256": _sha256(mode_path),
        "solver_numerics": _input_label(numerics_path, "candidate_solver_numerics.json", project_root),
        "solver_numerics_sha256": _sha256(numerics_path),
    })


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expected = serialized(resolve_contract())
    current = RESOLVED_PATH.read_text(encoding="utf-8") if RESOLVED_PATH.exists() else ""
    if current != expected:
        if args.check:
            raise SystemExit("STALE=config/resolved_geometry.json")
        RESOLVED_PATH.write_text(expected, encoding="utf-8", newline="\n")
        print("UPDATED=config/resolved_geometry.json")
    print("RESOLVED_GEOMETRY=PASS")


if __name__ == "__main__":
    main()
