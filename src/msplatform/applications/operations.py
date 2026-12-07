"""Explicit native application viewing operations."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from msplatform.contracts.machine_contracts import ContractError

if TYPE_CHECKING:
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.execution.context import ExecutionContext


def _open_simion_model(model: OpenedArtifact | Mapping[str, Any], context: ExecutionContext, *, artifact_store=None) -> dict[str, Any]:
    """Compose the unique unsolved-model preparation and explicit GUI action."""
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.applications.simion_model_execution import execute_simion_open_model, prepare_view
    from msplatform.applications.field_admission import load_field_model
    from msplatform.adapters.simion.prepared_model import model_geometry
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.adapters.simion.tool_paths import available_simion_2020_executable
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.payload_inputs import materialize_payloads
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.execution.completion import no_particle_batch_completion_api

    source = load_field_model(model)
    geometry = model_geometry(source.model)
    if geometry.frontend_geometry.get('role') in {
            'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}:
        raise ContractError('SIMION model viewing is not supported for neutral collision geometry')
    exe = available_simion_2020_executable(context.tools.get("simion"))
    if exe is None:
        raise ContractError("SIMION viewing requires the explicit available SIMION executable")
    stage, authority = read_stage_policy(context, "open_model", required_roles=("solver_native_binary", "required_evidence"))
    runtime = stage.get("runtime", {})
    if (set(runtime) - {"simion_allow_asynchronous_io"}
            or ("simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool)):
        raise ContractError("SIMION view runtime only accepts explicit boolean simion_allow_asynchronous_io")
    seed = file_record(structural_seed_path(4 + int("entrance_refinement" in geometry.frontend_geometry["numerical_domains"])),
                       "required_evidence")
    ids = ("materialize_geometry", "build_model", "verify_model", "view_model")
    return run_managed_stage(context,
        descriptor=dict(project="instrument_assembly", mode="model_view", software=["SIMION"]),
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__test__simion__view-" + uuid4().hex[:12],
        payload=dict(action="open_model", source=source.artifact.reference, application="simion", stage_policy=stage),
        committed_new_bytes=stage["limits"]["transient_run_directory_bytes"], commitment_inputs=[authority],
        retention=stage["artifact_retention"], expected_operation_ids=ids,
        operation_dependencies={name: [ids[index-1]] for index, name in enumerate(ids) if index},
        action=partial(execute_simion_open_model, model_reference=source.artifact,
            prepare_view=partial(prepare_view, seed_record=seed, limits=stage["limits"],
                materialize_geometry=partial(materialize_payloads, limits=stage["limits"]),
                materializer_record=file_record(Path(materialize_payloads.__code__.co_filename).resolve(), "required_evidence"),
                allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io")),
            preparer_record=file_record(Path(prepare_view.__code__.co_filename).resolve(), "required_evidence"),
            limits=stage["limits"]),
        action_record=file_record(Path(execute_simion_open_model.__code__.co_filename).resolve(), "required_evidence"),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
        **({'artifact_store': artifact_store} if artifact_store is not None else {}))


def open_model(model: OpenedArtifact | Mapping[str, Any], *, application: str | None = None,
               context: ExecutionContext, artifact_store=None) -> dict[str, Any]:
    """View a published, unsolved SIMION PreparedModel in an owned process."""
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.results.artifacts import OpenedArtifact

    if application is None:
        if not (isinstance(model, OpenedArtifact) and model.kind == "prepared_model"
                and model.metadata.get("backend") == "simion"):
            raise ContractError("open_model requires an explicit viewing application for this artifact")
    elif application != "simion":
        raise ContractError("open_model supports only SIMION PreparedModel viewing")
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError("model viewing requires an explicit ArtifactStore or protected parent scope")
    if parent is not None and artifact_store is not None and parent['store'] is not artifact_store:
        raise ContractError("model viewing must use the parent Store")
    return _open_simion_model(model, context, artifact_store=artifact_store)
