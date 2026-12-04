"""Load the verified fixed-mirror, variable-slow-energy Stripe operating point."""
from __future__ import annotations

from dataclasses import dataclass
import argparse
import json
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import named_manifest_record, record_path, verify_record
from msplatform.components.multi_reflection_tof.fixed_grid_mirror_stripe_handoff import (
    load_fixed_grid_mirror_point,
)
from msplatform.components.multi_reflection_tof.mirror_l0 import MirrorL0Design
from msplatform.components.multi_reflection_tof.physical_model import validate_physical_model
from msplatform.contracts.machine_contracts import ModelContractError


@dataclass(frozen=True)
class FixedMirrorStripeOperatingPoint:
    """One manifest-bound mirror/Stripe centre for downstream components."""

    stripe_run_id: str
    fixed_grid_run_id: str
    axial_energy_per_charge_v: float
    slow_energy_per_charge_v: float
    mirror_voltages_v: tuple[float, float, float, float, float]
    stripe_biases_v: tuple[float, float]
    target_period_ratio: float
    predicted_period_ratio: float
    mirror_reduced_period_mm_per_sqrt_v: float
    mirror_axial_width_w_mm: float
    mirror_design: MirrorL0Design
    contract: dict[str, Any]


def _object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be an object")
    return value




def _finite(value: Any, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ModelContractError(f"{label} must be finite") from exc
    if not math.isfinite(result):
        raise ModelContractError(f"{label} must be finite")
    return result


_CURRENT_MODEL = "mr_physical_model_v2.json"
_RECORDED_MODEL = "simion_candidate_two_zone.json"
_FIXED_STRIPE_SCIENCE = "fixed_grid_native_mirror_exact_K_slow_energy_and_spatial_return_inverse_complete"


def current_fixed_mirror_stripe_model_record(
    inputs: object, *, run_root: Path
) -> Mapping[str, Any]:
    """Select the single canonical model emitted by the current Stripe producer."""
    if not isinstance(inputs, Mapping) or "physical_model" not in inputs or "downstream_contract" in inputs:
        raise ModelContractError("current fixed-mirror Stripe requires its physical_model input role only")
    record = named_manifest_record(inputs, _CURRENT_MODEL, "current downstream model", error_type=ModelContractError)
    if (
        record != inputs["physical_model"]
        or record_path(record, base_dir=run_root) != run_root / "inputs" / _CURRENT_MODEL
        or any(Path(str(item.get("path", ""))).name == _RECORDED_MODEL
               for item in inputs.values() if isinstance(item, Mapping))
    ):
        raise ModelContractError("current fixed-mirror Stripe has a noncanonical or mixed model identity")
    return record


def current_fixed_mirror_stripe_scientific_status(summary: object, *, run_id: str) -> str:
    if (
        not isinstance(summary, Mapping)
        or summary.get("status") != "success"
        or summary.get("run_id") != run_id
        or summary.get("scientific_status") != _FIXED_STRIPE_SCIENCE
    ):
        raise ModelContractError("Reusable Stripe lacks its explicit completed current scientific status")
    return _FIXED_STRIPE_SCIENCE


def load_fixed_mirror_stripe_operating_point(
    stripe_manifest_path: Path,
    downstream_contract_path: Path | None = None,
    *,
    historical: bool = False,
) -> FixedMirrorStripeOperatingPoint:
    """Join verified current Stripe output, or explicitly cold-read frozen r3 evidence."""
    path = stripe_manifest_path.resolve()
    root = path.parent
    manifest = _object(path, "fixed-mirror Stripe manifest")
    if (
        manifest.get("schema_version") != 2
        or manifest.get("project") != "multi_reflection_tof"
        or manifest.get("mode") != "dual_stripe_fixed_grid_native_downstream_seed"
        or manifest.get("status") != "success"
    ):
        raise ModelContractError("fixed-mirror Stripe manifest identity is invalid")
    try:
        verify_record("run_config", manifest["run_config"], base_dir=root)
        for name, record in manifest.get("inputs", {}).items():
            verify_record(f"input {name}", record, base_dir=root)
        for index, record in enumerate(manifest.get("outputs", []), start=1):
            verify_record(f"output {index}", record, base_dir=root)
    except (AssertionError, KeyError, TypeError, ValueError) as exc:
        raise ModelContractError("fixed-mirror Stripe manifest integrity failed") from exc

    parent_record = named_manifest_record(
        manifest.get("inputs"), "parent_fixed_grid_run_manifest.json", "fixed-grid parent", error_type=ModelContractError,
    )
    if historical:
        if "physical_model" in manifest["inputs"]:
            raise ModelContractError("current fixed-mirror Stripe is not a historical recording")
        contract_record = named_manifest_record(
            manifest["inputs"], _RECORDED_MODEL, "recorded downstream contract", error_type=ModelContractError,
        )
    else:
        if manifest.get("run_id") != root.name:
            raise ModelContractError("current fixed-mirror Stripe manifest run identity differs")
        contract_record = current_fixed_mirror_stripe_model_record(manifest.get("inputs"), run_root=root)
    summary_record = named_manifest_record(manifest.get("outputs"), "summary.json", "summary", error_type=ModelContractError)
    parent_path = record_path(parent_record, base_dir=root)
    contract_path = record_path(contract_record, base_dir=root)
    summary_path = record_path(summary_record, base_dir=root)
    parent_manifest = _object(parent_path, "fixed-grid parent manifest")
    summary = _object(summary_path, "fixed-mirror Stripe summary")
    scientific_status = summary.get("status") if historical else current_fixed_mirror_stripe_scientific_status(
        summary, run_id=manifest["run_id"],
    )
    if not historical:
        if summary_path != root / "summary.json":
            raise ModelContractError("current fixed-mirror Stripe summary is not the canonical current output")
        validate_physical_model(_object(contract_path, "current fixed-mirror Stripe physical model"))
    if downstream_contract_path is None:
        mirror = load_fixed_grid_mirror_point(parent_path, contract_path,
            downstream_record=dict(contract_record, path=str(contract_path)))
    else:
        mirror = load_fixed_grid_mirror_point(parent_path, downstream_contract_path.resolve())
    return decode_fixed_mirror_stripe_operating_point(
        manifest, parent_manifest, summary, mirror,
        parent_manifest_sha256=file_sha256(parent_path), scientific_status=scientific_status,
    )


def decode_fixed_mirror_stripe_operating_point(
    manifest: Mapping[str, Any], parent_manifest: Mapping[str, Any],
    summary: Mapping[str, Any], mirror: Any, *, parent_manifest_sha256: str,
    scientific_status: Any,
) -> FixedMirrorStripeOperatingPoint:
    """Decode the original selected point after the caller admits its evidence.

    Current Store callers select scientific_status explicitly. Historical file
    readers retain their exact recorded status; no field-presence fallback exists.
    """
    if (
        summary.get("schema_version") != 3
        or summary.get("role")
        != "mrtof_dual_stripe_paper_theory_instance_specific_operating_seed_family"
        or scientific_status != _FIXED_STRIPE_SCIENCE
        or str(summary.get("fixed_grid_manifest_sha256", "")).upper()
        != str(parent_manifest_sha256).upper()
    ):
        raise ModelContractError("fixed-mirror Stripe summary identity is invalid")
    seed = summary.get("selected_seed")
    materialized = (
        seed.get("native_spatial_return_materialization")
        if isinstance(seed, Mapping) else None
    )
    if not isinstance(seed, Mapping) or not isinstance(materialized, Mapping):
        raise ModelContractError("fixed-mirror Stripe summary lacks its selected materialization")
    axial = _finite(seed.get("selected_axial_energy_per_charge_v"), "selected axial energy")
    slow = _finite(seed.get("selected_exact_K_slow_energy_per_charge_v"), "selected slow energy")
    target = _finite(seed.get("target_drift_period_ratio"), "target K")
    predicted = _finite(seed.get("predicted_continuous_oscillation_count"), "predicted K")
    biases = tuple(_finite(value, "Stripe bias") for value in seed.get("stripe_biases_v", []))
    materialized_biases = tuple(
        _finite(value, "materialized Stripe bias")
        for value in materialized.get("stripe_biases_v", [])
    )
    if (
        axial != mirror.nominal_energy_per_charge_v
        or slow <= 0.0
        or len(biases) != 2
        or biases != materialized_biases
        or _finite(materialized.get("source_slow_energy_per_charge_v"), "materialized slow energy") != slow
        or _finite(materialized.get("axial_energy_per_charge_v"), "materialized axial energy") != axial
        or _finite(materialized.get("continuous_oscillation_count"), "materialized K") != predicted
        or not math.isclose(predicted, target, rel_tol=0.0, abs_tol=1e-12)
    ):
        raise ModelContractError("fixed-mirror Stripe selected point is internally inconsistent")
    return FixedMirrorStripeOperatingPoint(
        stripe_run_id=str(manifest["run_id"]),
        fixed_grid_run_id=str(parent_manifest["run_id"]),
        axial_energy_per_charge_v=axial,
        slow_energy_per_charge_v=slow,
        mirror_voltages_v=tuple(mirror.design.electrode_voltages_v),
        stripe_biases_v=(biases[0], biases[1]),
        target_period_ratio=target,
        predicted_period_ratio=predicted,
        mirror_reduced_period_mm_per_sqrt_v=mirror.nominal_reduced_period_mm_per_sqrt_v,
        mirror_axial_width_w_mm=mirror.nominal_axial_width_w_mm,
        mirror_design=mirror.design,
        contract=mirror.contract,
    )


def build_downstream_authority_receipt(stripe_manifest_path: Path, *, historical: bool = False) -> dict[str, Any]:
    """Serialize the compact subset consumed by accelerator and prism workflows."""
    point = load_fixed_mirror_stripe_operating_point(stripe_manifest_path, historical=historical)
    return {
        "schema_version": 1,
        "role": "mrtof_fixed_mirror_stripe_downstream_operating_authority",
        "status": "success",
        "qualification": "analytic_exact_K_center__finite_3d_stripe_and_full_flight_pending",
        "source_stripe_run_id": point.stripe_run_id,
        "source_fixed_grid_run_id": point.fixed_grid_run_id,
        "source_stripe_manifest_sha256": file_sha256(stripe_manifest_path.resolve()),
        "axial_energy_per_charge_v": point.axial_energy_per_charge_v,
        "slow_energy_per_charge_v": point.slow_energy_per_charge_v,
        "mirror_voltages_v": list(point.mirror_voltages_v),
        "stripe_biases_v": list(point.stripe_biases_v),
        "target_period_ratio": point.target_period_ratio,
        "predicted_period_ratio": point.predicted_period_ratio,
        "mirror_reduced_period_mm_per_sqrt_v": point.mirror_reduced_period_mm_per_sqrt_v,
        "mirror_axial_width_w_mm": point.mirror_axial_width_w_mm,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    receipt = build_downstream_authority_receipt(arguments.manifest)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(
        json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    print("MRTOF_FIXED_MIRROR_STRIPE_AUTHORITY=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
