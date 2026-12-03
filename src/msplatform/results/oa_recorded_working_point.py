"""Decode only held archived full-flight observations and exact control facts."""

import json
from pathlib import Path
import numpy as np
import pandas as pd
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.analysis.oa_working_point import detector_hits

PROJECT = "rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer"
MODE = "rf_to_oatof_simion_single_flight"


def _json(record):
    value = json.loads(Path(record["path"]).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("recorded working-point JSON must be an object")
    return value


def read_working_point_members(source, *, mother_count, connector_gap_mm):
    records={}
    for name in ('mother_particle_source','initial_global_state','resolved_source_contract',
                 'pulse_schedule','resolved_connection','resolved_single_flight_execution_profile'):
        try:records[name]=source.input(name)
        except ValueError as error:
            raise ValueError(f'working-point source {source.root.name} input {name}: {error}') from error
    records["summary"] = source.output("summary.json")
    records["checkpoints"] = source.output("results/single_flight_particle_checkpoints.csv")
    summary = _json(records["summary"])
    if (
        type(summary.get("schema_version")) is not int
        or summary["schema_version"] != 3
        or summary.get("role") != "rf_oatof_simion_single_flight_summary"
        or summary.get("status") != "success"
    ):
        raise ValueError("recorded working-point summary is not a successful schema3 full flight")
    mother = pd.read_csv(records["mother_particle_source"]["path"])
    if not {"particle_id", "mass_amu", "charge_state"} <= set(mother):
        raise ValueError("complete mother species and IDs required")
    ids = mother["particle_id"].to_numpy()
    if (
        len(ids) != mother_count
        or not np.isfinite(ids).all()
        or (ids <= 0).any()
        or not np.equal(ids, np.floor(ids)).all()
        or len(set(ids)) != len(ids)
        or not np.equal(mother["mass_amu"], 100.0).all()
        or not np.equal(mother["charge_state"], 1).all()
    ):
        raise ValueError("original complete 100 Th singly charged mother cohort differs")
    pulse = _json(records["pulse_schedule"])
    connection = _json(records["resolved_connection"])
    contract = _json(records["resolved_source_contract"])
    for value, version, role in (
        (pulse, 1, "rf_oatof_resolved_single_flight_pulse_schedule"),
        (connection, 1, "resolved_connection_do_not_edit"),
        (contract, 2, "rf_multipole_oatof_source_contract"),
    ):
        if (
            type(value.get("schema_version")) is not int
            or value["schema_version"] != version
            or value.get("role") != role
        ):
            raise ValueError("archived working-point control identity differs")
    if connection.get("connector", {}).get("length_mm") != connector_gap_mm:
        raise ValueError("requested connector gap differs from the sealed connection")
    if pulse.get("pulse_effective_time_us") != summary.get("pulse_effective_time_us"):
        raise ValueError("summary and sealed pulse epoch differ")
    selected = pulse.get("selected_particle_ids")
    if (
        not isinstance(selected, list)
        or any(type(i) is not int or i < 1 for i in selected)
        or len(set(selected)) != len(selected)
        or not set(selected) <= set(ids)
    ):
        raise ValueError("pulse source cohort is not a unique subset of the full mother")
    census = summary.get("census", {})
    names = ("launched", "accelerator_grid1_forward", "local_accelerator_exit", "detector_crossing")
    counts = [census.get(key) for key in names]
    if (
        any(type(i) is not int or i < 0 for i in counts)
        or counts[0] != len(selected)
        or counts != sorted(counts, reverse=True)
        or counts[0] > mother_count
    ):
        raise ValueError("full-mother loss census is inconsistent")
    table = pd.read_csv(records["checkpoints"]["path"])
    hits = detector_hits(summary, table)
    if len(hits) != counts[-1] or not set(hits["particle_id"]) <= set(selected):
        raise ValueError("detector observation differs from the sealed pulse cohort/census")
    branch = contract.get("source_branches", {}).get("simion", {}).get("source", {})
    if not isinstance(branch, dict) or not all(
        isinstance(branch.get(key), dict) and isinstance(branch[key].get("sha256"), str)
        for key in ("manifest", "state")
    ):
        raise ValueError("archived upstream source references are missing")
    pulse_fields = (
        "policy",
        "rf_period_us",
        "pulse_base_time_us",
        "pulse_offset_us",
        "pulse_effective_time_us",
        "pulse_width_us",
        "source_state_sha256",
        "selected_particle_ids",
    )
    if any(key not in pulse for key in pulse_fields):
        raise ValueError("sealed pulse controls are incomplete")
    shared = dict(
        mother_sha256=records["mother_particle_source"]["sha256"],
        initial_sha256=records["initial_global_state"]["sha256"],
        numerical_sha256=records["resolved_single_flight_execution_profile"]["sha256"],
        pulse_sha256=canonical_json_sha256({key: pulse[key] for key in pulse_fields}),
        source_manifest_sha256=branch["manifest"]["sha256"],
        source_state_sha256=branch["state"]["sha256"],
        connector=connection["connector"],
    )
    return dict(
        run_id=source.root.name,
        summary=summary,
        table=table,
        records=records,
        shared=shared,
        ancestor_references={key: branch[key] for key in ("manifest", "state")},
        capability_ticket=dict(
            status="ARCHIVED_RECORDED_DIAGNOSTIC_ONLY",
            upstream_generation="NOT_VERIFIED",
            reason="Referenced RF ancestor generation is not independently held by this two-arm observation reader. No native qualification or research-stage authorization.",
        ),
    )
