"""Compose the independent calculations of one selected OA geometry point."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from msplatform.applications.oa_design import prepare_design_materials
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import verify_record

from msplatform.inputs.oa_design import OaTwoZoneComsolRequest, OaTwoZoneSimionEvaluationRequest
from msplatform.results.oa_two_zone_products import TransportAcceptanceRequest, assess_transport_files

if TYPE_CHECKING:
    from msplatform.execution.context import ExecutionContext
    from msplatform.storage import ArtifactStore


def _hold_point_products(held, existing, *, materials, artifact_store, pa_producer_handoffs):
    kinds = {'comsol_solution': 'oa_two_zone_saved_model',
             'simion_transport': 'oa_two_zone_simion_evaluation'}
    if not isinstance(existing, Mapping) or set(existing) - set(kinds):
        raise ValueError('midgrid point reuse requires named current products')
    opened = {}
    for role, reference in existing.items():
        product = held.enter_context(guard_native_source(reference, expected_kind=kinds[role],
            expected_artifact_root=artifact_store.root, artifact_store=artifact_store,
            require_registered_stage=True))
        if product.producer['status'] != 'success':
            raise ValueError('midgrid reuse requires a successful product in the selected Store: ' + role)
        if load_json(product.data_path('resolved_contract')) != load_json(Path(materials['resolved_contract']['path'])):
            raise ValueError('midgrid reused product has a different resolved contract: ' + role)
        members = {'source': 'source_ion', 'source_validation': 'source_validation'}
        if role == 'simion_transport':
            if pa_producer_handoffs:
                raise ValueError('midgrid SIMION reuse cannot verify a separately selected PA source')
            members.update(baseline='baseline', template_registration='template_registration')
        for member, selected in members.items():
            if product.data_records[member]['sha256'] != materials[selected]['sha256']:
                raise ValueError('midgrid reused product has different frozen material: ' + member)
        if role == 'comsol_solution' and load_json(product.data_path('analysis_contract')) != load_json(
                Path(materials['analysis_contract']['path'])):
            raise ValueError('midgrid reused COMSOL model has different analysis inputs')
        opened[role] = product
    return opened


def evaluate_midgrid_point(request_path: Path, run_id: str, *, simion_executable: Path,
                    particle_source_seed: int, science_root: Path, layout_reference_path: Path,
                    artifact_project_root: Path | None = None,
                    point_table: Path | None = None, point_selection: Path | None = None,
                    pa_producer_handoffs: list[tuple[Path,Path]] | None = None,
                    solver_numerics_contract: Path | None = None,
                    existing_products: Mapping[str, Any] | None = None,
                    artifact_store: ArtifactStore, context: ExecutionContext) -> dict[str,Any]:
    """Ordinary A/P/B composition; every native action has its own existing owner/product."""
    from msplatform.applications.oa_two_zone_comsol import solve_two_zone_model
    from msplatform.applications.oa_two_zone_simion import evaluate_two_zone_simion

    layout = load_json(layout_reference_path.resolve(strict=True))
    with ExitStack() as held, guard_native_source(layout, expected_kind="simion_layout_template",
                             expected_artifact_root=artifact_store.root, artifact_store=artifact_store):
        materials = prepare_design_materials(request_path,run_id,particle_source_seed=particle_source_seed,
            layout_reference_path=layout_reference_path,
            science_root=science_root,artifact_project_root=artifact_project_root,
            point_table=point_table,point_selection=point_selection,
            solver_numerics_contract=solver_numerics_contract)
        executable = simion_executable.resolve(strict=True)
        configured = context.tools.get("simion")
        if configured is not None and configured.resolve() != executable:
            raise ValueError("explicit SIMION executable differs from the execution context")
        context = replace(context,tools={**context.tools,"simion":executable})
        for name,record in materials.items():
            verify_record("OA input "+name,record)
        reused = (_hold_point_products(held, existing_products, materials=materials, artifact_store=artifact_store,
                                       pa_producer_handoffs=pa_producer_handoffs) if existing_products is not None else {})
        products = {role: product.reference for role, product in reused.items()}
        cap=(load_json(Path(materials['point_selection']['path']))['resource_budget']['stage_wall_clock_seconds']
             if 'point_selection' in materials else None)
        if cap is not None:
            for action in ('solve_oa_two_zone','evaluate_oa_two_zone_simion'):
                policy,_=read_stage_policy(context,action)
                if policy['limits']['wall_clock_seconds']>cap:
                    raise ValueError('deployed '+action+' wall clock exceeds the midgrid cap')
        def submit(operation, request, action):
            if cap is None:
                return operation(request,context=context,artifact_store=artifact_store)
            policy,authority=read_stage_policy(context,action)
            if policy['limits']['wall_clock_seconds']>cap:
                raise ValueError('deployed '+action+' wall clock exceeds the midgrid cap')
            with guarded_file_identity(authority['path'],expected_bytes=authority['bytes'],expected_sha256=authority['sha256']):
                return operation(request,context=context,artifact_store=artifact_store)
        try:
            current_operation="comsol"
            comsol = reused.get('comsol_solution') or submit(solve_two_zone_model, OaTwoZoneComsolRequest(load_json(Path(materials["resolved_contract"]["path"])),
                load_json(Path(materials["analysis_contract"]["path"])),materials["source_ion"],
                materials["source_validation"],particle_source_seed),'solve_oa_two_zone')
            products["comsol_solution"] = comsol.reference
            if comsol.producer["status"] != "success":
                return dict(status="failed",failure_operation="comsol",products=products,
                            assessment="inconclusive",performance_claim_allowed=False)
            with guard_native_source(comsol.reference,expected_kind="oa_two_zone_saved_model",
                    expected_artifact_root=artifact_store.root,artifact_store=artifact_store,
                    require_registered_stage=True):
                current_operation="simion"
                simion = reused.get('simion_transport') or submit(evaluate_two_zone_simion, OaTwoZoneSimionEvaluationRequest(
                    **{name:materials[name] for name in ("resolved_contract","baseline","source_ion","source_validation")},
                    layout_reference=load_json(Path(materials["template_reference"]["path"])), particle_seed=particle_source_seed,
                    pa_producer_handoffs=tuple(pa_producer_handoffs or ()),
                    handoff_artifact_root=artifact_store.root if pa_producer_handoffs else None),
                    'evaluate_oa_two_zone_simion')
                products["simion_transport"] = simion.reference
                with guard_native_source(simion.reference,expected_kind="oa_two_zone_simion_evaluation",
                        expected_artifact_root=artifact_store.root,artifact_store=artifact_store,
                        require_registered_stage=True):
                    current_operation="functional_acceptance"
                    functional = assess_transport_files(TransportAcceptanceRequest(simion.data_path("transport_summary"),
                        simion.data_path("source"),simion.data_path("particles"),100,8,comsol.data_path("source")))
        except BaseException as error:
            error.published_products=dict(products)
            error.add_note("OA failure operation: "+current_operation)
            raise
        return dict(assessment="structural_comparison",
            acceptance_scope="structural_build_and_contract",performance_claim_allowed=False,
            recorded_release_modified=False,products=products,**functional)
