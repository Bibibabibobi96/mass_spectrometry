"""Calculate STEP geometry and inspect an existing published artifact."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from msplatform.assembly.model import Assembly
from msplatform.components.model import ResolvedComponent
from msplatform.contracts.machine_contracts import ContractError
from msplatform.results import artifacts as artifact_reader

if TYPE_CHECKING:
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.execution.context import ExecutionContext


@dataclass(frozen=True)
class FrozenCadAssembly:
    """Explicit CAD-only target backed by an admitted neutral Store asset."""

    asset_id: str
    geometry_kind: str


@dataclass(frozen=True)
class CadExportRequest:
    """Select existing resolved geometry and the explicit STEP options."""

    assembly: Assembly | ResolvedComponent | FrozenCadAssembly
    format: str
    options: Mapping[str, Any]


@dataclass(frozen=True)
class CadInspectionRequest:
    """Select an existing geometry product and explicit cold-read probes."""

    result: OpenedArtifact | Mapping[str, Any]
    checks: Mapping[str, Any]


def inspect_cad(request: CadInspectionRequest) -> dict[str, Any]:
    """Independently cold-read published STEP data; no export, owner or viewer."""
    import json
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.adapters.cadquery.step import inspect_assembly_step
    result, checks = request.result, request.checks
    source = (result if isinstance(result, OpenedArtifact) and result.verify_product_record() is not None
              else artifact_reader.open_artifact(result, expected_kind="cad_geometry"))
    if source.kind != "cad_geometry" or not isinstance(checks, Mapping) or set(checks) != {"schema_version", "kind", "probes"}:
        raise ContractError("STEP inspection requires explicit current checks and cad_geometry")
    if type(checks['schema_version']) is not int or checks['schema_version'] != 1 or checks['kind'] not in {'physical_solids_step_v1', 'exchange_geometry_step_v1'} or not isinstance(checks['probes'],(list,tuple)):
        raise ContractError("unsupported STEP inspection checks")
    report = json.loads(source.data_path('report').read_text(encoding='utf-8-sig'))
    representation = report['projection'].get('representation')
    if checks['kind'] != f'{representation}_step_v1':
        raise ContractError('STEP checks do not match the published representation')
    for key, report_key in (('step','step_record'),('assembly_snapshot','snapshot_record'),('export_options','options_record')):
        source.data_path(key)
        actual, declared = source.data_records[key], report[report_key]
        if actual['bytes'] != declared['bytes'] or actual['sha256'].upper() != declared['sha256'].upper():
            raise ContractError("STEP report content identity differs from the published data")
    snapshot = json.loads(source.data_path('assembly_snapshot').read_text(encoding='utf-8-sig'))
    options = json.loads(source.data_path('export_options').read_text(encoding='utf-8-sig'))
    if report['projection']['options'] != options:
        raise ContractError("STEP report options differ from its frozen input")
    if "export_request" in source.data_records:
        from msplatform.applications.cad_execution import read_step_projection
        carrier = json.loads(source.data_path("export_request").read_text(encoding="utf-8-sig"))
        source_projection = read_step_projection(carrier, snapshot=snapshot, options=options,
            filename=Path(source.data_records["step"]["path"]).name, representation=representation,
            snapshot_record=source.data_records["assembly_snapshot"], options_record=source.data_records["export_options"])
    else:
        from msplatform.applications.cad_projection import resolve_step_projection
        source_projection = resolve_step_projection(snapshot, representation=representation, options=options)
    neutral = ({key: source.data_path('neutral_' + key) for key in source_projection['neutral_members']}
               if source_projection['neutral_members'] else None)
    inspection = inspect_assembly_step(source.data_path('step'), source_projection=source_projection, export_report=report,
                                       neutral_paths=neutral,
                                       probes=copy.deepcopy(checks['probes']))
    inspection.update(cad_reference=source.reference, producer=source.producer, checks=copy.deepcopy(dict(checks)))
    return inspection


def _validate_step_export_options(target: Assembly | ResolvedComponent, format: str,
                                  options: Mapping[str, Any]) -> dict:
    """One pure option boundary shared by STEP planning and actual export."""
    from msplatform.adapters.cadquery.step import STEP_REPRESENTATIONS, step_export_filename
    if not isinstance(target, (Assembly, ResolvedComponent)) or format != "step":
        raise ContractError("export_cad requires a resolved Component or Assembly and the supported step format")
    if not isinstance(options, Mapping) or not isinstance(options.get('representation'), str) or options['representation'] not in STEP_REPRESENTATIONS:
        raise ContractError("STEP options require a supported representation and explicit write_pcurves/precision_mode")
    options = dict(options)
    if isinstance(target, ResolvedComponent):
        options.setdefault('name', target.provider_id)
    try:
        step_export_filename({key: value for key, value in options.items() if key != 'representation'})
        return options
    except ValueError as error:
        raise ContractError(str(error)) from error


def plan_step_export(assembly: Assembly | ResolvedComponent, *, format: str, options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate complete STEP projection before admission without CAD or I/O."""
    snapshot, options, projection = _step_export_plan(assembly, format=format, options=options)
    return dict(snapshot=snapshot, options=options, **{key: projection[key]
        for key in ('filename', 'members', 'names', 'root_name')})


