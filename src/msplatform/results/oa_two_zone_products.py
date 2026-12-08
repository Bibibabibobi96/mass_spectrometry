"""Read evidence for the independent OA two-zone calculations.

Each named product has its own member and outcome contract. The original
100-particle cohort, Q8 and saved solution tags identify those OA operations.
SolidWorks revision 30 identifies the supported exporter. Such constraints
apply to these products; the enclosing run manifest does not impose them.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.manifest_records import validate_file_record



def assess_functional_transport(
    summary: Mapping[str, Any], *, particle_count: int,
    expected_particle_count: int, expected_trajectory_quality: int,
    source_sha256: str, particle_sha256: str,
    reference_source_sha256: str | None = None,
) -> dict[str, Any]:
    """Require the declared full cohort, sampling method and exact source identities.

    This checks a finite functional transport observation. It establishes neither
    particle-level cross-solver agreement nor instrument performance qualification.
    Caller-selected counts/quality retain their scientific scope; no resampling,
    filtering or inferred missing-particle recovery occurs here.
    """
    if (type(expected_particle_count) is not int or expected_particle_count <= 0
            or type(expected_trajectory_quality) is not int or expected_trajectory_quality <= 0):
        raise ValueError("functional acceptance requires explicit positive count and trajectory quality")
    if reference_source_sha256 is not None and reference_source_sha256.upper() != source_sha256.upper():
        raise RuntimeError("OA transport particle tables differ")
    identities = (source_sha256, particle_sha256)
    if any(len(value) != 64 or any(c not in "0123456789ABCDEF" for c in value.upper()) for value in identities):
        raise ValueError("functional acceptance requires SHA-256 source and particle identities")
    # Version 1 is frozen CSV evidence; current writers publish only the typed table.
    particle_member = "particle_table" if summary.get("schema_version") == 2 else "particle_csv"
    if summary.get("schema_version", 1) not in (1, 2):
        raise RuntimeError("OA transport evidence version is unsupported")
    if particle_member == "particle_table" and "particle_csv" in summary:
        raise RuntimeError("OA transport evidence has duplicate particle payloads")
    counts = (particle_count, summary.get("expected_particle_count"),
              *(summary.get(key) for key in ("emitted", "crossed", "hit")))
    if (summary.get("status") != "success"
            or any(type(value) is not int or value != expected_particle_count for value in counts)
            or type(summary.get("trajectory_quality")) is not int
            or summary.get("trajectory_quality") != expected_trajectory_quality
            or str(summary.get("ion", {}).get("sha256", "")).upper() != source_sha256.upper()
            or str(summary.get(particle_member, {}).get("sha256", "")).upper() != particle_sha256.upper()):
        raise RuntimeError("OA transport evidence is incomplete or changed")
    return {"status": "success", "source_sha256": source_sha256,
            **({"shared_particle_table_sha256": source_sha256} if reference_source_sha256 is not None else {}),
            "simion_transport_particles": expected_particle_count,
            "simion_transport_evidence_only": True,
            "comsol_simion_particle_level_comparison": "not_run"}


@dataclass(frozen=True)
class TransportAcceptanceRequest:
    """Existing product references and explicit finite acceptance criteria."""

    transport_summary: Path
    source: Path
    particles: Path
    expected_particle_count: int
    expected_trajectory_quality: int
    reference_source: Path | None = None


def assess_transport_files(request: TransportAcceptanceRequest) -> dict[str, Any]:
    """Inspect without solver launch, product mutation or artifact publication."""
    from msplatform.contracts.machine_contracts import load_json
    from msplatform.io.file_identity import file_sha256

    source = Path(request.source)
    reference = Path(request.reference_source) if request.reference_source is not None else None
    source_bytes = source.read_bytes()
    particle_count = sum(1 for line in source_bytes.decode("utf-8").splitlines() if line.strip())
    return assess_functional_transport(
        load_json(Path(request.transport_summary)), particle_count=particle_count,
        expected_particle_count=request.expected_particle_count,
        expected_trajectory_quality=request.expected_trajectory_quality,
        source_sha256=sha256(source_bytes).hexdigest().upper(),
        particle_sha256=file_sha256(Path(request.particles)),
        reference_source_sha256=file_sha256(reference) if reference is not None else None)


def validate_two_zone_saved_model(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    fixed = {"field_solver": "comsol", "particle_tracer": "comsol", "accelerator_variant": "two_zone",
             "particle_count": 100, "solution_tag": "sol2", "dataset_tag": "pdset1",
             "native_particle_solve_count": 1, "scientific_qualification": "not_granted"}
    phases = {"export_status": {"detector_events", "analysis_request"},
              "analysis_status": {"analysis_receipt"}, "sync_status": {"sync_report"}}
    if (set(metadata) != {*fixed, *phases, "model_save_state"}
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in fixed.items())
            or metadata["model_save_state"] not in ("raw_complete", "gui_update_complete")):
        raise ValueError("two-zone saved model metadata differs")
    outcomes = tuple(metadata[phase] for phase in phases)
    allowed = {"success": (("complete", "complete", "complete"),),
               "failed": (("failed", "not_run", "not_run"), ("complete", "failed", "not_run"),
                          ("complete", "complete", "failed"))}
    if (outcomes not in allowed.get(execution_status, ())
            or execution_status == "success" and metadata["model_save_state"] != "gui_update_complete"):
        raise ValueError("two-zone saved model stage outcomes differ from terminal execution")
    expected_data = {"model", "saved_context", "resolved_contract", "source", "source_validation",
                     "analysis_contract", "build_report", "build_completion"}
    for phase, members in phases.items():
        if metadata[phase] == "complete":
            expected_data.update(members)
    if set(product["data"]) != expected_data:
        raise ValueError("two-zone saved model evidence differs from its stage outcomes")
    if metadata["export_status"] == "complete":
        from pathlib import Path
        events = validate_file_record(product["data"]["detector_events"], "two-zone detector cohort")
        request = validate_file_record(product["data"]["analysis_request"], "two-zone detector handoff")
        if Path(events["path"]).suffix != ".parquet" or Path(request["path"]).suffix != ".json":
            raise ValueError("two-zone saved model requires canonical typed detector evidence")


def validate_two_zone_simion_evaluation(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    expected = {"particle_tracer": "simion", "accelerator_variant": "two_zone", "particle_count": 100,
                "trajectory_quality": 8, "scientific_qualification": "not_granted",
                "execution_scope": "functional_transport"}
    if (execution_status != "success" or set(metadata) != set(expected)
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in expected.items())
            or set(product["data"]) != {"source", "source_validation", "resolved_contract", "baseline",
                                        "template_iob", "template_con", "template_registration", "component_pa_plan",
                                        "implementation", "native_iob", "native_runtime_receipt", "runtime_structure_report",
                                        "build_summary", "build_completion", "flight_completion", "particles", "diagnostics",
                                        "transport_summary"}):
        raise ValueError("two-zone SIMION evaluation requires its completed functional evidence")


def validate_saved_model_cad(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    expected = {"cad_system": "SolidWorks", "cad_major_revision": 30, "native_field_solve_count": 0,
                "native_particle_solve_count": 0, "native_reopen_status": "not_verified",
                "scientific_qualification": "not_granted"}
    if (execution_status != "success" or set(metadata) != {*expected, "component_count", "source_model_reference"}
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in expected.items())):
        raise ValueError("saved-model CAD export metadata differs")
    count = metadata["component_count"]
    base = {"source_model", "source_context", "report", "cad_report", "assembly", "step", "component_manifest"}
    if type(count) is not int or count <= 0 or len(product["data"]) != len(base) + 2 * count:
        raise ValueError("saved-model CAD component count differs from the published members")
    members = {f"{stem}_{index:04d}" for index in range(1, count + 1) for stem in ("part", "part_step")}
    if set(product["data"]) != base | members:
        raise ValueError("saved-model CAD native and STEP members differ")
    source = metadata["source_model_reference"]
    if (not isinstance(source, dict) or set(source) != {"manifest", "product_id"}
            or source["product_id"] != "saved_model"):
        raise ValueError("saved-model CAD requires its exact source product reference")
    validate_file_record(source["manifest"], "saved-model CAD source manifest")


# The detector-census column order and units are preserved from the canonical
# detector adapter; this product requires the complete finite N100 observation.
def transport_particles_schema():
    import pyarrow as pa
    import json
    from msplatform.analysis.detector_census import PARTICLE_COLUMNS

    strings = {"Mode", "Distribution", "ObservationStatus"}
    names = [*PARTICLE_COLUMNS, "ObservationStatus"]
    units = {name: "mm" if name.endswith("Mm") else "us" if name.endswith("Us")
             else "eV" if name == "EnergyEv" else "u" if name == "MassAmu" else "1" for name in names}
    return pa.schema([pa.field(name, pa.string() if name in strings else pa.bool_() if name == "Hit"
                     else pa.int64() if name == "Ion" else pa.float64(), nullable=False) for name in names],
        metadata={b"msplatform": json.dumps(dict(schema_version=1, role="oa_two_zone_transport_particles",
            units=units, time_reference="particle_birth", instrument_time_reference="source_instrument_clock",
            sample_unit="original_source_particle_id"), sort_keys=True).encode()})


def _validate_transport_particles(table):
    import math
    if not table.schema.equals(transport_particles_schema(), check_metadata=True):
        raise ValueError("OA two-zone particle schema differs")
    rows = table.to_pylist()
    if len(rows) != 100 or [row["Ion"] for row in rows] != list(range(1, 101)):
        raise ValueError("OA two-zone transport requires the complete ordered N100 cohort")
    for row in rows:
        if (row["Mode"] != "functional_transport_n100" or row["Distribution"] != "fixedN100"
                or row["ObservationStatus"] != "recorded_crossing" or row["Hit"] is not True
                or any(value is None for value in row.values())
                or any(not math.isfinite(value) for value in row.values() if isinstance(value, float))):
            raise ValueError("OA two-zone transport particle observation differs")


def write_transport_particles(path, frame):
    """Write the sole typed finite-cohort payload without a CSV mirror."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from msplatform.io.manifest_records import file_record

    schema = transport_particles_schema()
    if list(frame.columns) != schema.names:
        raise ValueError("OA two-zone particle columns differ")
    table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False, safe=True).replace_schema_metadata(schema.metadata)
    _validate_transport_particles(table)
    with path.open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(path.resolve(), "required_evidence"), format="oa_two_zone_transport_parquet_v1", rows=100)


