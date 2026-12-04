"""Admit explicit gas-flow inputs and execute through the shared Run/Store owner."""
from __future__ import annotations

import json
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from msplatform.adapters.comsol import gas_flow as native
from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.components.dual_cone_tandem_quadrupole import gas_flow_request
from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import validate_gas_field_data
from msplatform.contracts.gas_field import read_gas_field_data, read_gas_grid, write_gas_grid
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import OpenedArtifact
from msplatform.results.gas_field import read_gas_field


def _execute(session, *, request, limits, parent):
    """Validate native exchange and publish one canonical gas grid."""
    observed = native._execute(session, request=request, limits=limits, parent=parent)
    inputs = observed["inputs"]
    model, csv_path = observed["model"], observed["field_csv"]
    metadata_path, report = observed["field_metadata"], observed["report"]
    try:
        sources = [Path(inputs[name]["path"]) for name in ("science", "numerics", "geometry")]
        native_grid = read_gas_field_data(csv_path, metadata_path, *sources)
        validation = validate_gas_field_data(native_grid)
        grid_path = session.declare_file(csv_path.with_name("gas_field_rz.h5"), "required_evidence")
        write_gas_grid(grid_path, native_grid)
        retained_grid = read_gas_grid(grid_path, metadata_path, *sources)
        if (native_grid.fluid_mask != retained_grid.fluid_mask
                or any(column.tobytes() != retained_grid.columns[name].tobytes()
                       for name, column in native_grid.columns.items())):
            raise ValueError("canonical gas grid differs from native readback")
        data = dict(
            inputs,
            field_grid=file_record(grid_path, "required_evidence"),
            field_metadata=file_record(metadata_path, "required_evidence"),
        )
        # The native writer has stopped. Do not publish its exchange file.
        csv_path.unlink()
        metadata = dict(
            backend="comsol",
            model_id=request["model_id"],
            claim_scope=request["claim_scope"],
            field_type="axisymmetric_gas",
            source_status="not_requested",
            scientific_qualification="not_granted",
            validation=validation,
            resumed=parent is not None,
        )
        outputs = [grid_path, metadata_path, report] + ([] if parent is not None else [model])
        return dict(
            status="success",
            summary=metadata,
            output_paths=list(map(str, outputs)),
            required_output_paths=list(map(str, outputs)),
            retention_preserve_paths=[],
            manifest_extra_fields=dict(
                products=dict(
                    gas_field=dict(schema_version=1, kind="gas_field", status="complete", metadata=metadata, data=data)
                )
            ),
        )
    except BaseException as failure:
        try:
            if parent is None and model.is_file():
                failure.failure_output_paths = [model]
        except BaseException as secondary:
            failure.add_note(f"Gas model recovery identity preservation failed: {secondary!r}")
        raise


def solve_axisymmetric_gas_flow(
    baseline_path: Path,
    geometry_path: Path,
    science_path: Path,
    numerics_path: Path,
    environment_path: Path,
    *,
    context: ExecutionContext,
    resume: Mapping[str, Any] | None = None,
    run_id: str | None = None,
    artifact_store=None,
) -> OpenedArtifact:
    """Build/solve/export, or explicitly reexport a matching published solved model.

    This gas-only prototype neither computes electric fields nor propagates ions.
    Resume requires exact manifest/model/writer-completion records, including failed-export producers;
    it does not invent a missing solver checkpoint.
    """
    request = gas_flow_request.resolve_gas_flow_request(baseline_path, geometry_path, science_path, numerics_path, environment_path)
    missing = missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ValueError("Gas flow requires explicit available tool: " + ", ".join(missing))
    parent = native.read_gas_model(resume, request["inputs"]) if resume is not None else None
    stage, authority = read_stage_policy(context, "solve_gas_flow", required_roles=("solver_native_binary",))
    if stage.get("runtime", {}):
        raise ValueError("Gas flow has no additional runtime overrides")
    from contextlib import ExitStack, nullcontext
    from msplatform.execution.native_source_guard import guard_failed_store_evidence, guard_native_source
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    from msplatform.io.file_identity import guarded_file_identity

    store_parent = current_managed_native_store()
    if artifact_store is None and store_parent is None:
        raise ValueError("Gas flow requires an explicit ArtifactStore or protected parent scope")
    store = artifact_store if artifact_store is not None else store_parent["store"]
    if store_parent is not None and store_parent["store"] is not store:
        raise ValueError("Gas flow must use the parent Store")
    with ExitStack() as stack:
        application_source = file_record(Path(__file__).resolve(), "required_evidence")
        implementation_source = file_record(Path(native.__file__).resolve(), "required_evidence")
        for record in (application_source, implementation_source):
            stack.enter_context(guarded_file_identity(record["path"], expected_bytes=record["bytes"],
                expected_sha256=record["sha256"]))
        source_assets = set()
        if parent is not None:
            manifest_path = Path(parent["manifest"]["path"]).resolve(strict=True)
            if manifest_path.is_relative_to(store.root / "assets" / "native_stage"):
                source_status = json.loads(manifest_path.read_text(encoding="utf-8-sig"))["status"]
                if source_status in {"failed", "interrupted"}:
                    stack.enter_context(guard_failed_store_evidence(store, parent["manifest"], parent["model"]))
                else:
                    stack.enter_context(guard_native_source(
                        dict(manifest=parent["manifest"], product_id="gas_field"), expected_kind="gas_field",
                        expected_artifact_root=context.workspace / "artifacts", artifact_store=store,
                        asset_ids=source_assets,
                    ))
            for record in parent.values():
                stack.enter_context(guarded_file_identity(Path(record["path"]), expected_bytes=record["bytes"],
                    expected_sha256=record["sha256"]))
        scope = (
            standalone_native_store(
                store, task_key="standalone-gas-flow:" + (run_id or "new"),
                budget=stage["limits"]["transient_run_directory_bytes"],
                required_assets=tuple(sorted(source_assets)),
            )
            if store_parent is None
            else nullcontext()
        )
        with scope:
            result = run_managed_stage(
                context,
                descriptor=dict(project=native.PROJECT, mode="axisymmetric_gas_flow_screening", software=["COMSOL", "MATLAB"]),
                run_id=run_id or datetime.now().strftime("%Y%m%d_%H%M%S") + "__sim__comsol__gas-flow-" + uuid4().hex[:12],
                payload=dict(
                    action="solve_gas_flow", request=request, resume=None if parent is None else parent, stage_policy=stage
                ),
                committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
                commitment_inputs=[authority, application_source, implementation_source],
                source_references=(
                    ()
                    if parent is None
                    else [dict(manifest_record=parent["manifest"], protected_paths=[parent["model"]["path"]])]
                ),
                retention=stage["artifact_retention"],
                expected_operation_ids=("solve_gas_flow",),
                operation_dependencies={},
                action=partial(_execute, request=request, limits=stage["limits"], parent=parent),
                action_record=application_source,
                use_short_execution_path=True,
                completion_api=no_particle_batch_completion_api,
                artifact_store=store,
            )
    return read_gas_field({"manifest": result["manifest"], "product_id": "gas_field"}).artifact
