"""Orchestrate COMSOL trace stages through existing source claims and cache callbacks."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from msplatform.adapters.comsol import geometry_execution
from msplatform.adapters.comsol.assembly_trace_inputs import compile_comsol_inputs
from msplatform.assembly.model import Assembly
from msplatform.contracts.machine_contracts import ContractError
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact


def build_geometry(assembly: Assembly, *, outer_box_mm: Mapping[str, Sequence[float]],
                   geometry_validation: Mapping[str, float], context: ExecutionContext,
                   artifact_store=None) -> OpenedArtifact:
    """Build and cold-reopen native geometry without physics or mesh.

    Outer-box coordinates and position sanity are in mm; normal sanity is
    dimensionless. Sanity samples do not establish whole-face accuracy.
    """
    from msplatform.adapters.comsol.assembly_native_scope import require_supported_assembly
    require_supported_assembly(assembly)
    request = geometry_execution.resolve_geometry_request(assembly, outer_box_mm=outer_box_mm, geometry_validation=geometry_validation)
    snapshot, projection, validation = request['assembly'], request['projection'], request['validation']
    from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
    from msplatform.io.executable_files import missing_executable_files

    missing = missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ContractError('COMSOL geometry requires explicit available tool: ' + ', '.join(missing))
    stage, authority = read_stage_policy(context, 'build_comsol_geometry', required_roles=('solver_native_binary',))
    if stage.get('runtime'):
        raise ContractError('COMSOL geometry has no additional runtime overrides')
    if artifact_store is None:
        from msplatform.execution.owner import current_managed_native_store
        if current_managed_native_store() is None:
            raise ContractError('COMSOL geometry requires an explicit ArtifactStore or protected parent scope')
    result = run_managed_stage(context,
        descriptor=dict(project='instrument_assembly', mode='geometry_only', software=['COMSOL', 'MATLAB']),
        run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__build__comsol__geometry-' + uuid4().hex[:12],
        payload=dict(action='build_comsol_geometry', assembly=snapshot, projection=projection,
                     geometry_validation=validation, stage_policy=stage),
        committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[
            authority, file_record(Path(geometry_execution.__file__).resolve(), 'required_evidence')
        ],
        retention=stage['artifact_retention'], expected_operation_ids=('build_geometry', 'reopen_geometry'),
        operation_dependencies={'reopen_geometry': ['build_geometry']},
        action=partial(geometry_execution.execute_geometry, projection=projection, validation=validation, limits=stage['limits']),
        action_record=file_record(Path(__file__).resolve(), 'required_evidence'), use_short_execution_path=True,
        completion_api=no_particle_batch_completion_api, **({'artifact_store': artifact_store} if artifact_store is not None else {}))
    return open_artifact({'manifest': result['manifest'], 'product_id': 'geometry'}, expected_kind='geometry_artifact')


def compile_trace_requirements(inputs, instrument, particles):
    """Project the selected tracing science into the COMSOL input codec."""
    compiled = compile_comsol_inputs(instrument, particles, composition=inputs["composition"],
        drive=inputs["drive"], physics=inputs["physics"], numerics=inputs["numerics"],
        release=inputs["resolved_release"], recording=inputs["recording"], species=inputs["species"])
    if inputs.get("field_source", {}).get("reference") is not None and compiled["field_study"] != "transient":
        raise ValueError("explicit COMSOL OFF/ON field reference requires a varying timed pulse")
    return compiled


def run_comsol_stages(inputs: dict, instrument: Any, particles: Any, *, context: Any,
                      invoke: Any, stage_cache: Any, implementation: dict,
                      epoch_record: dict) -> tuple[Any, dict]:
    """Run native stages through the caller's existing claims and cache lifecycle.

    ``stage_cache(name, key, kind, produce)`` returns a claimed artifact and
    receipt. A new drive traces from its own prepared model; a requested
    solved basis uses only its explicitly frozen OFF/ON products.
    """
    from msplatform.adapters.comsol.assembly_electrostatic_model import prepare_model
    from msplatform.adapters.comsol.assembly_particle_tracing import (
        direct_assembly_mesh_policy, prepare_assembly_pulse, trace_assembly_pulse, trace_prepared_assembly_pulse,
    )
    from msplatform.assembly.detector_surface import resolve_detector_surface
    from msplatform.io.file_identity import canonical_json_sha256

    prepared = compile_trace_requirements(inputs, instrument, particles)
    detector_face = resolve_detector_surface(instrument, prepared['projection']['members'])
    receipts = {}
    declared = inputs['field_source'].get('reference')
    trace_inputs = {key: prepared[key] for key in ('pulse_groups', 'drive', 'source', 'numerics',
                                                    'birth_validation', 'observation_times_us')}
    trace_options = {key: value for key, value in trace_inputs.items() if key != 'birth_validation'}
    validation = prepared['birth_validation']
    if declared is None:
        mesh_limit, mesh_authority = direct_assembly_mesh_policy(context)
        geometry_key = canonical_json_sha256({'stage': 'comsol_geometry', 'projection': prepared['projection'],
                                              'validation': prepared['geometry']['geometry_validation'], 'implementation': implementation})
        geometry, receipts['geometry'] = stage_cache('geometry', geometry_key, 'geometry_artifact',
            lambda: invoke(lambda: build_geometry(instrument, context=context, **prepared['geometry'])))
        model_key = canonical_json_sha256({'stage': 'comsol_model', 'geometry': geometry_key,
                                           'request': prepared['requests']['off'], 'implementation': implementation})
        model, receipts['model'] = stage_cache('model', model_key, 'prepared_model',
            lambda: invoke(lambda: prepare_model(geometry, request=prepared['requests']['off'], context=context)))
        if model.reference['product_id'] != 'model':
            raise ValueError('COMSOL model cache must reference its prepared model product')
        trace_key = canonical_json_sha256({'stage': 'comsol_prepared_particle_v2',
            'model_manifest_sha256': model.reference['manifest']['sha256'],
            'maximum_mesh_elements': mesh_limit, 'mesh_policy_sha256': mesh_authority['sha256'],
            'field_study': prepared['field_study'], 'waveforms': prepared['native_electrode_voltages'],
            'inputs': trace_inputs, 'epoch_sha256': epoch_record['sha256'], 'implementation': implementation})
        trajectory, receipts['trace'] = stage_cache('trace', trace_key, 'trajectory_result',
            lambda: invoke(lambda: trace_prepared_assembly_pulse(instrument, model.reference,
                detector_face=detector_face, projection=prepared['projection'], off_request=prepared['requests']['off'],
                on_request=prepared['requests']['on'], native_electrode_voltages=prepared['native_electrode_voltages'],
                epoch_record=epoch_record, context=context,
                **trace_options, **validation)))
        return trajectory, receipts
    reference = declared['reference']
    if reference.get('product_id') != 'background':
        raise ValueError('explicit COMSOL field reference must select background')
    basis_key = canonical_json_sha256({'stage': 'comsol_explicit_basis',
        'manifest_sha256': reference['manifest']['sha256'], 'product_id': 'background',
        'projection': prepared['projection'], 'requests': prepared['requests']})
    background, receipts['basis'] = stage_cache('basis_reference', basis_key, 'field_solution',
        lambda: open_artifact(reference, expected_kind='field_solution'))
    receipts['basis']['execution_kind'] = 'explicit_reference_validation'
    if background.reference['product_id'] != 'background':
        raise ValueError('COMSOL basis cache must reference its background product')
    if background.reference != reference:
        raise ValueError('COMSOL field cache differs from the explicitly declared reference')
    on_key = canonical_json_sha256({'stage': 'comsol_basis_on', 'basis': basis_key})
    on, receipts['basis_on'] = stage_cache('basis_on_reference', on_key, 'field_solution',
        lambda: open_artifact({'manifest': background.reference['manifest'], 'product_id': 'on'}, expected_kind='field_solution'))
    receipts['basis_on']['execution_kind'] = 'explicit_reference_validation'
    if on.reference['product_id'] != 'on' or on.reference['manifest']['sha256'] != background.reference['manifest']['sha256']:
        raise ValueError('COMSOL ON product must share the protected basis manifest')
    plan = prepare_assembly_pulse(instrument, background, on, detector_face=detector_face,
        pulse_groups=prepared['pulse_groups'],
        drive=prepared['drive'], source=prepared['source'], numerics=prepared['numerics'],
        observation_times_us=prepared['observation_times_us'])
    if (plan['background']['projection'] != prepared['projection'] or plan['on']['projection'] != prepared['projection']
            or plan['background']['request'] != prepared['requests']['off'] or plan['on']['request'] != prepared['requests']['on']):
        raise ValueError('COMSOL basis geometry or workpoints differ from the frozen trace input')
    trace_key = canonical_json_sha256({'stage': 'comsol_particle', 'basis': basis_key, 'inputs': trace_inputs,
                                       'epoch_sha256': epoch_record['sha256'], 'implementation': implementation})
    trajectory, receipts['trace'] = stage_cache('trace', trace_key, 'trajectory_result',
        lambda: invoke(lambda: trace_assembly_pulse(instrument, background.reference, on.reference,
            detector_face=detector_face, pulse_groups=prepared['pulse_groups'], drive=prepared['drive'], source=prepared['source'],
            numerics=prepared['numerics'], observation_times_us=prepared['observation_times_us'],
            epoch_record=epoch_record, context=context, **validation)))
    return trajectory, receipts
