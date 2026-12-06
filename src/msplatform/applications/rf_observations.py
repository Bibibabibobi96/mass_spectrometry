"""Freeze RF exit clocks/inputs and admit recorded complete-cohort observations."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from msplatform.components.rf_multipole import event_table
from msplatform.components.rf_multipole.interface_geometry import mechanical_exit_observation_geometry
from msplatform.adapters.simion.rf_observations import project_exit_observation_plan
from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.file_identity import file_sha256
from msplatform.io.clock_authority import validate_clock_authority


def prepare_exit_observation_inputs(run: Path, resolved: Mapping[str, Any], *, design_profile_id: str, cell_z_mm: float) -> dict[str, Any]:
    """Freeze a standalone absolute clock and, for an open model, its real exit guard.

    Standalone multipole source birth_time_s and RF phases already use the
    zero-based instrument axis directly. Epoch zero is that protocol origin,
    not the first ion's birth and not a per-particle clock reset.
    """
    inputs = run/"inputs"
    def write(name: str, value: Any) -> Path:
        path = inputs/name
        if path.exists():
            raise ContractError(f"refuse to overwrite frozen multipole input: {name}")
        path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
        return path
    epoch = write("instrument_epoch.json", dict(instrument_time_us=0.))
    authority = dict(schema_version=1, role="canonical_clock_authority", clock_epoch_id="instrument_clock_epoch_v1",
        instrument_time_unit="us", canonical_time_basis="instrument_epoch_absolute_time",
        authority=dict(path="inputs/instrument_epoch.json", sha256=file_sha256(epoch), field="instrument_time_us"),
        solver_local_time_basis="elapsed_time_from_zero_us", adapter_materialization="instrument_time_us_equals_authority_epoch_plus_solver_elapsed_once",
        handoff_policy="preserve_instrument_time_us_and_clock_epoch_id", legacy_new_campaign_allowed=False)
    clock = write("clock_authority.json", authority)
    validate_clock_authority(clock, run)
    selected = mechanical_exit_observation_geometry(resolved, design_profile_id=design_profile_id, cell_z_mm=cell_z_mm)
    if selected is None:
        return dict(mechanical_exit_enabled=False)
    interface, facts = selected
    plan = project_exit_observation_plan(interface, facts)
    write("mechanical_exit_interface.json", interface)
    write("mechanical_exit_observation.json", plan)
    return dict(mechanical_exit_enabled=True, **plan)


def validate_exit_observations(
    state_path: Path, source_path: Path, plan: Mapping[str, Any], *,
    state_format: str | None = None, source_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate all original mothers using the selected release and observation format."""
    if state_format is not None:
        from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, read_states
        from msplatform.particle_release.rf_transport_source import read_bound_rf_transport_source

        if state_format != TRANSPORT_TABLE_FORMAT or state_path.suffix != ".parquet":
            raise ContractError("mechanical exit state requires the explicit RF transport Parquet format")
        if source_metadata is None:
            raise ContractError("mechanical exit state requires the bound RF release metadata")
        source = event_table.validate_mechanical_exit_sources(
            read_bound_rf_transport_source(source_path, source_metadata))
        return event_table.validate_mechanical_exit_rows(list(read_states(state_path)), source, plan)
    if state_path.suffix != ".csv" or source_path.suffix != ".csv":
        raise ContractError("recorded mechanical legacy state/source requires exact CSV assets")
    with source_path.open(encoding="utf-8-sig", newline="") as handle:
        source_rows = list(csv.DictReader(handle))
    source = event_table.validate_mechanical_exit_sources(source_rows)
    with state_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != event_table.PARTICLE_STATE_COLUMNS:
            raise ContractError("mechanical exit state columns differ from the frozen canonical projection")
        rows = list(reader)
    return event_table.validate_mechanical_exit_rows(rows, source, plan)
