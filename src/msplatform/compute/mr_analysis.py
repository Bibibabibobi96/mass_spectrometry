"""Independent MR mirror, Stripe, pulse and convergence calculation inputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.inputs.mr_operations import ExactKOperatingPointRequest, StripeOperatingSeedRequest
from msplatform.io.manifest_records import record_path


def compose_target_operating_point(*, mirror_manifest: Path, accelerator_contract: Path,
        accelerator_geometry_profile_id: str, contract: Path | None = None,
        chain_stamp: str | None = None, context, artifact_store) -> dict[str, Any]:
    """Feed one exact-K result into Stripe inversion using the same supplied Store.

    This is ordinary scientific composition: the two calculations retain their
    existing managed owners, with no chain Run or independent recovery object.
    """
    from contextlib import ExitStack
    from datetime import datetime
    from importlib.resources import files
    import re
    from msplatform.compute.api import calculate
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import file_record, require_completed_terminal_publication

    mirror = Path(mirror_manifest).resolve(strict=True)
    accelerator = Path(accelerator_contract).resolve(strict=True)
    contract = Path(contract or str(files("msplatform.components.multi_reflection_tof").joinpath(
        "config", "mr_physical_model_v2.json"))).resolve(strict=True)
    if not accelerator_geometry_profile_id:
        raise ValueError("Target operating-point composition requires an explicit accelerator geometry profile")
    stamp = chain_stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    if re.fullmatch(r"\d{8}_\d{6}(?:-[A-Za-z0-9][A-Za-z0-9_-]*)?", stamp) is None:
        raise ValueError("chain_stamp must be YYYYMMDD_HHMMSS with an optional safe suffix")
    with ExitStack() as guards:
        for path in (mirror, accelerator, contract):
            record = file_record(path, "required_evidence")
            guards.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        if mirror.name == "run_manifest.json":
            require_completed_terminal_publication(mirror)
            source_manifest = json.loads(mirror.read_text(encoding="utf-8-sig"))
            config_record = source_manifest.get("run_config")
            if isinstance(config_record, dict):
                config_path = record_path(config_record, base_dir=mirror.parent)
                if config_path != mirror.parent / "run_config.json":
                    raise ValueError("MR source config path differs from its manifest owner")
                guards.enter_context(guarded_file_identity(config_path,
                    expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]))
        exact = calculate(ExactKOperatingPointRequest(mirror, contract), context=context, artifact_store=artifact_store,
            run_id=stamp + "__analysis__python__mirror-exact-k-operating-point")
        exact_manifest = Path(exact["manifest"]["path"])
        stripe = calculate(StripeOperatingSeedRequest(exact_k_manifest=exact_manifest,
            accelerator_contract=accelerator, accelerator_geometry_profile_id=accelerator_geometry_profile_id,
            contract=contract), context=context, artifact_store=artifact_store,
            run_id=stamp + "__analysis__python__dual-stripe-exact-k-operating-seed")
        stripe_manifest = Path(stripe["manifest"]["path"])
        exact_summary = json.loads((exact_manifest.parent / "summary.json").read_text(encoding="utf-8-sig"))
        stripe_summary = json.loads((stripe_manifest.parent / "summary.json").read_text(encoding="utf-8-sig"))
        baseline = json.loads(contract.read_text(encoding="utf-8-sig"))
        target = float(baseline["nominal"]["target_drift_period_ratio"])
        return dict(status="success", qualification=stripe_summary["qualification"], contract=str(contract),
            target_drift_period_ratio=target,
            achieved_drift_period_ratio=exact_summary["selected_operating_point"]["calculated_td_over_t0"],
            target_half_oscillation_count=round(2.0 * target),
            exact_k_run_manifest=str(exact_manifest), stripe_run_manifest=str(stripe_manifest),
            mirror_energy_per_charge_v=exact_summary["selected_operating_point"]["energy_per_charge_v"],
            mirror_voltages_v=exact_summary["selected_operating_point"]["mirror_voltages_v"],
            stripe_biases_v=stripe_summary["selected_seed"]["stripe_biases_v"],
            next_gate=stripe_summary["next_gate"], exact_k_store_run_id=exact["store_run_id"],
            stripe_store_run_id=stripe["store_run_id"])
