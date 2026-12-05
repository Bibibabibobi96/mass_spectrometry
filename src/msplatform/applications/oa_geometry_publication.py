"""Generate self-contained SIMION text inputs from ``baseline.json``.

MATLAB and PowerShell can read JSON directly. SIMION Workbench files must
remain portable, so their GUI-visible numeric declarations are generated from
the same contract and committed. The installed ``--check`` only verifies
those files and the existing, independently approved baseline binding.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Iterator

from msplatform.adapters.simion import oatof_inputs
from msplatform.components.single_reflection_oa_tof.geometry_contract import validate_resolved_contract
from msplatform.io.file_identity import file_sha256
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.applications.oa_design import resolve_contract


REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = REPO_ROOT / "components/single_reflection_oa_tof"
RESOLVED_PATH = PROJECT_ROOT / "config/resolved_geometry.json"
CONTRACT_PATH = PROJECT_ROOT / "config" / "baseline.json"
RESOLVED_LUA_PATH = REPO_ROOT / "adapters/simion/resources/oatof_resolved.lua"
PROGRAM_PATH = REPO_ROOT / "adapters/simion/resources/oatof_ideal_grounded.lua"
FLY2_PATH = REPO_ROOT / "adapters/simion/resources/oatof_ideal_grounded.fly2"
NUMERICS_PATH = PROJECT_ROOT / "config" / "solver_numerics.json"
OPTIMIZATION_ENVELOPE_PATH = PROJECT_ROOT / "config" / "optimization_envelope.json"


@contextmanager
def package_repository_view(source_ids: tuple[str, ...]) -> Iterator[Path]:
    """Expose explicit package files through the existing repository-root APIs."""
    with tempfile.TemporaryDirectory(prefix="oatof-package-sources-") as directory:
        root = Path(directory)
        for source_id in source_ids:
            relative = Path(source_id)
            if relative.is_absolute() or relative.parts[:2] != ("src", "msplatform"):
                raise ValueError(f"invalid package source id: {source_id}")
            source = REPO_ROOT.joinpath(*relative.parts[2:])
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        yield root


def load_contract(contract_path: Path | None = None) -> dict:
    if contract_path is None:
        return validate_resolved_contract(resolve_contract())
    return validate_resolved_contract(json.loads(contract_path.read_text(encoding="utf-8")))


def render_program(contract: dict) -> str:
    return oatof_inputs.render_program(contract, PROGRAM_PATH.read_text(encoding="utf-8"))


def _check_envelope_baseline() -> None:
    document = json.loads(OPTIMIZATION_ENVELOPE_PATH.read_text(encoding="utf-8"))
    reference = document["reference"]
    if reference.get("baseline") != "config/baseline.json":
        raise ValueError("unexpected baseline reference in optimization envelope")
    if reference.get("baseline_sha256") != file_sha256(CONTRACT_PATH):
        raise SystemExit("STALE=config/optimization_envelope.json")


def frozen_fly2_seed(path: Path = FLY2_PATH) -> int:
    """Read the one run-instance seed already frozen in a generated Fly2 source."""

    matches = re.findall(r"(?m)^seed\((-?\d+)\)\s*$", path.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise ValueError(f"expected exactly one frozen integer seed in {path}")
    return int(matches[0])


def _check_text(path: Path, expected: str) -> None:
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    if current != expected:
        display = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path.relative_to(path.parent.parent)
        raise SystemExit(f"STALE={display}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    _check_envelope_baseline()
    contract = load_contract()
    source_seed = frozen_fly2_seed()
    for path, content in (
        (RESOLVED_PATH, serialized(contract)),
        (RESOLVED_LUA_PATH, oatof_inputs.render_resolved_lua(contract)),
        (PROGRAM_PATH, render_program(contract)),
        (FLY2_PATH, oatof_inputs.render_fly2(contract, particle_source_seed=source_seed)),
    ):
        _check_text(path, content)
    print("GEOMETRY_TEXT_SYNC=PASS")


if __name__ == "__main__":
    main()
