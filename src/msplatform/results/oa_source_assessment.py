"""Typed source diagnostics and strictly data-only original receipt decoding."""

from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.file_identity import file_sha256 as _sha256
from msplatform.io.manifest_records import guarded_input_records, file_record
from msplatform.results.oa_pre_pulse_source import load_frozen_pre_pulse_source

from msplatform.contracts.particle_events import POSITION_MM_VELOCITY_M_PER_S_FIELDS as STATE_NAMES
STATE_UNITS = ("mm", "mm", "mm", "m/s", "m/s", "m/s")
ROLES = ("development", "validation", "optimization", "locked_test")
_SCHEMAS = {
    "state": pa.schema(
        [
            pa.field("particle_id", pa.int64(), nullable=False),
            pa.field("cohort_role", pa.string(), nullable=False),
            *[pa.field(name, pa.float64(), nullable=False) for name in STATE_NAMES],
            pa.field("pulse_eligibility", pa.bool_(), nullable=False),
        ]
    ),
    "model": pa.schema(
        [
            pa.field("state_index", pa.int64(), nullable=False),
            pa.field("state_name", pa.string(), nullable=False),
            pa.field("residual_rms", pa.float64(), nullable=False),
        ]
    ),
    "covariance": pa.schema(
        [
            pa.field("lower_condition", pa.float64(), nullable=False),
            pa.field("upper_condition", pa.float64(), nullable=False),
            pa.field("sample_count", pa.int64(), nullable=False),
            pa.field("covariance", pa.list_(pa.float64(), 36), nullable=False),
        ]
    ),
    "modes": pa.schema(
        [
            pa.field("mode_index", pa.int64(), nullable=False),
            pa.field("variance", pa.float64(), nullable=False),
            pa.field("bootstrap_alignment_lower_95", pa.float64(), nullable=False),
        ]
    ),
}


def write_source_products(directory, source, roles, details):
    rows = {
        "state": [
            dict(
                particle_id=int(pid),
                cohort_role=str(role),
                pulse_eligibility=bool(eligible),
                **{name: float(value) for name, value in zip(STATE_NAMES, state, strict=True)},
            )
            for pid, role, eligible, state in zip(
                source.particle_ids, roles, source.pulse_eligibility, source.state, strict=True
            )
        ],
        "model": [
            dict(state_index=i, state_name=name, residual_rms=details["selected_model"]["residual_rms"][i])
            for i, name in enumerate(STATE_NAMES)
        ],
        "covariance": [
            dict(
                lower_condition=item["lower_condition"],
                upper_condition=item["upper_condition"],
                sample_count=item["sample_count"],
                covariance=np.asarray(item["covariance"]).reshape(36).tolist(),
            )
            for item in details["covariance_bins"]
        ],
        "modes": [
            dict(
                mode_index=i,
                variance=value,
                bootstrap_alignment_lower_95=details["residual_modes"]["bootstrap_alignment_lower_95"][i],
            )
            for i, value in enumerate(details["residual_modes"]["variance"])
        ],
    }
    refs = {}
    for key, values in rows.items():
        metadata = dict(
            schema_version=1,
            kind="oa_source_assessment_" + key,
            state_basis=list(STATE_NAMES),
            state_basis_units=list(STATE_UNITS),
            recorded_instrument_time_us=source.instrument_time_us,
            frame_qualification="recorded_axes_only",
            clock_qualification="recorded_common_time_not_new_birth",
            evidence_tier="DEVELOPMENT_ONLY",
        )
        table = pa.Table.from_pylist(
            values, schema=_SCHEMAS[key].with_metadata({b"msplatform": json.dumps(metadata, sort_keys=True).encode()})
        )
        path = directory / ("source_" + key + ".parquet")
        pq.write_table(table, path)
        refs[key] = dict(
            file_record(path, recorded_path=Path(path.name)),
            schema_version=1,
            kind=metadata["kind"],
            rows=table.num_rows,
        )
    return refs


