"""Fail closed unless a requested multipole commercial-solver pilot is authorized."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from msplatform.components.rf_multipole.design_request_files import resolved_design_sha256

from msplatform.inputs.rf_budget import validate_budget_authorization, validate_resource_limits
from msplatform.inputs.rf_runtime import (
    _has_typed_particle_source,
    _load,
    _particle_count,
    _validated_typed_particle_count,
    resolve_runtime_profile,
)


def validate_pilot_budget(
    *,
    repo_root: Path,
    budget_path: Path,
    project_id: str,
    solver: str,
    runtime_profile_id: str,
    design_profile_id: str,
    particle_source_path: Path | None = None,
    retention_class: str,
    run_id: str | None = None,
    resolved_runtime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the runtime profile and validate the exact authorized pilot."""

    if resolved_runtime is not None:
        runtime = resolved_runtime
        if (runtime.get("role") != "multipole_resolved_runtime_profile"
                or runtime.get("project_id") != project_id
                or runtime.get("runtime_profile_id") != runtime_profile_id
                or runtime.get("design_profile_id") != design_profile_id
                or "campaign" in runtime):
            raise ValueError("resolved runtime identity differs from the budget request")
        design = runtime["design_profile_resolution"]["resolved_design"]
        if design.get("resolved_sha256") != resolved_design_sha256(design):
            raise ValueError("resolved runtime contains a stale logical design identity")
        budget = runtime["engineering_budget"]["inline_contract"]
        authority = _load(budget_path.resolve())
        if authority.get("role") != "multipole_engineering_budget_contract" or authority != budget:
            raise ValueError("frozen engineering-budget definition differs from its authority")
    else:
        budget = _load(budget_path.resolve())
        if budget.get("role") != "multipole_engineering_budget_contract":
            raise ValueError("finite RF requires its explicit engineering budget contract")
        runtime = resolve_runtime_profile(repo_root.resolve(), project_id, runtime_profile_id)
    stop_stage = runtime.get("stop_stage")
    if stop_stage not in {"transport", "mesh_build", "field_solve"}:
        raise ValueError("resolved runtime profile stop stage is missing or unsupported")
    expected_budget = Path(runtime["engineering_budget"]["path"]).resolve()
    if budget_path.resolve() != expected_budget:
        raise ValueError("engineering-budget path differs from runtime profile")
    scope, limits = validate_budget_authorization(budget, project_id)
    allowed_solvers = scope["allowed_solvers"]
    particle_source = runtime["particle_source"]
    release_source = "release_spec" in particle_source
    typed_source = not release_source and _has_typed_particle_source(particle_source)
    if release_source:
        particle_count = particle_source["particle_count"]
    elif typed_source:
        selected_path = Path(particle_source["path"])
        if particle_source_path is None or selected_path.resolve() != particle_source_path.resolve():
            raise ValueError("particle source differs from authorized runtime profile")
        # A freshly resolved profile already verified this table; a supplied
        # frozen profile must establish the same binding before budgeting.
        particle_count = (
            _validated_typed_particle_count(selected_path, particle_source)
            if resolved_runtime is not None else particle_source["particle_count"]
        )
    else:
        particle_count = _particle_count(Path(particle_source["path"]))
    expected_scope = {
        "project_id": project_id,
        "runtime_profile_id": runtime_profile_id,
        "stop_stage": stop_stage,
        "design_profile_id": design_profile_id,
        "particle_source_profile_id": particle_source["profile_id"],
        "particle_count": particle_count,
        "solver_numerics_profile_ids": {
            name: runtime["solver_numerics"][name]["profile_id"] for name in ("comsol", "simion")
        },
        "allowed_solvers": allowed_solvers,
        "retention_class": retention_class,
    }
    design_key = "expected_run_parent_resolved_design_sha256"
    registry_key = "expected_simion_solver_numerics_registry_sha256"
    design = runtime["design_profile_resolution"]
    simion_numerics = runtime["solver_numerics"]["simion"]
    if "applied_design_request" in design and design_key not in scope:
        raise ValueError("applied RF design requires its resolved design hash in the authorized scope")
    if solver == "simion" and "definition_record" in simion_numerics and registry_key not in scope:
        raise ValueError("explicit SIMION numerical registry requires its registry hash in the authorized scope")
    selected_hashes = {
        design_key: design["resolved_design"]["resolved_sha256"],
        registry_key: simion_numerics["registry_sha256"],
    }
    for key, selected in selected_hashes.items():
        if key not in scope:
            continue
        expected = scope[key]
        if (
            not isinstance(expected, str)
            or len(expected) != 64
            or any(character not in "0123456789ABCDEF" for character in expected)
        ):
            raise ValueError(f"{key} must be uppercase SHA-256")
        if expected != selected.upper():
            raise ValueError(f"{key} differs from the selected RF runtime")
        expected_scope[key] = expected
    authorized_run_id = scope.get("authorized_run_id")
    if authorized_run_id is not None:
        if (
            not isinstance(authorized_run_id, str)
            or not authorized_run_id
            or authorized_run_id != authorized_run_id.strip()
        ):
            raise ValueError("authorized_run_id must be a nonempty trimmed string")
        expected_scope["authorized_run_id"] = authorized_run_id
    if scope != expected_scope:
        raise ValueError("requested pilot identity differs from authorized scope")
    if run_id is not None and authorized_run_id is not None and run_id != authorized_run_id:
        raise ValueError("explicit run ID differs from authorized_run_id")
    if solver not in scope["allowed_solvers"]:
        raise ValueError(f"solver is not authorized: {solver}")
    if release_source:
        if particle_source_path is not None:
            raise ValueError("release-spec runtime does not accept an external particle source")
        if solver != "simion":
            raise ValueError("release-spec materialization is currently implemented for SIMION only")
    elif (
        particle_source_path is None
        or Path(particle_source["path"]).resolve() != particle_source_path.resolve()
    ):
        raise ValueError("particle source differs from authorized runtime profile")
    if "maximum_mesh_cells" in limits:
        mesh = runtime["solver_numerics"][solver]["values"].get("mesh", {})
        if solver != "comsol" or mesh.get("strategy") != "physical_segment_hybrid_swept_tetra_v1":
            raise ValueError("maximum_mesh_cells requires a COMSOL physical-segment hybrid mesh profile")
    if "maximum_pa_grid_points" in limits and solver != "simion":
        raise ValueError("maximum_pa_grid_points is only valid for SIMION")
    validate_resource_limits(limits, budget["full_matrix_authorization"])
    wall_clock = limits["wall_clock_seconds_by_solver"]
    return {
        "schema_version": 1,
        "role": "multipole_resolved_resource_budget",
        "project_id": project_id,
        "solver": solver,
        "runtime_profile_id": runtime_profile_id,
        "stop_stage": stop_stage,
        "design_profile_id": design_profile_id,
        "particle_source_profile_id": runtime["particle_source"]["profile_id"],
        "solver_numerics_profile_id": runtime["solver_numerics"][solver]["profile_id"],
        "solver_numerics": runtime["solver_numerics"][solver]["values"],
        "retention_class": retention_class,
        "authorized_run_id": authorized_run_id,
        "expected_run_parent_resolved_design_sha256": scope.get(design_key),
        "limits": {**limits, "wall_clock_seconds": wall_clock[solver]},
        "budget_path": str(expected_budget),
        **({"particle_source": particle_source} if release_source or typed_source else {}),
    }


