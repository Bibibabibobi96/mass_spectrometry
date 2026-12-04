"""Shared identity of frozen paired-pulse inputs, independent of stage reuse policy."""
from __future__ import annotations

import json
from pathlib import Path

from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import verify_record


def record_fingerprint(record: dict) -> dict:
    """Project the exact stored byte identity without adopting its transport path."""
    if (type(record.get("bytes")) is not int or record["bytes"]<0
            or not isinstance(record.get("sha256"),str) or len(record["sha256"])!=64):
        raise ValueError("frozen pulse record lacks complete byte identity")
    return {key:record[key] for key in ("bytes","sha256")}


def pulse_source_identity(plan: dict) -> dict:
    """Identify the frozen population, phase-space input and pulse physics."""
    if (type(plan.get('schema_version')) is not int or plan['schema_version'] != 3
            or plan.get('role') != 'paired_accelerator_pulse_plan' or 'source_csv' in plan
            or not isinstance(plan.get('source_table'), dict)):
        raise ValueError('current paired pulse source identity required')
    keys=("schema_version","role","particle_count","mass_amu","charge_state","source_time_us",
          "pulse","observation_times_us","off_electrode_voltages_v","clock_epoch_id",
          "instrument_epoch_us","frame_id","source_instance_id","original_mother_particle_ids",
          "original_birth_times_us","uncontinued_mother_particle_ids","selected_particle_ids","selection_basis")
    identity = {**{key:plan[key] for key in keys},"source_table":{**record_fingerprint(plan["source_table"]), "content_sha256":plan["source_table"]["content_sha256"], "rows":plan["source_table"]["rows"]}}
    if plan['schema_version'] == 3:
        identity['trajectory'] = {key: record_fingerprint(record) for key, record in plan['input_records'].items()
                                  if key.startswith(('trajectory_', 'discovery_pilot_'))}
    return identity


def simion_numerical_identity(plan: dict) -> dict:
    return {key:plan["numerics"][key] for key in ("maximum_step_us","simion_trajectory_quality")}


def read_current_simion_field_receipt(plan: dict) -> dict:
    """Verify the admitted Store field receipt, not a historical cache directory."""
    record=plan["input_records"].get("simion_field_source")
    if record is None:
        raise ValueError("current Store static field source required; historical cache publications are read-only")
    verify_record("pulse current SIMION field receipt",record)
    source=json.loads(Path(record["path"]).read_text(encoding="utf-8-sig"))
    if (source.get("status")!="success" or not isinstance(source.get("field_record"),dict)
            or not isinstance(source.get("cache_verification_record"),dict) or not source.get("asset_id")):
        raise ValueError("current Store static field receipt differs")
    return source


def simion_field_identity(plan: dict) -> dict:
    """Use the selected canonical member metadata, never a cache-directory lookup."""
    return record_fingerprint(read_current_simion_field_receipt(plan)["field_record"])


def simion_case_identity(plan: dict) -> str:
    return canonical_json_sha256(dict(physics=pulse_source_identity(plan),simion_numerics=simion_numerical_identity(plan),simion_field=simion_field_identity(plan)))