def read_source_product(directory, reference, *, kind):
    if (
        kind not in _SCHEMAS
        or reference.get("kind") != "oa_source_assessment_" + kind
        or type(reference.get("schema_version")) is not int
        or reference["schema_version"] != 1
        or reference.get("path") != "source_" + kind + ".parquet"
        or type(reference.get("rows")) is not int
    ):
        raise ValueError("source diagnostic typed product identity differs")
    with guarded_input_records((dict(reference, path=str(directory / reference["path"])),)):
        table = pq.read_table(directory / reference["path"])
        metadata = json.loads((table.schema.metadata or {}).get(b"msplatform", b"{}"))
        if (
            not table.schema.equals(_SCHEMAS[kind], check_metadata=False)
            or table.num_rows != reference["rows"]
            or metadata.get("schema_version") != 1
            or metadata.get("kind") != reference["kind"]
            or metadata.get("state_basis") != list(STATE_NAMES)
            or metadata.get("state_basis_units") != list(STATE_UNITS)
            or metadata.get("evidence_tier") != "DEVELOPMENT_ONLY"
            or metadata.get("clock_qualification") != "recorded_common_time_not_new_birth"
            or metadata.get("frame_qualification") != "recorded_axes_only"
        ):
            raise ValueError("source diagnostic schema, units or qualification differs")
        if kind == "state":
            ids = table["particle_id"].to_numpy()
            roles = table["cohort_role"].to_pylist()
            if not len(ids) or (ids <= 0).any() or len(set(ids)) != len(ids) or not set(roles) <= set(ROLES):
                raise ValueError("source diagnostic ID/cohort contract differs")
        if any(column.null_count for column in table.columns):
            raise ValueError("source diagnostic has missing values")
        for field in table.schema:
            if pa.types.is_floating(field.type) and not np.isfinite(table[field.name].to_numpy()).all():
                raise ValueError("source diagnostic has non-finite values")
        if kind == "model" and (
            table.num_rows != 6
            or table["state_index"].to_pylist() != list(range(6))
            or table["state_name"].to_pylist() != list(STATE_NAMES)
        ):
            raise ValueError("source model basis differs")
        if kind == "modes" and (table.num_rows != 6 or table["mode_index"].to_pylist() != list(range(6))):
            raise ValueError("source residual mode basis differs")
        if kind == "covariance" and (
            not table.num_rows
            or any(
                row["sample_count"] < 1
                or not np.isfinite(row["covariance"]).all()
                or row["lower_condition"] > row["upper_condition"]
                for row in table.to_pylist()
            )
        ):
            raise ValueError("source covariance bins differ")
        return table


_SELECTION_SCHEMA = pa.schema([
    pa.field("alternative_id", pa.string(), nullable=False),
    pa.field("time_gradient_us_per_state", pa.list_(pa.float64(), 6), nullable=False),
    pa.field("unweighted_score", pa.float64(), nullable=False),
    pa.field("source_whitened_score", pa.float64(), nullable=False),
])


def write_field_selection_rows(directory, rows):
    metadata = dict(schema_version=1, kind="oa_field_selection_scores", state_basis=list(STATE_NAMES),
                    state_basis_units=list(STATE_UNITS), gradient_time_unit="us", score_time_unit="us2",
                    evidence_tier="DEVELOPMENT_ONLY", research_authorization=False)
    table = pa.Table.from_pylist(rows, schema=_SELECTION_SCHEMA.with_metadata(
        {b"msplatform": json.dumps(metadata, sort_keys=True).encode()}))
    path = directory / "field_selection_scores.parquet"
    pq.write_table(table, path)
    reference = dict(file_record(path, recorded_path=Path(path.name)), schema_version=1,
                     kind=metadata["kind"], rows=table.num_rows)
    read_field_selection_rows(directory, reference)
    return reference


def read_field_selection_rows(directory, reference):
    if (reference.get("kind") != "oa_field_selection_scores" or reference.get("path") != "field_selection_scores.parquet"
            or type(reference.get("schema_version")) is not int or reference["schema_version"] != 1
            or type(reference.get("rows")) is not int or reference["rows"] < 2):
        raise ValueError("field selection product identity differs")
    with guarded_input_records((dict(reference, path=str(directory / reference["path"])),)):
        table = pq.read_table(directory / reference["path"])
        metadata = json.loads((table.schema.metadata or {}).get(b"msplatform", b"{}"))
        if (not table.schema.equals(_SELECTION_SCHEMA, check_metadata=False) or table.num_rows != reference["rows"]
                or metadata != dict(schema_version=1, kind="oa_field_selection_scores", state_basis=list(STATE_NAMES),
                                    state_basis_units=list(STATE_UNITS), gradient_time_unit="us", score_time_unit="us2",
                                    evidence_tier="DEVELOPMENT_ONLY", research_authorization=False)
                or any(column.null_count for column in table.columns)):
            raise ValueError("field selection schema, units or qualification differs")
        rows = table.to_pylist()
        ids = [row["alternative_id"] for row in rows]
        if (len(set(ids)) != len(ids) or any(not name.strip() for name in ids)
                or any(not np.isfinite(row["time_gradient_us_per_state"]).all()
                       or not np.isfinite([row["unweighted_score"], row["source_whitened_score"]]).all() for row in rows)):
            raise ValueError("field selection IDs or finite scores differ")
        return table


