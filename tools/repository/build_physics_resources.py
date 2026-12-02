"""Generate versioned MATLAB physical constants from the sole JSON authority."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from tools.repository.repository_root import REPO_ROOT

AUTHORITY = REPO_ROOT / "src/msplatform/physics/data/reference.json"
MATLAB_OUTPUT = REPO_ROOT / "src/msplatform/backends/comsol/matlab/repository_particle_physics.m"


def render_matlab(authority: Path = AUTHORITY) -> str:
    """Return a deterministic, unit-explicit MATLAB resource with source identity."""
    payload = authority.read_bytes()
    document = json.loads(payload)
    if document.get("schema_version") != 1 or document.get("dataset_id") != "repository_reference_physics_v1":
        raise ValueError("unsupported reference physics dataset")
    constants = document["constants"]
    expected = {"version", "atomic_mass_constant_kg", "elementary_charge_c", "boltzmann_constant_j_k"}
    if set(constants) != expected:
        raise ValueError("reference physics constants differ from the cross-language contract")
    values = {name: float(constants[name]) for name in expected - {"version"}}
    if any(value <= 0 for value in values.values()):
        raise ValueError("physical constants must be positive")
    return f"""function constants = repository_particle_physics()
% Generated from physics/data/reference.json; do not edit or duplicate values.
constants = struct( ...
    'schema_version', 1, ...
    'dataset_id', '{document["dataset_id"]}', ...
    'version', '{constants["version"]}', ...
    'source_sha256', '{sha256(payload).hexdigest()}', ...
    'atomic_mass_constant_kg', {constants["atomic_mass_constant_kg"]}, ...
    'elementary_charge_c', {constants["elementary_charge_c"]}, ...
    'boltzmann_constant_j_k', {constants["boltzmann_constant_j_k"]}, ...
    'units', struct('atomic_mass_constant_kg', 'kg', ...
        'elementary_charge_c', 'C', 'boltzmann_constant_j_k', 'J/K'));
end
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=MATLAB_OUTPUT)
    args = parser.parse_args()
    expected = render_matlab()
    if args.check:
        if not args.output.is_file() or args.output.read_text(encoding="utf-8") != expected:
            raise SystemExit(f"PHYSICS_RESOURCES=FAIL stale_or_missing={args.output}")
        print("PHYSICS_RESOURCES=PASS")
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(expected.encode("utf-8"))
    print(f"PHYSICS_RESOURCES=BUILT PATH={args.output}")


if __name__ == "__main__":
    main()