def _step_export_plan(assembly, *, format, options):
    from msplatform.applications.cad_projection import resolve_step_projection
    options = _validate_step_export_options(assembly, format, options)
    if isinstance(assembly, ResolvedComponent):
        interface = assembly.assembly_interface
        instance = interface.get('component_id')
        if not isinstance(instance, str) or not instance:
            raise ContractError('STEP requires a current Component interface with component_id')
        snapshot = dict(cad_target='component', provider_id=assembly.provider_id,
            composition_plan=dict(components={instance: interface}, scope=dict(instance_ids=[instance])),
            components_resolved={instance: assembly.resolved_design},
            components_source={instance: assembly.source_design})
    else:
        snapshot = dict(composition_plan=assembly.composition_plan, components_resolved=assembly.components_resolved,
                        components_source=assembly.components_source)
    projection = resolve_step_projection(snapshot, representation=options['representation'],
        options={key: value for key, value in options.items() if key != 'representation'})
    return snapshot, options, projection


def run_cad_export(request: CadExportRequest, *, context: ExecutionContext,
                   artifact_store=None) -> OpenedArtifact:
    if not isinstance(request.assembly, FrozenCadAssembly):
        return _run_cad_export(request, context=context, artifact_store=artifact_store)
    if artifact_store is None:
        raise ContractError('Frozen engineering CAD export requires its explicit ArtifactStore')
    from msplatform.applications.cad_engineering import claim_frozen_cad_assembly
    with claim_frozen_cad_assembly(artifact_store, request.assembly) as (snapshot, paths):
        return _run_cad_export(request, context=context, artifact_store=artifact_store,
                               frozen_snapshot=snapshot, neutral_sources=paths)


def _run_cad_export(request: CadExportRequest, *, context: ExecutionContext,
                    artifact_store=None, frozen_snapshot=None, neutral_sources=None) -> OpenedArtifact:
    """Publish an independent STEP without solver, source, field or GUI actions.

    The selected context Python must have this distribution and cad-step extra
    installed. Optional options["name"] is the file stem and STEP root display
    name; omitted it preserves assembly.step. Engineering/retention policy is
    explicit, as for native geometry.
    """
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.applications.cad_execution import execute_cad_export
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy

    options = request.options
    if isinstance(options, Mapping):
        options = copy.deepcopy(dict(options))
    if frozen_snapshot is None:
        snapshot, options, projection = _step_export_plan(request.assembly, format=request.format, options=options)
    else:
        from msplatform.applications.cad_projection import resolve_step_projection
        if request.format != 'step' or not isinstance(options, dict):
            raise ContractError('Frozen engineering CAD requires explicit STEP options')
        projection = resolve_step_projection(frozen_snapshot, representation=options.get('representation'),
            options={key: value for key, value in options.items() if key != 'representation'})
        snapshot = frozen_snapshot
    filename = projection['filename']
    stage, authority = read_stage_policy(context, "export_cad", required_roles=("solver_native_binary",))
    if stage.get("runtime"):
        raise ContractError("The STEP exporter has no additional runtime mode")
    if artifact_store is None:
        from msplatform.execution.owner import current_managed_native_store
        if current_managed_native_store() is None:
            raise ContractError('CAD export requires an explicit ArtifactStore or protected parent scope')
    source = file_record(Path(execute_cad_export.__code__.co_filename).resolve(), "required_evidence")
    snapshot_sources = []
    if "cad_target" not in snapshot:
        from msplatform.assembly import factory, resolve_assembly
        snapshot_sources = [file_record(Path(module.__file__), "required_evidence")
                            for module in (factory, resolve_assembly)]
    result = run_managed_stage(context,
        descriptor=dict(project="instrument_assembly", mode="cad_only", software=["CadQuery", "OCCT"]),
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__build__cad__assembly-" + uuid4().hex[:12],
        payload=dict(action="export_cad", assembly=snapshot, options=copy.deepcopy(dict(options)), stage_policy=stage),
        committed_new_bytes=stage["limits"]["transient_run_directory_bytes"], commitment_inputs=[authority, *snapshot_sources],
        retention=stage["artifact_retention"], expected_operation_ids=("export_step",),
        operation_dependencies={"export_step": ()},
        action=partial(execute_cad_export, snapshot=snapshot, representation=options["representation"], projection=projection,
            options={name: options[name] for name in ("write_pcurves", "precision_mode", "name") if name in options}, limits=stage["limits"],
            **({'neutral_sources': neutral_sources} if neutral_sources else {})),
        action_record=source, completion_api=no_particle_batch_completion_api,
        expected_relative_paths=("results/" + filename, "results/cad_export_report.json"),
        **({'artifact_store': artifact_store} if artifact_store is not None else {}))
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "cad_geometry"}, expected_kind="cad_geometry")