def write_axial_rows(directory, rows):
    # The original evaluator has variable two/three-control matrices and complete
    # locked time vectors. Arrow nested structs/lists preserve those arrays once.
    table = pa.Table.from_pylist(rows)
    metadata = dict(
        schema_version=1,
        kind="oa_axial_focusability_rows",
        claim_scope="ideal_axial_only_no_research_authorization",
        locked_time_unit="us",
        locked_variance_unit="us2",
        source_velocity_unit="m/s",
    )
    table = table.replace_schema_metadata({b"msplatform": json.dumps(metadata, sort_keys=True).encode()})
    path = directory / "axial_focusability_rows.parquet"
    pq.write_table(table, path)
    return dict(
        file_record(path, recorded_path=Path(path.name)), schema_version=1, kind=metadata["kind"], rows=table.num_rows
    )


def read_axial_rows(directory, reference):
    if (
        reference.get("kind") != "oa_axial_focusability_rows"
        or reference.get("path") != "axial_focusability_rows.parquet"
        or type(reference.get("schema_version")) is not int
        or reference["schema_version"] != 1
        or type(reference.get("rows")) is not int
        or reference["rows"] != 4
    ):
        raise ValueError("axial rows identity differs")
    with guarded_input_records((dict(reference, path=str(directory / reference["path"])),)):
        table = pq.read_table(directory / reference["path"])
        metadata = json.loads(table.schema.metadata[b"msplatform"])
        if (
            metadata.get("kind") != reference["kind"]
            or metadata.get("schema_version") != 1
            or table.num_rows != reference["rows"]
            or metadata.get("claim_scope") != "ideal_axial_only_no_research_authorization"
            or metadata.get("locked_time_unit") != "us"
            or metadata.get("locked_variance_unit") != "us2"
            or metadata.get("source_velocity_unit") != "m/s"
        ):
            raise ValueError("axial rows schema or scope differs")
        rows = table.to_pylist()
        source_ids = {row["source_id"] for row in rows}
        if len(source_ids) != 2 or {(row["source_id"], row["architecture"]) for row in rows} != {
            (source, arm) for source in source_ids for arm in ("two_zone", "three_zone")
        }:
            raise ValueError("axial source/structure census differs")
        for row in rows:
            count = row["locked_test_count"]
            if type(count) is not int or count < 1 or set(row["directions"]) != {"improve", "zero", "worsen"}:
                raise ValueError("axial locked cohort differs")
            for direction in row["directions"].values():
                for name in ("locked_exact_conditional_residual_us", "locked_exact_total_time_us"):
                    values = direction[name]
                    # Original three-zone bootstrap consumes/removes these
                    # vectors; two-zone rows retain them. Preserve that valence.
                    if row["architecture"] == "three_zone":
                        if values is not None:
                            raise ValueError("three-zone consumed vector must remain absent")
                        continue
                    if values is None or len(values) != count or not np.isfinite(values).all():
                        raise ValueError("axial locked time arrays differ")
        return table


@contextmanager
def hold_historical_receipt_facts(
    receipt_record,
    state_record,
    *,
    kind,
    mother_count,
    sample_index=None,
    screened_count=None,
    evidence_tier="DEVELOPMENT_ONLY",
):
    """Inspect only the original receipt census, without parsing or promoting states."""
    with guarded_input_records((receipt_record, state_record)):
        receipt = Path(receipt_record["path"])
        state = Path(state_record["path"])
        if kind == "time_series":
            facts = _verify_time_series_receipt(
                receipt,
                state,
                sample_index=sample_index,
                mother_count=mother_count,
                screened_count=mother_count if screened_count is None else screened_count,
            )
        elif kind == "restart":
            facts = _verify_restart_receipt(receipt, state, mother_count=mother_count, evidence_tier=evidence_tier)
        else:
            raise ValueError("unknown archived source receipt kind")
        yield dict(
            original_receipt_facts=facts,
            qualification="HISTORICAL_DATA_ONLY_UNAUTHENTICATED_WRITER",
            prospective_authority=False,
        )


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("source receipt must be a JSON object")
    return value


