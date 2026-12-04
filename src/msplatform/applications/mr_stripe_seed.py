"""Admit Stripe scientific inputs and execute the existing Store action package."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any
from msplatform.components.multi_reflection_tof import stripe_operating_seed as science
from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority
from msplatform.components.multi_reflection_tof.mirror_family_receipt import load_managed_mirror_family
from msplatform.applications.mr_exact_k import load_managed_exact_k_operating_point
from msplatform.applications.mr_native_dual_stripe import analyze_native_dual_stripe_l0
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.results.mr_stripe_records import read_seed_authority_records
from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object
from msplatform.execution.host_resource_python import ensure_heavy_entry

def build_parameter_authority_from_managed_seed(manifest_path: Path) -> dict[str, Any]:
    """Verify a recorded seed and reclassify its authority without solving."""
    return science.build_parameter_authority(**read_seed_authority_records(manifest_path))

def build_operating_seed_report(mirror_manifest: Path, downstream_contract: Path, *, accelerator_geometry_authority) -> dict[str, Any]:
    return science.build_operating_seed_report(load_managed_mirror_family(mirror_manifest, downstream_contract), accelerator_geometry_authority=accelerator_geometry_authority, response_analyzer=analyze_native_dual_stripe_l0)

def build_operating_seed_report_from_fixed_grid(fixed_grid_manifest: Path, downstream_contract: Path, *, accelerator_geometry_authority) -> dict[str, Any]:
    from msplatform.components.multi_reflection_tof.fixed_grid_mirror_stripe_handoff import load_fixed_grid_mirror_point
    return science.build_operating_seed_report_from_fixed_grid(load_fixed_grid_mirror_point(fixed_grid_manifest, downstream_contract), accelerator_geometry_authority=accelerator_geometry_authority, response_analyzer=analyze_native_dual_stripe_l0, manifest_sha256=file_sha256(fixed_grid_manifest.resolve()))

def build_operating_seed_report_from_exact_k(exact_k_manifest: Path, downstream_contract: Path, *, accelerator_geometry_authority) -> dict[str, Any]:
    return science.build_operating_seed_report_from_exact_k(load_managed_exact_k_operating_point(exact_k_manifest, downstream_contract), accelerator_geometry_authority=accelerator_geometry_authority, response_analyzer=analyze_native_dual_stripe_l0)

def run_worker_package(package_path: Path) -> dict[str, Any]:
    """Execute the selected frozen scientific inputs within their existing Store action."""
    package = load_json_object(package_path)
    if type(package.get("schema_version")) is not int or package["schema_version"] != 1 or package.get("role") != "mr_action_inputs":
        raise ValueError("Stripe worker requires the current private MR action package")
    config = load_json_object(Path(package["run_config"]))
    if config.get("run_id") != package["run_id"]:
        raise ValueError("Stripe worker package and frozen run identity differ")
    inputs = config["inputs"]
    sources = [(name, inputs.get(name)) for name in ("parent_operating_seed_run_manifest", "parent_mirror_run_manifest", "parent_exact_k_run_manifest", "parent_fixed_grid_run_manifest") if inputs.get(name)]
    if len(sources) != 1:
        raise ValueError("Stripe worker requires exactly one frozen scientific source")
    name, source = sources[0]
    if name == "parent_operating_seed_run_manifest":
        report = build_parameter_authority_from_managed_seed(Path(source))
    else:
        contract = Path(inputs["physical_model"])
        parameters = package["parameters"]
        authority = read_accelerator_geometry_authority(read_current_physical_model(contract).document, component_contract_path=Path(inputs["accelerator_component_contract"]), geometry_profile_id=parameters["AcceleratorGeometryProfileId"])
        if name == "parent_mirror_run_manifest":
            report = build_operating_seed_report(Path(source), contract, accelerator_geometry_authority=authority)
        elif name == "parent_exact_k_run_manifest":
            report = build_operating_seed_report_from_exact_k(Path(source), contract, accelerator_geometry_authority=authority)
        else:
            report = build_operating_seed_report_from_fixed_grid(Path(source), contract, accelerator_geometry_authority=authority)
    output = Path(package["summary"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8", newline="\n")
    return report

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args(argv)
    ensure_heavy_entry("msplatform.applications.mr_stripe_seed")
    run_worker_package(args.package)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
