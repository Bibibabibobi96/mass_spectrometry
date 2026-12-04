"""Exact cold connector-state decoding; no author or native execution entry."""

from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import hashlib
import json
import numpy as np
from msplatform.io.file_identity import file_sha256 as _sha256
from msplatform.io.manifest_records import guarded_input_records, file_record, record_path
from msplatform.results.oa_pre_pulse_source import load_frozen_pre_pulse_source, load_recorded_pre_pulse_checkpoint
from msplatform.results.oa_recorded_aperture import read_pre_pulse_members
from msplatform.analysis.oa_connector_residual import ConnectorResidualSource

_TIME_SERIES_EQUIVALENCE_PROTOCOL = "resolved_pulse_epoch_state_equivalence_v1"


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("time-series receipt must be a JSON object")
    return value


def _decode_time_series_source(
    *,
    state_path: Path,
    receipt_path: Path,
    mother_count: int,
    screened_count: int,
    sample_index: int,
) -> ConnectorResidualSource:
    """Load one pulse-disabled source after validating its state-table receipt."""

    if mother_count < 1 or not 1 <= screened_count <= mother_count:
        raise ValueError("mother and screened population counts are invalid")
    receipt = _load_json(receipt_path)
    if type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1:
        raise ValueError("unsupported archived time-series receipt version")
    if (
        receipt.get("role") != "rf_oatof_pre_pulse_time_series_screening_receipt"
        or receipt.get("status") != "success"
        or receipt.get("pulse_disabled") is not True
    ):
        raise ValueError("source receipt is not a successful pulse-disabled screen")
    states = receipt.get("outputs", {}).get("states", {})
    if states.get("sha256") != _sha256(state_path):
        raise ValueError("source receipt does not bind the state table")
    census = receipt.get("sample_census")
    if not isinstance(census, list) or not 1 <= sample_index <= len(census):
        raise ValueError("source receipt lacks the selected sample")
    selected = census[sample_index - 1]
    if selected.get("sample_index") != sample_index:
        raise ValueError("source receipt selected sample differs")
    alive = selected.get("alive_count")
    missing = selected.get("missing_count")
    if not isinstance(alive, int) or not isinstance(missing, int) or alive + missing != screened_count:
        raise ValueError("source receipt census does not close against screened count")
    source = load_frozen_pre_pulse_source(state_path, time_series_sample_index=sample_index)
    if source.particle_ids.size != alive:
        raise ValueError("selected state count differs from the receipt census")
    return ConnectorResidualSource(
        source.particle_ids,
        source.state,
        source.instrument_time_us,
        file_record(state_path, "required_evidence"),
        file_record(receipt_path, "required_evidence"),
        mother_count,
        screened_count,
        "pulse_disabled_time_series",
        None,
    )


def _manifest_output_record(manifest: dict[str, Any], name: str) -> dict[str, Any]:
    records = [
        item
        for item in manifest.get("outputs", [])
        if isinstance(item, dict) and Path(str(item.get("path", ""))).name == name
    ]
    if len(records) != 1:
        raise ValueError(f"run manifest lacks one {name} output record")
    return records[0]


