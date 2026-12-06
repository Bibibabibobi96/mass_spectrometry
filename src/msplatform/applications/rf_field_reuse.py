"""Write producer-owned RF field checkpoints and admit exact terminal reuse sources."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat
import sys
from typing import Any

from msplatform.adapters.simion.rf_field_checkpoint import (
    CHECKPOINT_NAME, PROJECT, ROLE, confirmed_native, pa_core_from_records, prepared_family,
    validate_identity, validate_prepared_family,
)
from msplatform.execution.retention import verify_record
from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import record_path, require_completed_terminal_publication
from msplatform.results.rf_continuation import read_rf_ancestry


def _records(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]


def _bound_record(manifest: dict[str, Any], path: Path, run: Path) -> dict[str, Any]:
    matches = [r for r in _records(manifest) if record_path(r, base_dir=run) == path.resolve()]
    if not matches or any(r != matches[0] for r in matches[1:]):
        raise ValueError(f"RF field member is not uniquely manifest bound: {path}")
    record = dict(matches[0]); record["path"] = str(path.resolve())
    return record


def _terminal(run: Path) -> dict[str, Any]:
    path = run / "run_manifest.json"
    require_completed_terminal_publication(path)
    value = load_json_object(path)
    if value.get("project") != PROJECT or value.get("run_id") != run.name or value.get("status") not in {"success", "failed", "interrupted"}:
        raise ValueError("RF field requires an explicit terminal producer run")
    verify_record("RF field producer config", value["run_config"], base_dir=run)
    return value


def write_checkpoint(run: Path, identity_path: Path, iob: Path, native_operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Record known native completion; the owner's final manifest binds bytes."""
    run, iob = run.resolve(), iob.resolve()
    config = load_json_object(run / "run_config.json")
    if config.get("project") != PROJECT or config.get("run_id") != run.name:
        raise ValueError("RF field checkpoint owner differs")
    if config.get("artifact_retention", {}).get("class") not in {"solver_review", "qualification"}:
        raise ValueError("Reusable RF field needs solver_review or qualification retention")
    identity = validate_identity(load_json_object(identity_path))
    facts = {r.get("operation_id"): r for r in native_operations}
    for name in ("refine",):
        if not confirmed_native(facts.get(name, {})):
            raise ValueError(f"RF field lacks confirmed successful native {name}")
    if not iob.is_relative_to(run) or iob.suffix.lower() != ".iob":
        raise ValueError("RF producer IOB must belong to its run")
    members, layout_ready = prepared_family(iob, identity, facts)
    checkpoint = run / "results" / CHECKPOINT_NAME
    if checkpoint.exists():
        previous = load_json_object(checkpoint)
        if previous.get("producer_run_directory") != str(run) or previous.get("field_identity") != identity:
            raise ValueError("RF field checkpoint cannot change its producer or field")
        if previous.get("iob_path") is not None and not layout_ready:
            raise ValueError("RF field checkpoint cannot discard completed layout")
    manifest = load_json_object(run / "run_manifest.json")
    if manifest.get("status") != "checkpoint":
        raise ValueError("RF field checkpoint cannot change a terminal producer")
    document = {"schema_version": 1, "role": ROLE, "status": "prepared",
        "producer_run_directory": str(run), "field_identity": identity,
        "identity_path": str(identity_path.resolve()), "iob_path": str(iob) if layout_ready else None,
        "controller_path": str(iob.with_suffix(".pa0")),
        "payload_paths": [str(path) for path in members],
        "native_operations": [facts[name] for name in ("refine", "build_runtime_iob", "inspect_runtime_iob") if name in facts],
        "qualification": "native_field_prepared_not_scientific_qualification"}
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text(json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    return {"checkpoint_path": str(checkpoint), "output_paths": [str(checkpoint), *document["payload_paths"]]}


def read_checkpoint(source: Path, identity_path: Path, program: Path, *, template_iob: Path | None = None,
                    template_con: Path | None = None) -> dict[str, Any]:
    """Resolve declared lineage and small records without reading PA payloads."""
    source = source.resolve()
    if source.name == "run_manifest.json":
        source = source.parent
    expected = validate_identity(load_json_object(identity_path))
    manifest = _terminal(source)
    # Reuse the existing explicit batch ancestry; never search for a latest run.
    candidates = read_rf_ancestry(source, PROJECT, manifest["mode"], record_verifier=verify_record)
    checkpoint_record = None
    for ancestor in candidates:
        current = _terminal(ancestor)
        candidates_here = [r for r in _records(current) if record_path(r, base_dir=ancestor).name == CHECKPOINT_NAME]
        if candidates_here:
            checkpoint_record = candidates_here[0]
            if any(r != checkpoint_record for r in candidates_here[1:]):
                raise ValueError("RF field checkpoint binding is ambiguous")
            verify_record("RF field checkpoint", checkpoint_record, base_dir=ancestor)
            checkpoint_path = record_path(checkpoint_record, base_dir=ancestor)
            break
    if checkpoint_record is None:
        raise ValueError("RF predecessor has no manifest-bound completed field checkpoint; provide -NativeFieldRunPath with the same field identity, or continue from a new retained-field producer; disposed or unknown old fields cannot be reused")
    checkpoint = load_json_object(checkpoint_path)
    if type(checkpoint.get("schema_version")) is not int or checkpoint["schema_version"] != 1 or checkpoint.get("role") != ROLE or checkpoint.get("status") != "prepared":
        raise ValueError("RF field checkpoint role or status differs")
    if validate_identity(checkpoint["field_identity"]) != expected:
        raise ValueError("RF field geometry/grid/surface/Refine/SIMION identity differs")
    facts = validate_prepared_family(checkpoint, expected)
    producer = Path(checkpoint["producer_run_directory"]).resolve()
    if producer != ancestor:
        verify_record("RF field producer reference", _bound_record(current, producer / "run_manifest.json", ancestor), base_dir=ancestor)
    producer_manifest = _terminal(producer)
    origin_record = _bound_record(producer_manifest, checkpoint_path, producer)
    verify_record("RF original field checkpoint", origin_record, base_dir=producer)
    identity_record = _bound_record(producer_manifest, Path(checkpoint["identity_path"]), producer)
    verify_record("RF original field identity", identity_record, base_dir=producer)
    if load_json_object(record_path(identity_record)) != expected:
        raise ValueError("RF original field identity differs from its checkpoint")
    payload_records = [_bound_record(producer_manifest, Path(path), producer) for path in checkpoint["payload_paths"]]
    for record in payload_records:
        path = record_path(record)
        if not path.is_relative_to(producer) or not path.is_file() or path.stat().st_size != record.get("bytes") or path.stat().st_mode & stat.S_IWRITE:
            raise ValueError("RF field member metadata differs")
        if ".pa" not in path.name.lower():
            verify_record("RF IOB companion", record, base_dir=producer)
    iob = Path(checkpoint["iob_path"]) if checkpoint["iob_path"] is not None else None
    layout_differs = (iob is None or not confirmed_native(facts.get("inspect_runtime_iob", {}))
        or file_sha256(iob.with_suffix(".lua")) != file_sha256(program))
    for name, current_path in (("simion_layout_template_iob", template_iob), ("simion_layout_template_con", template_con)):
        if current_path is not None:
            old = producer_manifest.get("inputs", {}).get(name)
            if not isinstance(old, dict) or old.get("sha256") != file_sha256(current_path):
                layout_differs = True
    return {"checkpoint_path": str(checkpoint_path), "producer_manifest": str(producer / "run_manifest.json"),
        "producer_manifest_sha256": file_sha256(producer / "run_manifest.json"),
        "iob_path": str(iob) if iob is not None else None, "controller_path": checkpoint["controller_path"],
        "requires_iob_rebind": layout_differs,
        "payload_records": payload_records,
        "pa_core_inventory": pa_core_from_records(controller=Path(checkpoint["controller_path"]),
            response_ids=expected["response_ids"], records=payload_records),
        "small_records": [origin_record, identity_record],
        "protected_paths": [str(path) for path in dict.fromkeys([*candidates, producer])]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("write", "read"))
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--identity", required=True, type=Path)
    parser.add_argument("--iob", type=Path)
    parser.add_argument("--program", type=Path)
    parser.add_argument("--template-iob", type=Path)
    parser.add_argument("--template-con", type=Path)
    args = parser.parse_args()
    if args.action == "write":
        if args.iob is None:
            parser.error("write requires --iob")
        result = write_checkpoint(args.run, args.identity, args.iob, json.load(sys.stdin))
    else:
        if args.program is None:
            parser.error("read requires --program")
        result = read_checkpoint(args.run, args.identity, args.program, template_iob=args.template_iob, template_con=args.template_con)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
