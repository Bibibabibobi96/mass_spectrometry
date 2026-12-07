"""Typed tables for recorded distance observations, retaining original source text."""
from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.results.ip_prism_recorded_focus import FIELDS as FOCUS_FIELDS, _publish_recorded_prism_table, _type
from msplatform.io.manifest_records import (
    bound_store_run_member, file_record, guarded_input_records, owned_portable_file,
    require_completed_terminal_publication, validate_file_record,
)
from msplatform.io.strict_json import load_json_object

FORMAT = "ip_prism_distance_observations_parquet_v1"
SOURCE_ROLE = "ip_prism_distance_admitted_source"
BINDING_PATH = "inputs/source_binding.json"
PRODUCER_PATH = "inputs/source_manifest.json"
_RECORDED_INPUT = "inputs/recorded_input.json"
_SOURCE_CONFIG = "inputs/source_run_config.json"
_ORIGINAL_INPUT = "inputs/resolved_study.json"
_RESULT_DIR = "results/recorded_distance_observations"


def _fields(names, kind="double"):
    return [(name, kind) for name in names.split()]


FIELDS = {name: list(FOCUS_FIELDS[name]) for name in (
    "mother_census", "all_losses", "plane_particles", "simultaneous_positions",
    "hamiltonian_drift", "observation_overshoot")}
FIELDS["plane_statistics"] = [
    field for field in FOCUS_FIELDS["plane_statistics"]
    if field[0] not in {"label", "frame", "z_mm", "declared_count", "available_ids", "missing_ids"}
] + _fields("distance_mm elapsed_from_birth_sigma_ns")
FIELDS["plane_particles"] += _fields("elapsed_from_birth_ns") + _fields("common_cohort", "bool")
FIELDS["observation_overshoot"] += _fields("terminal_z_mm delta_after_exit_z_mm")
FIELDS["longitudinal_chirp"] = (_fields("case_id", "string") + _fields("snapshot_index count", "int64")
    + _fields("t_us ballistic_waist_time_us mean_z_mm mean_u_mm_us variance_s_mm2 variance_u_mm2_us2 "
              "covariance_s_u_mm2_us correlation_s_u regression_u_on_s_per_us regression_u_residual_sigma_mm_us "
              "ballistic_tau_star_us ballistic_waist_mean_z_mm ballistic_minimum_sigma_s_mm")
    + _fields("interpretation", "string"))
FIELDS["arrival_time_energy_correlations"] = (_fields("case_id plane cohort", "string")
    + _fields("count", "int64") + _fields("correlation_arrival_t_total_k correlation_arrival_t_inverse_u "
        "covariance_t_inverse_u_us2_mm variance_inverse_u_us2_mm2 ballistic_best_length_mm "
        "ballistic_best_sigma_t_ns ballistic_best_mean_z_mm") + _fields("interpretation", "string"))


def table_schema(name: str) -> pa.Schema:
    if name not in FIELDS:
        raise ValueError("unknown distance observation table")
    return pa.schema([pa.field(key, _type(kind)) for key, kind in FIELDS[name]], metadata={
        b"msplatform": json.dumps(dict(format=FORMAT, table_name=name,
            units="mm, us, mm/us, V, eV, ns and population moments as named",
            null_semantics="unavailable, never zero"), sort_keys=True).encode()})


def write_distance_table(path: Path, name: str, rows: list[dict]) -> dict:
    return _publish_recorded_prism_table(path, name, rows, schema=table_schema(name), format_name=FORMAT,
                                         label="distance observation", retain_text_error=True)


def _identity(record):
    return record["bytes"], record["sha256"].lower()


def _producer_member(value: str, run_id: str) -> str | None:
    """Interpret a historical locator lexically; never reopen its original path."""
    windows = PureWindowsPath(value)
    path = windows if windows.drive or "\\" in value else PurePosixPath(value)
    if path.is_absolute():
        parent = next((p for p in path.parents if p.name == run_id), None)
        if parent is None:
            return None
        path = path.relative_to(parent)
    return path.as_posix()