def _verify_time_series_receipt(
    receipt_path: Path,
    state_path: Path,
    *,
    sample_index: int,
    mother_count: int,
    screened_count: int,
) -> dict[str, Any]:
    receipt = _json(receipt_path)
    if receipt.get("role") != "rf_oatof_pre_pulse_time_series_screening_receipt":
        raise ValueError("source receipt role is not a governed pre-pulse time-series receipt")
    if receipt.get("status") != "success" or receipt.get("pulse_disabled") is not True:
        raise ValueError("source receipt is not a successful pulse-disabled screening")
    if screened_count < 1 or screened_count > mother_count or receipt.get("particle_count") != screened_count:
        raise ValueError("source receipt screened-population count differs")
    states = receipt.get("outputs", {}).get("states", {})
    if states.get("sha256") != _sha256(state_path):
        raise ValueError("source receipt state-table SHA-256 differs")
    census = receipt.get("sample_census")
    if not isinstance(census, list) or not (1 <= sample_index <= len(census)):
        raise ValueError("source receipt lacks the requested anchor sample")
    selected = census[sample_index - 1]
    if selected.get("sample_index") != sample_index:
        raise ValueError("source receipt sample index differs")
    alive = selected.get("alive_count")
    missing = selected.get("missing_count")
    if not isinstance(alive, int) or not isinstance(missing, int) or alive + missing != screened_count:
        raise ValueError("source receipt anchor census does not preserve screened population")
    return {"anchor_census": selected, "receipt_sha256": _sha256(receipt_path)}


def _verify_restart_receipt(
    receipt_path: Path,
    state_path: Path,
    *,
    mother_count: int,
    evidence_tier: str,
) -> dict[str, Any]:
    """Bind an event-less canonical restart CSV to its detector-blind producer."""

    receipt = _json(receipt_path)
    if (
        receipt.get("role") != "rf_oatof_manifest_bound_time_series_restart_materialization_receipt"
        or receipt.get("status") != "PASS"
    ):
        raise ValueError("restart receipt is not a passed manifest-bound materialization")
    selection = receipt.get("selection")
    target = receipt.get("pulse_target_state")
    reuse_scope = receipt.get("reuse_scope")
    if not isinstance(selection, dict) or not isinstance(target, dict) or not isinstance(reuse_scope, dict):
        raise ValueError("restart receipt lacks selection, target state, or reuse scope")
    if (
        selection.get("selection_uses_detector_outcome") is not False
        or selection.get("detector_results_used") is not False
        or selection.get("pulse_disabled") is not True
        or selection.get("producer_population_denominator_count") != mother_count
        or selection.get("producer_execution_population_count") != mother_count
    ):
        raise ValueError("restart receipt is not a detector-blind complete-mother source")
    if (
        target.get("sha256") != _sha256(state_path)
        or target.get("particle_count") != selection.get("producer_particle_count")
        or target.get("source_state_epoch") != "pulse_effective_time"
        or target.get("clock_basis") != "canonical_instrument_time_us"
        or reuse_scope.get("qualification") != evidence_tier
    ):
        raise ValueError("restart receipt state identity or evidence tier differs")
    return {
        "receipt_sha256": _sha256(receipt_path),
        "pulse_effective_time_us": target.get("pulse_effective_time_us"),
        "producer_particle_count": selection.get("producer_particle_count"),
    }


@contextmanager
def hold_historical_source_receipt(
    receipt_record,
    state_record,
    *,
    kind,
    mother_count,
    sample_index=None,
    screened_count=None,
    evidence_tier="DEVELOPMENT_ONLY",
):
    """Interpret original receipt bytes, without claiming an authenticated writer.

    This is archive-data inspection only. It never grants prospectivity, turns
    an old receipt into a current author or prepares a native operation.
    """
    with hold_historical_receipt_facts(
        receipt_record,
        state_record,
        kind=kind,
        mother_count=mother_count,
        sample_index=sample_index,
        screened_count=screened_count,
        evidence_tier=evidence_tier,
    ) as recorded:
        state = Path(state_record["path"])
        facts = recorded["original_receipt_facts"]
        source = load_frozen_pre_pulse_source(state, time_series_sample_index=sample_index)
        if source.particle_ids.size > mother_count:
            raise ValueError("observed archived state exceeds original mother cohort")
        if kind == "restart":
            target = facts.get("pulse_effective_time_us")
            if (
                not isinstance(target, (int, float))
                or not np.isfinite(target)
                or abs(source.instrument_time_us - target) > 1e-12
            ):
                raise ValueError("archived restart clock differs from its actual state epoch")
        yield dict(
            original_receipt_facts=facts,
            source=source,
            source_record=state_record,
            qualification="HISTORICAL_DATA_ONLY_UNAUTHENTICATED_WRITER",
            prospective_authority=False,
        )