def _decode_fixed_source(
    *,
    state_path: Path,
    summary_path: Path,
    run_manifest_path: Path,
    mother_count: int,
    screened_count: int,
) -> ConnectorResidualSource:
    """Load one direct integration-pulse checkpoint with manifest binding.

    This is intentionally separate from the legacy pulse-disabled time-series
    reader.  The fixed checkpoint is valid only when the successful run summary
    and manifest bind it to the resolved pulse epoch and complete handoff
    population.  It never chooses an RF sample index.
    """

    if mother_count < 1 or not 1 <= screened_count <= mother_count:
        raise ValueError("mother and screened population counts are invalid")
    manifest = _load_json(run_manifest_path)
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] not in (1, 2):
        raise ValueError("unsupported archived fixed-pulse manifest version")
    if manifest.get("role") != "simulation_run_manifest" or manifest.get("status") != "success":
        raise ValueError("fixed-pulse run manifest is not successful")
    output = _manifest_output_record(manifest, "single_flight_particle_checkpoints.csv")
    if record_path(output, base_dir=run_manifest_path.parent) != state_path.resolve():
        raise ValueError("archived checkpoint path is not bound to the explicit state record")
    if output.get("sha256") != _sha256(state_path):
        raise ValueError("fixed-pulse run manifest does not bind the checkpoint table")
    summary = _load_json(summary_path)
    if type(summary.get("schema_version")) is not int or summary["schema_version"] != 3:
        raise ValueError("unsupported archived fixed-pulse summary version")
    if summary.get("role") != "rf_oatof_simion_single_flight_summary" or summary.get("status") != "success":
        raise ValueError("fixed-pulse summary is not successful")
    try:
        pulse_time_us = float(summary["pulse_effective_time_us"])
        census = summary["census"]
        observed = summary["observed_cohort_authority"]
        released = observed["source_release"]
        checkpoint = observed["pre_pulse_state"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("fixed-pulse summary lacks governed checkpoint census") from exc
    released_ids = released.get("ordered_particle_ids") if isinstance(released, dict) else None
    if (
        not isinstance(released_ids, list)
        or released_ids != sorted(set(released_ids))
        or len(released_ids) != screened_count
        or census.get("launched") != screened_count
        or released.get("count") != screened_count
    ):
        raise ValueError("fixed-pulse source-release census differs from screened count")
    screened_id_sha256 = (
        hashlib.sha256(json.dumps(released_ids, separators=(",", ":")).encode("utf-8")).hexdigest().upper()
    )
    if released.get("ordered_particle_id_sha256") != screened_id_sha256:
        raise ValueError("fixed-pulse source-release identity differs")
    source = load_recorded_pre_pulse_checkpoint(state_path)
    if not set(source.particle_ids) <= set(released_ids):
        raise ValueError("fixed-pulse state IDs differ from the source-release cohort")
    if (
        not np.isclose(source.instrument_time_us, pulse_time_us, rtol=0.0, atol=1e-9)
        or checkpoint.get("count") != int(source.particle_ids.size)
        or census.get("pre_pulse_state") != int(source.particle_ids.size)
    ):
        raise ValueError("fixed-pulse checkpoint differs from summary")
    return ConnectorResidualSource(
        source.particle_ids,
        source.state,
        source.instrument_time_us,
        file_record(state_path, "required_evidence"),
        file_record(run_manifest_path, "required_evidence"),
        mother_count,
        screened_count,
        "integration_fixed_pulse",
        screened_id_sha256,
    )


def _time_series_identity(receipt_path: Path, schedule_path: Path) -> dict[str, Any]:
    receipt = _load_json(receipt_path)
    identities = receipt.get("identities")
    required = {
        "mother_particle_source_sha256",
        "ordered_particle_id_sha256",
        "source_profile_id",
        "layout_profile_id",
        "architecture_generation_id",
        "candidate_sha256",
        "time_integration_profile_id",
        "field_profile_id",
        "region_field_semantic_sha256",
        "frontend_grid_profile_id",
        "oatof_numerical_profile_id",
        "trajectory_quality_profile_id",
    }
    if not isinstance(identities, dict) or not set(identities).issuperset(required):
        raise ValueError("time-series receipt lacks C1 common-identity fields")
    schedule = _load_json(schedule_path)
    source_state_sha256 = schedule.get("source_state_sha256")
    if not isinstance(source_state_sha256, str) or not source_state_sha256:
        raise ValueError("resolved pulse schedule lacks source-state identity")
    return {
        **{key: identities[key] for key in sorted(required)},
        "resolved_source_state_sha256": source_state_sha256.upper(),
    }


def _time_series_equivalence(
    *,
    receipt_path: Path,
    schedule_path: Path,
    sample_index: int,
) -> dict[str, Any]:
    """Prove one pulse-disabled state is the state immediately before its resolved epoch."""

    receipt = _load_json(receipt_path)
    schedule = _load_json(schedule_path)
    if schedule.get("role") != "rf_oatof_resolved_single_flight_pulse_schedule":
        raise ValueError("mode-equivalence schedule role differs")
    if receipt.get("pulse_disabled") is not True:
        raise ValueError("mode-equivalence receipt is not pulse disabled")
    sample_times = receipt.get("sample_times_us")
    census = receipt.get("sample_census")
    grid = receipt.get("rf_time_grid")
    if (
        not isinstance(sample_times, list)
        or not isinstance(census, list)
        or not isinstance(grid, dict)
        or not 1 <= sample_index <= len(sample_times)
        or len(census) != len(sample_times)
    ):
        raise ValueError("mode-equivalence receipt lacks selected epoch data")
    selected = census[sample_index - 1]
    sample_time = sample_times[sample_index - 1]
    pulse_time = schedule.get("pulse_effective_time_us")
    values = (sample_time, selected.get("instrument_time_us"), grid.get("grid_origin_us"), pulse_time)
    if not all(isinstance(value, (int, float)) and np.isfinite(value) for value in values):
        raise ValueError("mode-equivalence epoch is not finite")
    if not all(np.isclose(float(value), float(pulse_time), rtol=0.0, atol=1e-9) for value in values[:-1]):
        raise ValueError("time-series selected state is not bound to the resolved pulse epoch")
    identities = receipt.get("identities")
    if not isinstance(identities, dict):
        raise ValueError("mode-equivalence receipt lacks frozen identities")
    if schedule.get("layout_profile_id") != identities.get("layout_profile_id"):
        raise ValueError("time-series layout differs from the resolved pulse schedule")
    if (
        schedule.get("source_state_sha256") is None
        or grid.get("frequency_hz") is None
        or grid.get("rf_steps_per_period") is None
    ):
        raise ValueError("mode-equivalence evidence lacks source or RF identity")
    return {
        "label": "PRE_PULSE_EQUIVALENT",
        "protocol": _TIME_SERIES_EQUIVALENCE_PROTOCOL,
        "resolved_pulse_schedule": {"path": str(schedule_path.resolve()), "sha256": _sha256(schedule_path)},
        "pulse_effective_time_us": float(pulse_time),
        "selected_sample_index": sample_index,
        "rf": {
            "frequency_hz": float(grid["frequency_hz"]),
            "rf_steps_per_period": int(grid["rf_steps_per_period"]),
            "waveform": grid.get("waveform"),
        },
    }


@contextmanager
def hold_connector_source_records(
    state_record,
    evidence_record,
    *,
    checkpoint_kind,
    mother_count,
    screened_count,
    sample_index=None,
    summary_record=None,
):
    """Inspect explicit immutable old records without claiming a stopped writer."""
    records = [state_record, evidence_record] + ([] if summary_record is None else [summary_record])
    with guarded_input_records(records):
        if checkpoint_kind == "pulse_disabled_time_series":
            value = _decode_time_series_source(
                state_path=Path(state_record["path"]),
                receipt_path=Path(evidence_record["path"]),
                mother_count=mother_count,
                screened_count=screened_count,
                sample_index=sample_index,
            )
        elif checkpoint_kind == "integration_fixed_pulse" and summary_record is not None:
            value = _decode_fixed_source(
                state_path=Path(state_record["path"]),
                summary_path=Path(summary_record["path"]),
                run_manifest_path=Path(evidence_record["path"]),
                mother_count=mother_count,
                screened_count=screened_count,
            )
        else:
            raise ValueError("explicit recorded checkpoint mode/summary is required")
        yield dict(
            source=value, qualification="HISTORICAL_DATA_ONLY_UNAUTHENTICATED_WRITER", research_authorization=False
        )


def read_recorded_connector_source(source, arm):
    """Called only while the application's HistoricalRun manifest guard is held."""
    manifest_record = file_record(source.root / "run_manifest.json")
    mother = source.input("mother_particle_source")
    schedule = source.input("pulse_schedule")
    records = dict(mother=mother, schedule=schedule, manifest=manifest_record)
    if arm.checkpoint_kind == "pulse_disabled_time_series":
        summary, receipt, states = read_pre_pulse_members(source)
        receipt_record = source.output("results/pre_pulse_time_series_screening_receipt.json")
        summary_record = source.output("summary.json")
        value = _decode_time_series_source(
            state_path=Path(states["path"]),
            receipt_path=Path(receipt_record["path"]),
            mother_count=arm.mother_count,
            screened_count=arm.screened_count,
            sample_index=arm.sample_index,
        )
        proof = dict(
            identity=_time_series_identity(Path(receipt_record["path"]), Path(schedule["path"])),
            mode_equivalence=_time_series_equivalence(
                receipt_path=Path(receipt_record["path"]),
                schedule_path=Path(schedule["path"]),
                sample_index=arm.sample_index,
            ),
        )
        if proof["identity"]["mother_particle_source_sha256"].upper() != mother["sha256"].upper():
            raise ValueError("recorded time-series mother identity differs from held input")
    else:
        states = source.output("results/single_flight_particle_checkpoints.csv")
        summary_record = source.output("summary.json")
        value = _decode_fixed_source(
            state_path=Path(states["path"]),
            summary_path=Path(summary_record["path"]),
            run_manifest_path=source.root / "run_manifest.json",
            mother_count=arm.mother_count,
            screened_count=arm.screened_count,
        )
        # Original common identity must be proved by held actual members, not
        # bare hash labels in an unverified receipt.
        identity_records = {
            name: source.input(name)
            for name in (
                "mother_particle_source",
                "three_zone_t5_candidate",
                "resolved_source_contract",
                "resolved_region_field_contract",
                "resolved_single_flight_execution_profile",
            )
        }
        records.update(identity_records)
        proof = dict(identity={name: record["sha256"].upper() for name, record in identity_records.items()})
    import csv

    with Path(mother["path"]).open(encoding="utf-8-sig", newline="") as stream:
        ids = [int(row["particle_id"]) for row in csv.DictReader(stream)]
    if (
        len(ids) != arm.mother_count
        or len(set(ids)) != len(ids)
        or min(ids, default=0) < 1
        or not set(value.particle_ids) <= set(ids)
    ):
        raise ValueError("complete held mother cohort does not contain the observed pre-pulse source")
    connection = source.input("resolved_connection")
    records["connection"] = connection
    connection_data = _load_json(Path(connection["path"]))
    if (
        type(connection_data.get("schema_version")) is not int
        or connection_data["schema_version"] != 1
        or connection_data.get("role") != "resolved_connection_do_not_edit"
    ):
        raise ValueError("archived connection identity differs")
    actual_gap = connection_data.get("connector", {}).get("length_mm")
    if actual_gap != arm.gap_mm:
        raise ValueError("requested gap differs from the held connection")
    records.update(state=states, evidence=value.evidence_record, summary=summary_record)
    return dict(
        source=value,
        proof=proof,
        records=records,
        mother=mother,
        capability_ticket=dict(
            status="ARCHIVED_RECORDED_DIAGNOSTIC_ONLY",
            upstream_generation="NOT_VERIFIED",
            reason="RF ancestor generation is not independently held; no C1/C2_J3 or native qualification is granted.",
        ),
    )
