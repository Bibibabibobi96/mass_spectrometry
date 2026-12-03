"""Decode exact recorded IP geometry evidence without authoring or running a study."""
from __future__ import annotations
import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from msplatform.contracts.particle_events import PROJECT_PHASE_SPACE_COLUMNS as VALUES
from msplatform.io.manifest_records import record_path, verify_record, validate_file_record
from msplatform.io.file_identity import guarded_file_identity
MODES = {"flat", "formed_extraction", "formed_extraction_continuous_aux"}
PARABOLIC_MODE = "formed_extraction_continuous_aux_parabolic_inner"

@dataclass(frozen=True)
class RecordedGeometryDeclaration:
    document: dict
    record: dict


def decode_recorded_geometry_declaration(record):
    value = validate_file_record(record, "recorded geometry declaration")
    path = record_path(value)
    with guarded_file_identity(path, expected_bytes=value["bytes"], expected_sha256=value["sha256"]):
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
            or document["schema_version"] not in (1, 2)
            or document.get("role") != "ion_processor_geometry_control_study"):
        raise ValueError("unsupported recorded geometry declaration")
    return RecordedGeometryDeclaration(document, value)

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))

def comparison_execution_evidence(cases: list[dict], *, record_guard=None, retention_classifier=None) -> list[dict]:
    """Bind each actual runtime and observation boundary without causal equivalence.

    Historical and current internal observation contracts may both be read, but
    their difference is retained alongside runtime bytes and original status.
    """
    rows = []
    for case in cases:
        run = Path(case["run"])
        manifest = _json(run/"run_manifest.json")
        path = (run/"simion/runtime.lua").resolve()
        records = [r for r in [*manifest["inputs"].values(), *manifest["outputs"]]
                   if record_path(r, base_dir=run) == path]
        if not records or any((r["sha256"], r["bytes"]) != (records[0]["sha256"], records[0]["bytes"]) for r in records[1:]):
            raise ValueError("comparison runtime lacks an unambiguous manifest-bound identity")
        if record_guard is None:
            verify_record("comparison runtime", records[0], base_dir=run, retention_classifier=retention_classifier)
        else:
            record_guard(case, records[0])
        rows.append(dict(case=case["label"], source_run_status=manifest["status"],
                         runtime={**records[0], "path": str(path)},
                         numerical_boundaries=case["config"]["numerical_boundaries"],
                         interpretation="Recorded execution identity; differing runtime or observation boundaries prevent an unqualified claim of isolated physical causality."))
    return rows

def loss_evidence(cases: list[dict]) -> tuple[list[dict], list[dict]]:
    """Bind every terminal/loss to its exact raw event line, file record and SHA."""
    census, losses = [], []
    for case in cases:
        path = Path(case["run"])/"simion/events.csv"
        source = next(r for r in case["source_records"] if Path(r["path"]).resolve() == path.resolve())
        terminal_lines = {}
        with path.open("rb") as stream:
            header = next(stream).decode("utf-8-sig").strip()
            for number, raw in enumerate(stream, 2):
                fields = next(csv.DictReader([header, raw.decode("utf-8").strip()]))
                if fields["event"] == "terminal":
                    pid = int(fields["particle_id"])
                    if pid in terminal_lines:
                        raise ValueError("duplicate raw terminal evidence")
                    terminal_lines[pid] = (number, raw)
        if set(terminal_lines) != set(case["sources"]):
            raise ValueError("raw terminal evidence lacks full mother census")
        for pid, row in sorted(case["terminals"].items()):
            line, raw = terminal_lines[pid]
            item = dict(case=case["label"], particle_id=pid, extracted=pid in case["exits"],
                        reason=row["reason"], **{key: row[key] for key in ("t_us", *VALUES)},
                        source_events=str(path), source_events_sha256=source["sha256"], source_events_bytes=source["bytes"],
                        raw_line_number=line, raw_line_sha256=hashlib.sha256(raw).hexdigest().upper(),
                        raw_terminal_line=raw.decode("utf-8").rstrip("\r\n"))
            census.append(item)
            if pid not in case["exits"]:
                losses.append(item)
    return census, losses

def select_force_budget_records(case):
    source = Path(case["run"])
    manifest = _json(source/"run_manifest.json")
    available = [*manifest["inputs"].values(), *manifest["outputs"]]
    existing = source/"results/extraction_force_budget/budget.json"
    paths = [existing] if existing.is_file() else [source/"simion/extraction_steps.csv", source/"simion/extraction_impulses.csv"]
    bound = []
    for path in paths:
        matched = [r for r in available if record_path(r, base_dir=source) == path.resolve()]
        if len(matched) != 1:
            raise ValueError("force evidence is not uniquely manifest bound")
        bound.append(dict(matched[0], path=str(path.resolve())))
    return existing.is_file(), bound
