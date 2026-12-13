"""Decode manifest-bound IP observations, retaining exact historical raw rows."""
from __future__ import annotations
import csv
import json
from pathlib import Path
from msplatform.contracts.particle_state import load_component_particle_state_csv
from msplatform.contracts.particle_events import PROJECT_PHASE_SPACE_COLUMNS as VALUES
from msplatform.io.ip_sample_table import NAME as SAMPLE_NAME, read_samples
from msplatform.io.manifest_records import guarded_input_records, record_path, require_completed_terminal_publication, verify_record
from msplatform.results.ip_continuation import current_ip_sample_record
from msplatform.results.ip_particle_state import particle_state_path, read_particle_state, project_event_rows
PROJECT = "ion_processor"
_CURRENT_SAMPLES = f"results/{SAMPLE_NAME}"
_HISTORICAL_SAMPLES = "simion/samples.csv"
_MERGE_RECEIPT = "results/batch_merge_receipt.json"

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))

def _table(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or any(None in row or any(v is None for v in row.values()) for row in rows):
        raise ValueError(f"empty or malformed table: {path}")
    return rows

def read_recorded_case(run: Path, label: str, *, include_samples: bool = False,
                       allow_failed: bool = False, include_raw_event_evidence: bool = False,
                       record_guard=None, retention_classifier=None) -> dict:
    """Cold read declared states; historical wire retains its exact old decoder.

    Raw lexical terminal lines are a distinct forensic product, required only
    when the geometry consumer explicitly asks for their line numbers/hashes.
    """
    run = Path(run).resolve()
    def consume(name, record):
        if record_guard is None:
            verify_record(name, record, base_dir=run, retention_classifier=retention_classifier)
        else:
            record_guard(dict(record, path=str(record_path(record, base_dir=run))))
    require_completed_terminal_publication(run / "run_manifest.json")
    manifest = _json(run / "run_manifest.json")
    allowed_status = {"success", "failed"} if allow_failed else {"success"}
    if manifest.get("status") not in allowed_status or manifest.get("project") != PROJECT or manifest.get("run_id") != run.name:
        raise ValueError("source run identity or status differs")
    records = {}
    for record in [manifest["run_config"], *manifest["inputs"].values(), *manifest["outputs"]]:
        path = record_path(record, base_dir=run)
        if run not in path.parents:
            continue
        relative = path.relative_to(run).as_posix()
        if relative in records and any(records[relative][k] != record[k] for k in ("sha256", "bytes")):
            raise ValueError("conflicting consumed record")
        records[relative] = record
    config_name = "inputs/resolved_model.json"
    if config_name not in records:
        raise ValueError(f"consumed record not manifest-bound: {config_name}")
    consume(config_name, records[config_name])
    config = _json(run / config_name)
    current_events = (config.get("particle_state_format") is not None
                      or (run / "results/particle_state.parquet").exists())
    event_path = particle_state_path(run) if current_events else run / "simion/events.csv"
    event_name = event_path.relative_to(run).as_posix()
    diagnostic_summary = "results/diagnostics_summary.json"
    typed_diagnostics = False
    if diagnostic_summary in records:
        consume(diagnostic_summary, records[diagnostic_summary])
        diagnostic = _json(run / diagnostic_summary)
        version = diagnostic.get("schema_version")
        if (type(version) is not int or version not in (1, 2)
                or diagnostic.get("role") != "ion_processor_diagnostics_summary"):
            raise ValueError("unsupported recorded IP diagnostics version")
        typed_diagnostics = version == 2
        if not typed_diagnostics and any(name.startswith("results/diagnostic_") and name.endswith(".parquet") for name in records):
            raise ValueError("historical IP diagnostic CSV cannot select current typed tables")
    elif any(name.startswith("results/diagnostic_") and name.endswith(".parquet") for name in records):
        raise ValueError("typed IP diagnostics require their exact summary")
    observation_names = ((diagnostic_summary, "results/diagnostic_snapshots.parquet")
                         if typed_diagnostics else ("results/diagnostic_snapshots.csv", "results/diagnostic_losses.csv"))
    consumed = (config_name, "inputs/diagnostics.json", event_name,
                *observation_names)
    if include_raw_event_evidence and event_name != "simion/events.csv":
        consumed += ("simion/events.csv",)
    sample_record = None
    sample_index_basis = None
    if include_samples:
        if current_events or typed_diagnostics or _CURRENT_SAMPLES in records or _MERGE_RECEIPT in records:
            for name in (_CURRENT_SAMPLES, _MERGE_RECEIPT):
                if name not in records:
                    raise ValueError(f"current IP sample evidence not manifest-bound: {name}")
                consume(name, records[name])
            sample_record = current_ip_sample_record(run)
            if any(sample_record[key] != records[_CURRENT_SAMPLES][key] for key in ("bytes", "sha256")):
                raise ValueError("IP sampled trajectory merge receipt and owner manifest differ")
            consumed += (_MERGE_RECEIPT, _CURRENT_SAMPLES)
            sample_index_basis = "one_based_parquet_data_row"
        else:
            if _HISTORICAL_SAMPLES not in records:
                raise ValueError(f"consumed record not manifest-bound: {_HISTORICAL_SAMPLES}")
            sample_record = dict(records[_HISTORICAL_SAMPLES], path=str(run / _HISTORICAL_SAMPLES))
            consumed += (_HISTORICAL_SAMPLES,)
            sample_index_basis = "historical_csv_line_including_header"
    if manifest["status"] == "failed":
        consumed += ("summary.json",)
    for name in consumed[1:]:
        if name not in records:
            raise ValueError(f"consumed record not manifest-bound: {name}")
        if sample_index_basis != "one_based_parquet_data_row" or name not in (_CURRENT_SAMPLES, _MERGE_RECEIPT):
            consume(name, records[name])
    if manifest["status"] == "failed":
        summary = _json(run / "summary.json")
        if summary.get("role") != "ion_processor_functional_summary":
            raise ValueError("failed source lacks a measured physical summary")
    if "coordinate_transform" not in config:
        raise ValueError("comparison requires declared project XYZ frame")
    events = (list(project_event_rows(read_particle_state(event_path, config=config), config))
              if current_events else _table(event_path))
    sources, exits, terminals = {}, {}, {}
    for row in events:
        target = {"source": sources, "extraction_exit": exits, "terminal": terminals}.get(row["event"])
        if target is None:
            continue
        particle = int(row["particle_id"])
        if particle in target:
            raise ValueError("duplicate source/exit/terminal identity")
        target[particle] = row
    if not sources or set(terminals) != set(sources) or not set(exits) <= set(sources):
        raise ValueError("source/terminal/exit census differs")
    if len(sources) != config["source"]["particle_count"]:
        raise ValueError("source census differs from frozen particle count")
    if "injected_source" in config:
        name = "inputs/injected_states.csv"
        if name not in records:
            raise ValueError(f"consumed record not manifest-bound: {name}")
        consume(name, records[name])
        injected = load_component_particle_state_csv(run / name).rows
        particle_weights = {row["particle_id"]: row["particle_weight"] for row in injected}
        if set(particle_weights) != set(sources):
            raise ValueError("injected weight IDs differ from recorded IP source IDs")
        consumed += (name,)
    else:
        particle_weights = {pid: 1. for pid in sources}
    if typed_diagnostics:
        from msplatform.results.ip_diagnostics import read_ip_diagnostic_table
        summary_record = dict(records[diagnostic_summary], path=str(run/diagnostic_summary))
        snapshots = read_ip_diagnostic_table(summary_record, "snapshots").to_pylist()
    else:
        # Only exact manifest-bound historical CSV is decoded here.
        snapshots = _table(run / "results/diagnostic_snapshots.csv")
    stages = [item["label"] for item in _json(run / "inputs/diagnostics.json")["snapshots"] if item["label"] != "source"]
    return dict(label=label, run=str(run), config=config, stages=stages, sources=sources, exits=exits,
                terminals=terminals, particle_weights=particle_weights, snapshots=snapshots,
                event_source_path=str(event_path), sample_record=sample_record, sample_index_basis=sample_index_basis,
                source_records=[dict(record, path=str(run / name)) for name, record in records.items() if name in consumed])

def read_recorded_spatial_samples(case):
    """Stream only the explicitly consumed sample table; retain native row numbers."""
    record = case.get("sample_record")
    basis = case.get("sample_index_basis")
    if record is None or basis not in ("one_based_parquet_data_row", "historical_csv_line_including_header"):
        raise ValueError("spatial sample table is not a verified consumed record")
    typed = basis == "one_based_parquet_data_row"
    path = Path(case["run"]) / (_CURRENT_SAMPLES if typed else _HISTORICAL_SAMPLES)
    if Path(record["path"]) != path or not any(
        item["path"] == record["path"] and all(item[key] == record[key] for key in ("bytes", "sha256"))
        for item in case["source_records"]
    ):
        raise ValueError("spatial sample table is not a verified consumed record")
    if typed:
        yield from enumerate(read_samples(record), start=1)
    else:
        with guarded_input_records([record]), path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not {"particle_id", "t_us", *VALUES} <= set(reader.fieldnames or []):
                raise ValueError("spatial sample columns missing")
            yield from enumerate(reader, start=2)
