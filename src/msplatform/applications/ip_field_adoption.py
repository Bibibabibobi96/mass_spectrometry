"""Bind a published IP field projection; native use remains under its existing owner.

Small metadata/GEM/Refine verification consumes no PA bytes. The managed caller
holds the ready Store source and the actual PS guard validates PA before use.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
from typing import Sequence

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.execution.manifest_verification import verify_run_manifest
from msplatform.adapters.simion.native_completion import retention_api
from msplatform.adapters.simion.ip_evaluation import render_prepared_configuration
from msplatform.results.ip_native_field import read_native_field_family

PROJECT = "ion_processor"

def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _require_distinct_consumer(run: Path, parent: Path) -> None:
    if run.is_relative_to(parent) or parent.is_relative_to(run):
        raise ValueError("IP field consumer and immutable source must be distinct nonnested directories")


def _refuse_source_output_aliases(run: Path, parent: Path, manifest: dict) -> None:
    sources = [parent/"run_manifest.json"]
    for record in [manifest["run_config"], *manifest["inputs"].values(), *manifest["outputs"]]:
        sources.append(record_path(record, base_dir=parent))
    for relative in ("inputs/resolved_model.json", "run_config.json",
                     "simion/frozen_config.lua", "inputs/native_field_consumption.json"):
        target = run/relative
        if target.resolve().is_relative_to(parent):
            raise ValueError("IP adoption output aliases an immutable source record: " + relative)
        if target.exists() and any(source.exists() and target.samefile(source) for source in sources):
            raise ValueError("IP adoption output aliases an immutable source record: " + relative)


def bind_native_field(run: Path, config: dict, parent: Path) -> dict:
    """Bind the owner's field records; the launcher verifies and guards payloads.

    This preparation projection checks small source evidence and exact member
    metadata. It does not authorize native use: run_functional must acquire the
    public immutable-source guards before starting any source-field consumer.
    """
    run = run.resolve()
    inputs, solver = run/"inputs", run/"simion"
    parent = parent.resolve()
    _require_distinct_consumer(run, parent)
    manifest_path = parent/"run_manifest.json"
    manifest = read_json(manifest_path)
    _refuse_source_output_aliases(run, parent, manifest)
    if manifest.get("project") != PROJECT or manifest.get("status") not in {"success", "failed"}:
        raise ValueError("native field source must be an explicit terminal project run")
    parent_config = read_json(parent/"inputs/resolved_model.json")
    if parent_config["native_projection"] != config["native_projection"] or parent_config["numerics"]["refine_convergence_v"] != config["numerics"]["refine_convergence_v"]:
        raise ValueError("native field geometry/grid/refine identity differs")
    if file_sha256(parent/"simion/processor.gem") != file_sha256(solver/"processor.gem"):
        raise ValueError("native GEM identity differs")
    if "Fast adjust Refining completed" not in (parent/"logs/refine.log").read_text(encoding="utf-8-sig"):
        raise ValueError("native field source lacks completed Refine evidence")
    consumed_inputs = []
    required_inputs = {(parent/relative).resolve() for relative in
                       ("simion/processor.gem", "inputs/numerics.json", "inputs/resolved_model.json")}
    selected_inputs = set()
    for key, record in manifest["inputs"].items():
        if record_path(record, base_dir=parent) in required_inputs:
            selected_inputs.add(record_path(record, base_dir=parent))
            consumed_inputs.append((key, record_path(record, base_dir=parent)))
    if selected_inputs != required_inputs:
        raise ValueError("native field source does not bind its frozen geometry/numerics")
    records = read_native_field_family(parent, manifest)
    verification = verify_run_manifest(
        manifest_path, require_project=PROJECT, require_status=manifest["status"],
        consumer_projection_id="ion_processor_native_field_v1",
        consumed_inputs=tuple(consumed_inputs), consumed_outputs=(parent/"logs/refine.log",),
        retention_api=retention_api)
    config["native_field"] = {"directory": str(parent/"simion"), "source_manifest": str(manifest_path), "source_manifest_sha256": file_sha256(manifest_path), "consumer_projection_id": "ion_processor_native_field_v1"}
    write_json(inputs/"native_field_consumption.json", {**config["native_field"], "verification": verification["diagnostic"] + "\n",
        "payload_validation": "launcher_immutable_source_guard_required_before_native_use", "family_records": records})
    # The source owner retains its PA byte authority. The child binds that
    # small manifest and this consumption projection, rather than publishing
    # the same external PA payloads again as if they were child-owned inputs.
    return {"native_field_manifest": str(manifest_path),
            "native_field_consumption": str(inputs/"native_field_consumption.json")}


def adopt_native_field(run: Path, parent: Path) -> None:
    """Bind the previous field after partial classification and before any Fly."""
    run, parent = run.resolve(), parent.resolve()
    _require_distinct_consumer(run, parent)
    config = read_json(run/"inputs/resolved_model.json")
    external = bind_native_field(run, config, parent)
    write_json(run/"inputs/resolved_model.json", config)
    (run/"simion/frozen_config.lua").write_text(render_prepared_configuration(config), encoding="utf-8")
    run_config = read_json(run/"run_config.json")
    run_config["inputs"].update(external)
    run_config["inputs"]["native_field_consumption"] = str(run/"inputs/native_field_consumption.json")
    write_json(run/"run_config.json", run_config)


def main(argv: Sequence[str] | None = None) -> None:
    """Private metadata adoption from the explicitly held current Store only."""
    from msplatform.storage import ArtifactStore
    from msplatform.applications.ion_processor import guard_native_field_source

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--native-field-run", required=True, type=Path)
    parser.add_argument("--store-root", required=True, type=Path)
    args = parser.parse_args(argv)
    store = ArtifactStore(args.store_root.resolve(strict=True))
    with ExitStack() as held:
        guard_native_field_source(held, store, args.native_field_run/"run_manifest.json")
        adopt_native_field(args.run, args.native_field_run)


if __name__ == "__main__":
    main()