def _require_distinct_output(output: Path, inputs: tuple[Path | None, ...]) -> None:
    """A resolved receipt cannot overwrite an effective declared budget input."""
    target = output.resolve()
    for source in inputs:
        if source is not None and (target == source.resolve()
                or target.exists() and source.exists() and target.samefile(source)):
            raise ValueError(f"RF budget output aliases a declared input: {source}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--budget", required=True, type=Path)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--solver", required=True, choices=("comsol", "simion"))
    parser.add_argument("--runtime-profile-id", required=True)
    parser.add_argument("--design-profile-id", required=True)
    parser.add_argument("--particle-source", type=Path)
    parser.add_argument("--retention-class", required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--resolved-runtime-profile", type=Path)
    args = parser.parse_args(argv)
    result = validate_pilot_budget(
        repo_root=args.repo_root,
        budget_path=args.budget,
        project_id=args.project_id,
        solver=args.solver,
        runtime_profile_id=args.runtime_profile_id,
        design_profile_id=args.design_profile_id,
        particle_source_path=args.particle_source,
        retention_class=args.retention_class,
        run_id=args.run_id,
        resolved_runtime=(_load(args.resolved_runtime_profile) if args.resolved_runtime_profile else None),
    )
    source = result.get("particle_source", {})
    authority_paths = (
        Path(record["path"]) for name in ("release_spec", "recorded_source_receipt", "volume_snapshot_receipt")
        if isinstance(record := source.get(name), dict) and isinstance(record.get("path"), str)
    )
    _require_distinct_output(
        args.output, (args.budget, args.resolved_runtime_profile, args.particle_source, *authority_paths),
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MULTIPOLE_RESOURCE_BUDGET=PASS PROJECT={args.project_id} SOLVER={args.solver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