def _assert_admitted_source(binding, producer, config, recorded_input):
    if (set(binding) != {"schema_version", "role", "producer", "producer_directory", "source_records"}
            or type(binding["schema_version"]) is not int or binding["schema_version"] != 1
            or binding["role"] != SOURCE_ROLE):
        raise ValueError("recorded distance producer admission differs")
    run_id = binding.get("producer_directory")
    if (not isinstance(run_id, str) or not run_id or "/" in run_id or "\\" in run_id
            or producer.get("project") != "multi_reflection_tof" or producer.get("status") != "success"):
        raise ValueError("recorded distance producer manifest does not authorize successful observations")
    config_ref = validate_file_record(producer["run_config"], "original recorded distance run config")
    if _identity(config) != _identity(config_ref):
        raise ValueError("recorded distance producer configuration differs from its manifest")
    config_document = load_json_object(Path(config["path"]))
    identities = {}
    for entry in [*producer.get("inputs", {}).values(), *config_document.get("inputs", {}).values(), *producer["outputs"]]:
        if not isinstance(entry, dict) or not {"path", "bytes", "sha256"} <= entry.keys():
            continue
        name = _producer_member(entry["path"], run_id)
        if name is not None:
            identities.setdefault(name, set()).add(_identity(entry))
    sources = {}
    if not isinstance(binding["source_records"], list):
        raise ValueError("recorded distance producer sources are incomplete")
    for item in binding["source_records"]:
        record = validate_file_record(item, "admitted distance source")
        name, digest = record["path"], _identity(record)
        path = PurePosixPath(name)
        if (path.is_absolute() or "\\" in name or ":" in name or ".." in path.parts
                or name != path.as_posix() or name in sources or identities.get(name) != {digest}):
            raise ValueError("recorded distance source differs from the admitted producer")
        sources[name] = digest
    contract = load_json_object(Path(recorded_input["path"]))
    required = {_ORIGINAL_INPUT, "inputs/source_census.csv", "inputs/component_particle_state.csv"}
    if contract.get("role") != "resolved_ip_prism_distance_study" or not contract.get("cases"):
        raise ValueError("recorded distance author contract has the wrong study role")
    for case in contract["cases"]:
        directory = _producer_member(case["directory"], run_id)
        if directory is None:
            raise ValueError("recorded distance case has no producer-relative identity")
        required.update((PurePosixPath(directory) / file).as_posix() for file in ("events.csv", "samples.csv"))
    if (not required <= sources.keys()
            or sources[_ORIGINAL_INPUT] != _identity(recorded_input)):
        raise ValueError("recorded distance author contract or source census is not bound")


@contextmanager
def open_distance_table(metadata_record: dict, table_name: str, *, batch_size: int):
    """Read sealed derived data offline; recomputation separately verifies original observations."""
    schema = table_schema(table_name)
    reference = validate_file_record(metadata_record, "recorded distance metadata")
    metadata = Path(reference["path"]).absolute()
    root = metadata.parents[2]
    metadata_key = _RESULT_DIR + "/metadata.json"
    if metadata != root / metadata_key or root.resolve() != root:
        raise ValueError("recorded distance metadata is outside its canonical publication")
    owned_portable_file(root, metadata_key, label="recorded distance metadata")
    manifest = owned_portable_file(root, "run_manifest.json", label="recorded distance manifest")
    with guarded_input_records([file_record(manifest), reference]):
        require_completed_terminal_publication(manifest)
        seal = load_json_object(manifest)
        if (type(seal.get("schema_version")) is not int or seal["schema_version"] != 1
                or seal.get("run_id") != root.name or seal.get("execution_status") != "succeeded"
                or not isinstance(seal.get("files"), dict)):
            raise ValueError("recorded distance requires its exact successful Store manifest")
        files = seal["files"]
        bound_store_run_member(root, files, metadata_key, label="recorded distance metadata",
                               reference=reference)
        document = load_json_object(metadata)
        if document.get("role") != "recorded_ip_prism_distance_observations" or document.get("format") != FORMAT:
            raise ValueError("unsupported distance observation result")
        if set(document.get("tables", {})) != set(FIELDS):
            raise ValueError("incomplete distance observation tables")
        ref = validate_file_record(document.get("source_binding"), "recorded distance source binding")
        if ref["path"] != BINDING_PATH:
            raise ValueError("recorded distance source binding is not canonical")
        binding_record = bound_store_run_member(root, files, BINDING_PATH,
                                               label="recorded distance source binding", reference=ref)
        record = validate_file_record(document["tables"][table_name], "recorded distance table")
        if (record["path"] != table_name + ".parquet" or record.get("format") != FORMAT
                or record.get("table_name") != table_name):
            raise ValueError("distance observation table identity differs")
        table = bound_store_run_member(root, files, _RESULT_DIR + "/" + record["path"],
                                       label="recorded distance table", reference=record)
        author = bound_store_run_member(root, files, _RECORDED_INPUT, label="recorded distance author contract")
        with guarded_input_records([binding_record, table, author]):
            binding = load_json_object(Path(binding_record["path"]))
            producer = validate_file_record(binding.get("producer"), "recorded distance producer")
            if producer["path"] != PRODUCER_PATH:
                raise ValueError("recorded distance producer is not canonical")
            producer = bound_store_run_member(root, files, PRODUCER_PATH,
                                              label="recorded distance producer manifest", reference=producer)
            config = bound_store_run_member(root, files, _SOURCE_CONFIG, label="recorded distance source configuration")
            with (guarded_input_records([producer, config]), pq.ParquetFile(table["path"]) as parquet):
                _assert_admitted_source(binding, load_json_object(Path(producer["path"])), config, author)
                if (not parquet.schema_arrow.equals(schema, check_metadata=True)
                        or parquet.metadata.num_rows != record.get("rows")):
                    raise ValueError("distance observation schema or count differs")
                yield schema, parquet.iter_batches(batch_size=batch_size)


def read_distance_table(metadata_record: dict, table_name: str) -> pa.Table:
    with open_distance_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
