"""Prepare one run-frozen IP dispatch request; never launch native work."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from typing import Sequence

from msplatform.adapters.simion.ip_evaluation import render_batch_iob_templates
from msplatform.execution import simion_dispatch as resource_scheduler
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.results import ip_frozen_runtime
from msplatform.results.ip_frozen_runtime import archive_merged_worker_csv_enabled

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def dispatch_request_for_field(run: Path, c: dict, pa_sha: str, retain: bool, *, processor_program: Path) -> dict:
    """Project frozen science and native field identity without creating assets."""
    identity = {key:c[key] for key in ("baseline", "numerics", "source", "native_operating_point", "native_projection")}
    if "coordinate_transform" in c:
        identity["coordinate_transform"] = c["coordinate_transform"]
    identity["native_timing"] = c["native_timing"]
    if "injected_source" in c:
        identity["injected_source"] = _read(run/"inputs/injected_source.json")["source_states"]
    identity["programs"] = {name:file_sha256(processor_program if name == "processor.lua" else run/"simion"/name) for name in ("processor.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua")}
    identity["retain_batch_trajectories"] = retain
    request = dict(solver="SIMION", field_kind="rf", particle_count=c["source"]["particle_count"], independent_particles=True,
                   rf_steps_per_period=c["numerics"]["rf_steps_per_period"], trajectory_quality=c["numerics"]["trajectory_quality"],
                   frontend_grid_profile_id="ion_processor_native_uniform_grid", frontend_cell_mm_xyz=[c["numerics"]["native_grid_mm"]]*3,
                   trajectory_quality_profile_id=("ion_processor_retained_native_trajectories" if retain else "ion_processor_csv_native_trajectories"), time_integration_profile_id="ion_processor_rf_hs1_stage_boundaries",
                   frontend_pa0_sha256=pa_sha, case_input_sha256=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest().upper(),
                   workload_topology_id="ion_processor_one_native_instance_15_adjustable_electrodes",
                   field_loading_policy_id=("native_all_15_basis_force_audit_retained_trajectories" if retain else "native_all_15_basis_force_audit_csv_diagnostics"))
    return request


def prepare_request(run: Path, native_pa0_record: dict | None = None) -> dict:
    """Describe the real one-instance native loading identity without CPU limits."""
    c = _read(run/"inputs/resolved_model.json")
    archive_merged_worker_csv_enabled(run)
    profile = ip_frozen_runtime.read_frozen_runtime_profile(run)
    retain = profile["retain_batch_trajectories"]
    if not isinstance(retain, bool):
        raise ValueError("retain_batch_trajectories must be boolean")
    field = Path(c["native_field"]["directory"])/"processor.pa0"
    source_manifest = c["native_field"].get("source_manifest")
    if source_manifest:
        if native_pa0_record is not None:
            raise ValueError("external published field cannot override manifest identity")
        parent = Path(source_manifest).parent
        manifest = _read(Path(source_manifest))
        outputs = manifest["outputs"]
        records = list(manifest["inputs"].values()) + (list(outputs.values()) if isinstance(outputs, dict) else outputs)
        pa_sha = next(r["sha256"] for r in records if record_path(r, base_dir=parent)==field.resolve())
    elif native_pa0_record is not None:
        # Internal PS projection: its live public guard owns this new run's PA.
        # This is not an authorization to reuse external or unprotected assets.
        if (not field.resolve().is_relative_to(run.resolve())
                or record_path(native_pa0_record) != field.resolve()
                or native_pa0_record.get("bytes") != field.stat().st_size
                or not re.fullmatch(r"[0-9A-Fa-f]{64}", str(native_pa0_record.get("sha256", "")))):
            raise ValueError("guarded native controller record differs from this run")
        pa_sha = native_pa0_record["sha256"]
    else:
        pa_sha = file_sha256(field)
    request = dispatch_request_for_field(run, c, pa_sha, retain, processor_program=run/"simion/processor.lua")
    templates = not bool(source_manifest)
    preparation = dict(requires_vendor_templates=templates, native_pa0_record=dict(path=str(field.resolve()),bytes=field.stat().st_size,sha256=pa_sha),
                       template_count=request["particle_count"],script=str(run/"simion/build_batch_iobs.lua"))
    if templates:
        destinations=[]
        for index in range(1,request["particle_count"]+1):
            folder=run/f"simion_batch_{index:04d}"
            folder.mkdir(exist_ok=True)
            destinations.append(str((folder/"processor.iob").resolve()).replace("\\","/"))
        script=render_batch_iob_templates(run/"simion/processor.iob", field, destinations)
        (run/"simion/build_batch_iobs.lua").write_text(script,encoding="utf-8")
    _write(run/"inputs/batch_iob_preparation.json",preparation)
    # Validate using the public planner; the runner performs live planning again.
    resource_scheduler.plan_simion_dispatch(request, [])
    _write(run/"inputs/simion_dispatch_request.json", request)
    return request


def main(argv: Sequence[str] | None = None) -> None:
    """Private frozen-run projection only; flight remains under the existing owner."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--native-pa0-record", type=json.loads, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    print(json.dumps(prepare_request(args.run, args.native_pa0_record)))


if __name__ == "__main__":
    main()
