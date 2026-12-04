"""Execute fixed-grid correction analysis inside the managed MR action.

The enclosing application/Store action admits and holds the immutable source
records. This leaf selects the requested calculation and writes its one result;
it does not register a run, recover a stage or invoke a solver.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from msplatform.components.multi_reflection_tof import fixed_grid_voltage_correction as correction
from msplatform.contracts.machine_contracts import ModelContractError


def execute(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    for name in (
        "refinement", "family", "axis-basis", "l1-basis", "sampling-plan",
        "fixed-probe-contract", "fixed-period", "fixed-l1",
        "fixed-project-contract", "project-contract", "output",
    ):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--gamma-gradient-source", type=Path)
    parser.add_argument("--native-l1", type=Path)
    parser.add_argument("--native-l1-probe", type=Path)
    parser.add_argument("--secant-l1-probe", type=Path)
    for name in (
        "source-correction", "secant-point", "secant-probe-contract",
        "secant-period", "secant-l1", "secant-project-contract",
    ):
        parser.add_argument(f"--{name}", type=Path)
    args = parser.parse_args(argv)
    secant_paths = (
        args.source_correction, args.secant_point, args.secant_probe_contract,
        args.secant_period, args.secant_l1, args.secant_project_contract,
    )
    if any(path is not None for path in secant_paths):
        if not all(path is not None for path in secant_paths):
            raise ModelContractError("all fixed-grid secant inputs are required together")
        result = correction.build_secant_correction_proposal(
            family_path=args.family,
            axis_basis_path=args.axis_basis,
            sampling_plan_path=args.sampling_plan,
            source_correction_path=args.source_correction,
            base_probe_path=args.fixed_probe_contract,
            base_period_path=args.fixed_period,
            base_l1_path=args.fixed_l1,
            base_project_contract_path=args.fixed_project_contract,
            secant_point_path=args.secant_point,
            secant_probe_path=args.secant_probe_contract,
            secant_period_path=args.secant_period,
            secant_l1_path=args.secant_l1,
            secant_l1_probe_path=args.secant_l1_probe,
            secant_project_contract_path=args.secant_project_contract,
            project_contract_path=args.project_contract,
        )
    else:
        result = correction.build_correction_proposal(
            refinement_path=args.refinement,
            family_path=args.family,
            axis_basis_path=args.axis_basis,
            l1_basis_path=args.l1_basis,
            sampling_plan_path=args.sampling_plan,
            fixed_probe_contract_path=args.fixed_probe_contract,
            fixed_period_path=args.fixed_period,
            fixed_l1_path=args.fixed_l1,
            fixed_project_contract_path=args.fixed_project_contract,
            project_contract_path=args.project_contract,
            gamma_gradient_source_path=args.gamma_gradient_source,
            native_l1_path=args.native_l1,
            native_l1_probe_path=args.native_l1_probe,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return 0
