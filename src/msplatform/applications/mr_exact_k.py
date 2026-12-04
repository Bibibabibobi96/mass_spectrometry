"""Admit Exact-K sources and execute the private managed numerical worker."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.components.multi_reflection_tof import mirror_exact_k as science
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.applications.mr_physical_model import admit_recorded_mr_model
from msplatform.components.multi_reflection_tof.mirror_family_receipt import load_managed_mirror_family
from msplatform.execution.host_resource_python import ensure_heavy_entry
from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object
from msplatform.results.mr_exact_k_records import read_exact_k_records, read_exact_k_summary


def load_managed_exact_k_operating_point(manifest_path: Path, downstream_contract_path: Path | None = None) -> science.ManagedExactKOperatingPoint:
    """Apply immutable record admission before the original scientific checks."""
    try:
        records = read_exact_k_records(manifest_path)
    except ValueError as error:
        raise ModelContractError(str(error)) from error
    contract = admit_recorded_mr_model(records["contract_path"])
    downstream = read_current_physical_model(downstream_contract_path.resolve()).document if downstream_contract_path is not None else contract
    science.require_same_exact_k_contract(contract, downstream)
    try:
        summary = read_exact_k_summary(records, expected_status=science.EXACT_K_SUMMARY_STATUS)
    except ValueError as error:
        raise ModelContractError(str(error)) from error
    return science.admit_exact_k_operating_point(summary, contract, downstream,
        run_id=str(records["manifest"]["run_id"]), manifest_sha256=records["manifest_sha256"],
        parent_mirror_manifest_sha256=str(records["parent_record"].get("sha256", "")).upper())


def solve_exact_k_operating_point(mirror_manifest_path: Path, contract_path: Path) -> dict[str, Any]:
    """Admit selected files and bind their identities for the scientific calculation."""
    model_input = read_current_physical_model(contract_path)
    contract = model_input.document
    managed = load_managed_mirror_family(mirror_manifest_path, contract_path)
    identity = {"mirror_manifest": {"path": str(mirror_manifest_path.resolve()),
        "sha256": file_sha256(mirror_manifest_path), "run_id": managed.run_id},
        "physical_model": model_input.source_record}
    result = science.solve_exact_k_operating_point(contract, managed, input_identity=identity)
    result["schema_version"] = 3
    return result


def run_worker_package(package_path: Path) -> dict[str, Any]:
    """Consume only the existing private MR action package and its frozen config."""
    package = load_json_object(package_path)
    if type(package.get("schema_version")) is not int or package["schema_version"] != 1 or package.get("role") != "mr_action_inputs":
        raise ValueError("Exact-K worker requires the current private MR action package")
    config = load_json_object(Path(package["run_config"]))
    if config.get("run_id") != package["run_id"]:
        raise ValueError("Exact-K worker package and frozen run identity differ")
    inputs = config["inputs"]
    if "candidate_contract" in inputs:
        raise ValueError("Exact-K worker rejects the retired candidate_contract input")
    for key in ("physical_model", "parent_mirror_run_manifest"):
        if not isinstance(inputs.get(key), str) or not inputs[key]:
            raise ValueError("Exact-K worker requires its frozen " + key)
    result = solve_exact_k_operating_point(Path(inputs["parent_mirror_run_manifest"]), Path(inputs["physical_model"]))
    output = Path(package["summary"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    arguments = parser.parse_args(argv)
    ensure_heavy_entry("msplatform.applications.mr_exact_k")
    try:
        result = run_worker_package(arguments.package)
    except (ModelContractError, KeyError, TypeError, ValueError) as error:
        print(f"MRTOF_EXACT_K_OPERATING_POINT=FAIL ERROR={error}")
        return 1
    point = result["selected_operating_point"]
    print("MRTOF_EXACT_K_OPERATING_POINT=PASS "
        f"ENERGY_V={point['energy_per_charge_v']:.12g} "
        f"K_RESIDUAL={point['exact_k_residual']:.12g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