@contextmanager
def open_transport_particles(summary_record, *, batch_size=4096):
    """Cold-read all identities/scientific rows before exposing export batches."""
    from pathlib import Path
    import pyarrow.parquet as pq
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import guarded_input_records

    validate_file_record(summary_record, "OA transport summary")
    with guarded_input_records([summary_record]):
        summary = load_json_object(Path(summary_record["path"]))
        if (summary.get("schema_version") != 2 or summary.get("role") != "oa_tof_simion_n100_transport_summary"
                or "particle_csv" in summary):
            raise ValueError("unsupported current OA transport summary")
        records = [summary[name] for name in ("ion", "resolved_contract", "iob", "diagnostics", "particle_table")]
        for record in records:
            validate_file_record(record, "OA transport evidence")
        particle = summary["particle_table"]
        if (particle.get("format") != "oa_two_zone_transport_parquet_v1" or particle.get("rows") != 100
                or Path(particle["path"]).resolve().parent != Path(summary_record["path"]).resolve().parent):
            raise ValueError("OA transport particle declaration differs")
        with guarded_input_records(records):
            table = pq.read_table(particle["path"])
            _validate_transport_particles(table)
            diagnostics = load_json_object(Path(summary["diagnostics"]["path"]))
            if any(diagnostics.get(name) != 100 for name in ("Emitted", "Crossed", "Hit")):
                raise ValueError("OA transport diagnostic census differs")
            contract = load_json_object(Path(summary["resolved_contract"]["path"]))
            radius = contract["simion_detector_marker"]["active_radius_mm"]
            if summary.get("detector_radius_mm") != radius or any(value > radius for value in table["RadiusMm"].to_pylist()):
                raise ValueError("OA transport detector selection differs")
            source = Path(summary["ion"]["path"]).read_text(encoding="utf8")
            assess_functional_transport(summary, particle_count=sum(bool(line.strip()) for line in source.splitlines()),
                expected_particle_count=100, expected_trajectory_quality=8,
                source_sha256=summary["ion"]["sha256"], particle_sha256=particle["sha256"])
            yield table.schema, table.to_batches(max_chunksize=batch_size)
