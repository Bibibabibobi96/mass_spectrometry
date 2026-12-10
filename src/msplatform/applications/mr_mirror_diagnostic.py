"""Admit a bounded same-Store fixed-mirror proposal for native diagnostics.

The paired response basis is not a flown field. Admission and materialization
do not grant native or scientific qualification.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
import math
from pathlib import Path
import os
import sys
import time

from msplatform.applications.mr_condition_sources import (
    absolute_stage_record, enter_native_stage, registered_native_manifest_record, same_stage_record,
)
from msplatform.applications.mr_exact_k import load_managed_exact_k_operating_point
from msplatform.applications.mr_field_execution import (
    _admit_mirror_response_member, hold_sampled_mirror_response_pair,
)
from msplatform.applications.mr_initial_field import compile_mirror_response_request
from msplatform.components.multi_reflection_tof.physical_model import derive_mirror_voltage_bounds
from msplatform.execution.stage_sources import guard_source_file
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import record_path


def _proposal_voltages(proposal: Mapping, *, response_record: Mapping,
                       physical_record: Mapping, exact_record: Mapping,
                       lower: tuple, upper: tuple) -> list[float]:
    """Check explicit proposal identity and the frozen model's physical envelope."""
    required = {'schema_version', 'role', 'response_manifest', 'physical_model',
                'exact_k_manifest', 'mirror_voltages_v'}
    if (not isinstance(proposal, Mapping) or set(proposal) != required
            or type(proposal['schema_version']) is not int or proposal['schema_version'] != 1
            or proposal['role'] != 'mr_mirror_native_voltage_proposal'):
        raise ValueError('Native mirror proposal must use its closed explicit schema')
    for key, expected in (('response_manifest', response_record),
                          ('physical_model', physical_record), ('exact_k_manifest', exact_record)):
        actual = proposal[key]
        if not isinstance(actual, Mapping) or not same_stage_record(actual, expected):
            raise ValueError('Native mirror proposal differs from its guarded ' + key)
    values = proposal['mirror_voltages_v']
    if (not isinstance(values, list) or len(values) != 5
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)
            or values[0] != 0 or len(lower) != 4 or len(upper) != 4
            or any(not lo <= value <= hi for value, lo, hi in zip(values[1:], lower, upper, strict=True))):
        raise ValueError('Native mirror proposal exceeds its grounded voltage envelope')
    return list(map(float, values))


def _hold_member_geometry(manifest, hold):
    record = manifest['inputs']['resolved_geometry']
    # Select the unique output if this same record was also declared as input.
    # The source guard still checks its sealed identity and rejects duplicates.
    hold([record], outputs_only=record in manifest['outputs'])
    return record


def _hold_proposal_sources(held: ExitStack, store, *, response_manifest: Path, proposal_path: Path):
    """Hold the real same-Store sample, its exact B--E producers and proposal.

    Sampled values are reopened only as diagnostic source identity; no sample
    resolution or result is promoted into physical or native qualification.
    """
    sample_record = registered_native_manifest_record(store, str(response_manifest))
    _, sample, _, _, _ = enter_native_stage(
        held, store, sample_record, mode='mirror_paired_response_samples', ready=True)
    if sample.get('project') != 'multi_reflection_tof':
        raise ValueError('Native mirror sample belongs to another project')
    sources, _, _, _, _ = hold_sampled_mirror_response_pair(held, store, response_manifest=response_manifest)
    run_root = Path(sample_record['path']).parent
    source_record = absolute_stage_record(sample['inputs']['source_request'], run_root)
    current_source = guard_source_file(held, Path(source_record['path']))
    if not same_stage_record(source_record, current_source):
        raise ValueError('Native mirror source request differs from the held sample')
    source = load_json_object(Path(source_record['path']))
    sampling = load_json_object(Path(sources['sampling_plan']['path']))
    original_source_record = sampling.get('source_request')
    if not isinstance(original_source_record, Mapping) or not same_stage_record(original_source_record, source_record):
        raise ValueError('Native mirror sampling plan differs from its guarded source request')
    for key in ('physical_model', 'numerical_contract', 'exact_k_manifest'):
        if not same_stage_record(source[key], sources[key]):
            raise ValueError('Native mirror sample/source identity differs: ' + key)
    exact_record = registered_native_manifest_record(store, sources['exact_k_manifest']['path'])
    enter_native_stage(held, store, exact_record, mode='analytic_mirror_exact_k_operating_point', ready=True)
    physical_record = sources['physical_model']
    model = read_current_physical_model(Path(physical_record['path'])).document
    point = load_managed_exact_k_operating_point(Path(exact_record['path']), Path(physical_record['path']))
    lower, upper = derive_mirror_voltage_bounds(model, selected_center_v=point.axial_energy_per_charge_v)
    proposal_record = guard_source_file(held, proposal_path)
    voltages = _proposal_voltages(load_json_object(Path(proposal_record['path'])), response_record=sample_record,
                                  physical_record=physical_record, exact_record=exact_record,
                                  lower=lower, upper=upper)
    plans = compile_mirror_response_request(source)['plans']
    members, member_records, sidecars, descriptors = {}, {}, {}, {}
    geometry_record = None
    for group in ('B', 'C', 'D', 'E'):
        recorded = absolute_stage_record(sample['inputs']['member_' + group], run_root)
        registered = registered_native_manifest_record(store, recorded['path'])
        if not same_stage_record(recorded, registered):
            raise ValueError('Native mirror member differs from the sealed sample: ' + group)
        member, descriptor = _admit_mirror_response_member(
            held, store, registered, group=group, expected=plans[group], source=source,
            source_record=original_source_record)
        members[group], member_records[group] = member, registered
        recorded_descriptor = absolute_stage_record(sample['inputs']['member_descriptor_' + group], run_root)
        if not same_stage_record(recorded_descriptor, descriptor):
            raise ValueError('Native mirror descriptor differs from the sealed sample: ' + group)
        descriptors[group] = recorded_descriptor
        _, manifest, _, _, hold = enter_native_stage(
            held, store, registered, mode='mirror_response_field_provider', ready=True)
        root = Path(registered['path']).parent
        raw_geometry = manifest['inputs']['resolved_geometry']
        geometry = absolute_stage_record(raw_geometry, root)
        if Path(geometry['path']) != Path(member['geometry_authority_path']):
            raise ValueError('Native mirror geometry escapes its sealed producer: ' + group)
        _hold_member_geometry(manifest, hold)
        if load_json_object(Path(geometry['path'])) != plans[group]['resolved_geometry']:
            raise ValueError('Native mirror geometry differs from the compiled source: ' + group)
        if geometry_record is None:
            geometry_record = geometry
        elif (geometry['bytes'], geometry['sha256'].upper()) != (
                geometry_record['bytes'], geometry_record['sha256'].upper()):
            raise ValueError('Native mirror response geometries differ: ' + group)
        sidecars[group] = {}
        for label, pa in member['regional_pa_records'].items():
            surface = Path(str(record_path(pa, base_dir=root)) + '-surf')
            rows = [row for row in manifest['outputs']
                    if record_path(row, base_dir=root) == surface]
            if len(rows) > 1 or (not rows and surface.exists()):
                raise ValueError('Native mirror surface is not uniquely sealed: ' + group + '/' + label)
            if rows:
                hold(rows, outputs_only=True)
                sidecars[group][label] = absolute_stage_record(rows[0], root)
    return dict(response_record=sample_record, proposal_record=proposal_record, source_record=source_record,
                sources=sources, model=model, point=point, voltages=voltages,
                members=members, member_records=member_records, descriptors=descriptors,
                geometry_record=geometry_record, sidecars=sidecars)


def _materialization_bytes(members: Mapping, sidecars: Mapping) -> int:
    """Count one retained B-sized output set, including its sealed sidecars."""
    if not isinstance(members, Mapping) or not isinstance(sidecars, Mapping):
        raise ValueError('Native mirror materialization requires held inputs')
    try:
        records = members['B']['regional_pa_records']
        surfaces = sidecars['B']
    except (KeyError, TypeError) as error:
        raise ValueError('Native mirror baseline inventory is missing') from error
    if (not isinstance(records, Mapping) or not records or not isinstance(surfaces, Mapping)
            or set(surfaces) - set(records)):
        raise ValueError('Native mirror baseline inventory differs')
    sizes = [item.get('bytes') for item in (*records.values(), *surfaces.values())
             if isinstance(item, Mapping)]
    if (len(sizes) != len(records) + len(surfaces)
            or any(type(size) is not int or size <= 0 for size in sizes)):
        raise ValueError('Native mirror baseline requires exact positive file sizes')
    return sum(sizes)


def _period_probe(prepared: Mapping, field_record: Mapping) -> dict:
    """Prepare nine explicit native probes with a labeled 1-D theory reference.

    These are diagnostic particles at a synthetic zero epoch, never the OA
    mother population. Native measured slopes own the later physical gate.
    """
    from dataclasses import replace
    from msplatform.components.multi_reflection_tof.mirror_l0 import (
        reduced_period, three_point_normalized_period_slopes_per_v,
    )
    from msplatform.components.multi_reflection_tof.mirror_period_comparison import (
        build_period_probe_contract, load_exact_k_point,
    )
    from msplatform.components.multi_reflection_tof.physical_model import derive_operating_energy_envelope

    model, point = prepared['model'], prepared['point']
    species = model['particle_source']['species']
    if species['charge_e'] != 1:
        raise ValueError('Native mirror diagnostic requires the declared singly charged species')
    energies = derive_operating_energy_envelope(
        model, selected_center_v=point.axial_energy_per_charge_v).mirror_energy_nodes_v
    requirements = model['mirror']['theory_requirements']
    step = requirements['global_l0_search_profile']['period_slope_derivative_step_v']
    source = load_exact_k_point(Path(prepared['sources']['exact_k_manifest']['path']).parent)
    # The same frozen mass and charge define the unit conversion; the current
    # voltage proposal is applied to the original ideal design separately.
    scale = (source['point']['mirror_full_two_mirror_period_T0_us_for_declared_mass'] /
             reduced_period(point.axial_energy_per_charge_v, point.design))
    design = replace(point.design, electrode_voltages_v=tuple(prepared['voltages']),
                     terminal_electrode_voltage_v=(prepared['voltages'][-1]
                         if point.design.terminal_electrode_plane_z_mm is not None else None))
    samples = sorted({center + offset * step for center in energies for offset in (-1, 0, 1)})
    return build_period_probe_contract(
        energy_centers_ev=list(energies), derivative_step_ev=step,
        nominal_energy_ev=point.axial_energy_per_charge_v,
        particle_mass_th=species['mass_th'], particle_charge_e=species['charge_e'],
        probe_y_mm=requirements['real_3d_l0_voltage_family_profile']['axis_probe_y_mm'],
        mirror_voltages_v=prepared['voltages'],
        theory_periods_us=[scale * reduced_period(energy, design) for energy in samples],
        theory_normalized_period_slopes_per_v=list(three_point_normalized_period_slopes_per_v(design, energies, step)),
        source_records=dict(physical_model=prepared['sources']['physical_model'],
            exact_k_manifest=prepared['sources']['exact_k_manifest'], response_manifest=prepared['response_record'],
            voltage_proposal=prepared['proposal_record'], field_manifest=field_record),
        source_particle_id=1, time_of_birth_us=0.)


def _hold_prepared_field(held: ExitStack, store, *, manifest_path: Path, prepared: Mapping):
    """Cold-open one exact stopped composition without redoing materialization."""
    from msplatform.applications.mr_condition_sources import stage_output
    from msplatform.adapters.simion.mr_static_field import plan_paired_mirror_composition

    record = registered_native_manifest_record(store, str(manifest_path))
    _, manifest, _, _, hold = enter_native_stage(
        held, store, record, mode='paired_mirror_operating_field', ready=True)
    if manifest.get('project') != 'multi_reflection_tof':
        raise ValueError('Prepared mirror belongs to another project')
    field_record, field = stage_output(held, manifest, hold, 'paired_mirror_operating_field.json')
    if (field.get('schema_version') != 1 or field.get('role') != 'mrtof_paired_mirror_operating_field'
            or field.get('status') != 'prepared' or field.get('fly_authorized') is not False
            or field.get('qualification_passed') is not False
            or field.get('mirror_voltages_v') != prepared['voltages']
            or not same_stage_record(field.get('response_manifest'), prepared['response_record'])
            or not same_stage_record(field.get('voltage_proposal'), prepared['proposal_record'])
            or not same_stage_record(field.get('geometry_record'), prepared['geometry_record'])):
        raise ValueError('Prepared mirror differs from the held proposal or source')
    root = Path(record['path']).parent
    expected_plan = plan_paired_mirror_composition(prepared['members'], prepared['voltages'], root)
    windows = field.get('refinement_windows')
    if not isinstance(windows, list):
        raise ValueError('Prepared mirror requires ordered regional windows')
    levels = [('parent', field.get('parent'))]
    levels.extend((row.get('level_label'), row) for row in windows if isinstance(row, Mapping))
    if len(levels) != 1 + len(windows) or len({label for label, _ in levels}) != len(levels):
        raise ValueError('Prepared mirror regional identities differ')
    original = prepared['members']['B']
    expected_levels = [('parent', original['parent'])]
    expected_levels.extend((row['level_label'], row) for row in original['refinement_windows'])
    if [label for label, _ in levels] != [label for label, _ in expected_levels]:
        raise ValueError('Prepared mirror regional order differs from its producer')
    result_records = []
    for (label, level), (_, source) in zip(levels, expected_levels, strict=True):
        if not isinstance(level, Mapping) or level.get('grid') != source['grid']:
            raise ValueError('Prepared mirror grid differs from its source: ' + label)
        if label != 'parent' and any(level.get(key) != source.get(key)
                for key in ('name', 'level_label', 'parent_label', 'active_box_mm')):
            raise ValueError('Prepared mirror ownership differs from its source: ' + label)
        for key, path in (('pa', root / 'simion' / label /
                           ('c0_static.pa' if label == 'parent' else 'c0_local.pa')),
                          ('composition_receipt', root / 'results' / (label + '_composition_receipt.json'))):
            selected = absolute_stage_record(level.get(key), root)
            if Path(selected['path']) != path:
                raise ValueError('Prepared mirror member escapes its producer: ' + label)
            matches = [item for item in manifest['outputs'] if same_stage_record(item, selected, root)]
            if len(matches) != 1:
                raise ValueError('Prepared mirror member is not uniquely sealed: ' + label)
            hold(matches, outputs_only=True)
            result_records.append(selected)
        receipt = load_json_object(Path(level['composition_receipt']['path']))
        expected = expected_plan['levels'][label]['composition']
        expected_responses = expected['responses']
        actual_responses = receipt.get('responses')
        if (receipt.get('status') != 'PASS' or receipt.get('refine_performed') is not False
                or receipt.get('qualification_passed') is not False
                or receipt.get('formula') != 'BASE + sum(coefficient * response)'
                or receipt.get('baseline_flags_preserved') is not True
                or receipt.get('nonzero_response_flags_verified') is not True
                or receipt.get('base', {}).get('path') != expected['base_pa']
                or receipt.get('base', {}).get('bytes') != prepared['members']['B']['regional_pa_records'][label]['bytes']
                or receipt.get('output', {}).get('path') != level['pa']['path']
                or receipt.get('output', {}).get('bytes') != level['pa']['bytes']
                or not isinstance(actual_responses, list) or len(actual_responses) != len(expected_responses)
                or any(actual.get('path') != wanted['path'] or actual.get('coefficient') != wanted['coefficient']
                       or actual.get('payload_consumed') is not (wanted['coefficient'] != 0)
                       or actual.get('bytes') != prepared['members'][group]['regional_pa_records'][label]['bytes']
                       for group, actual, wanted in zip(('B', 'C', 'D', 'E'), actual_responses,
                                                        expected_responses, strict=True))):
            raise ValueError('Prepared mirror composition has no valid bounded receipt: ' + label)
        surface = level.get('surface')
        if (surface is not None) != (label in prepared['sidecars']['B']):
            raise ValueError('Prepared mirror surface presence differs: ' + label)
        if surface is not None:
            surface = absolute_stage_record(surface, root)
            if Path(surface['path']) != Path(str(level['pa']['path']) + '-surf'):
                raise ValueError('Prepared mirror surface escapes its PA: ' + label)
            source_surface = prepared['sidecars']['B'][label]
            if (surface['bytes'], surface['sha256'].upper()) != (
                    source_surface['bytes'], source_surface['sha256'].upper()):
                raise ValueError('Prepared mirror surface bytes differ from the sealed source: ' + label)
            matches = [item for item in manifest['outputs'] if same_stage_record(item, surface, root)]
            if len(matches) != 1:
                raise ValueError('Prepared mirror surface is not uniquely sealed: ' + label)
            hold(matches, outputs_only=True)
            result_records.append(surface)
    return dict(manifest=record, field_record=field_record, field=field, payload_records=result_records)


def _materialize_action(session, *, prepared, limits, code_records):
    """Produce one held fixed-voltage field; this stage authorizes no flight."""
    from msplatform.adapters.simion.mr_static_field import plan_paired_mirror_composition
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.stage_sources import declare_stage_payload
    from msplatform.io.manifest_records import file_record

    run = session.artifact_run_dir
    plan = plan_paired_mirror_composition(prepared['members'], prepared['voltages'], run)
    plan_path = session.declare_file(session.input_dir / 'paired_mirror_composition.json', 'required_evidence')
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(plan_path, plan, allow_nan=False, replace=False)
    plan_record = file_record(plan_path, 'required_evidence')
    sources = {'response_manifest': prepared['response_record'], 'proposal': prepared['proposal_record'],
               'source_request': prepared['source_record'], 'geometry': prepared['geometry_record'],
               **prepared['sources']}
    sources.update({'member_' + key: value for key, value in prepared['member_records'].items()})
    sources.update({'member_descriptor_' + key: value for key, value in prepared['descriptors'].items()})
    for group, member in prepared['members'].items():
        for label, record in member['regional_pa_records'].items():
            sources[f'pa_{group}_{label}'] = record
        for label, record in prepared['sidecars'][group].items():
            sources[f'surface_{group}_{label}'] = record
    sources = {key: dict(record, retention_role='required_evidence') for key, record in sources.items()}
    session.add_inputs(sources.items())
    session.add_input('paired_mirror_composition_plan', plan_record)
    session.add_inputs(('code:' + key, value) for key, value in code_records.items())
    outputs = {}
    for label in plan['execution_order']:
        pa = session.declare_file(run / 'simion' / label /
            ('c0_static.pa' if label == 'parent' else 'c0_local.pa'), 'solver_native_binary')
        pa.parent.mkdir(parents=True, exist_ok=True)
        if label in prepared['sidecars']['B']:
            session.declare_file(Path(str(pa) + '-surf'), 'solver_native_binary')
        receipt = session.declare_file(run / 'results' / (label + '_composition_receipt.json'), 'required_evidence')
        receipt.parent.mkdir(parents=True, exist_ok=True)
        outputs[label] = (pa, receipt)
    try:
        session.run_process('compose_paired_mirror', executable=session.context.python_executable,
            arguments=['-I', '-B', '-m', __name__, '--compose-worker', str(plan_path)],
            role='GATE', stage='theory_compute', limits=limits,
            immutable_input_records=[plan_record, *sources.values(), *code_records.values()])
        if not session.writers_stopped:
            raise ValueError('Native mirror composition writer has not stopped')
        levels = {}
        for label, (pa, receipt) in outputs.items():
            result = load_json_object(receipt)
            if (result.get('status') != 'PASS' or result.get('refine_performed') is not False
                    or result.get('qualification_passed') is not False
                    or Path(result['output']['path']) != pa):
                raise ValueError('Native mirror composition receipt differs: ' + label)
            levels[label] = dict(pa=file_record(pa, 'solver_native_binary'),
                composition_receipt=file_record(receipt, 'required_evidence'),
                grid=plan['levels'][label]['grid'])
            if label != 'parent':
                levels[label].update({key: plan['levels'][label][key]
                                      for key in ('name', 'level_label', 'parent_label', 'active_box_mm')})
            if label in prepared['sidecars']['B']:
                levels[label]['surface'] = file_record(Path(str(pa) + '-surf'), 'solver_native_binary')
        binding_path = session.declare_file(run / 'results/paired_mirror_operating_field.json', 'required_evidence')
        field = dict(schema_version=1, role='mrtof_paired_mirror_operating_field', status='prepared',
            fly_authorized=False, qualification_passed=False, geometry_record=prepared['geometry_record'],
            response_manifest=prepared['response_record'], voltage_proposal=prepared['proposal_record'],
            mirror_voltages_v=prepared['voltages'], parent=levels['parent'],
            refinement_windows=[levels[label] for label in plan['execution_order'] if label != 'parent'])
        write_json_atomic(binding_path, field, allow_nan=False, replace=False)
        return dict(status='success', summary=field, output_paths=declare_stage_payload(session),
                    required_output_paths=[binding_path, *(path for pair in outputs.values() for path in pair)],
                    retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        failure.failure_output_paths = declare_stage_payload(session)
        raise


def _compose_worker(plan_path: Path) -> None:
    """Run only the owner's immutable plan inside its existing managed stage."""
    from msplatform.adapters.simion.mr_static_field import compose_run
    from msplatform.execution.host_resource_python import ensure_heavy_entry

    if not os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN'):
        raise ValueError('Paired mirror composition requires its managed host grant')
    ensure_heavy_entry('msplatform.applications.mr_mirror_diagnostic')
    run = Path(os.environ['MASS_SPECTROMETRY_RUN_DIRECTORY']).resolve(strict=True)
    root = Path(os.environ['MASS_SPECTROMETRY_ARTIFACT_ROOT']).resolve(strict=True)
    plan_path = plan_path.resolve(strict=True)
    if (not run.is_relative_to(root / 'assets/native_stage')
            or plan_path != run / 'inputs/paired_mirror_composition.json'):
        raise ValueError('Paired mirror plan escapes its managed Store run')
    config = load_json_object(run / 'run_config.json')
    if (config.get('project') != 'multi_reflection_tof'
            or config.get('mode') != 'paired_mirror_operating_field'
            or config.get('run_id') != run.name
            or config.get('inputs', {}).get('paired_mirror_composition_plan') != str(plan_path)):
        raise ValueError('Paired mirror composition run identity differs')
    plan = load_json_object(plan_path)
    # The observed-process owner holds the sealed inputs for this operation.
    compose_run(plan, run)
    print('PAIRED_MIRROR_COMPOSITION=PASS', flush=True)


def _publish_materialized_field(prepared, *, context, artifact_store, run_id: str,
                                committed_new_bytes: int) -> dict:
    """Publish the prepared mirror as its own resumable, unqualified stage."""
    from functools import partial
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.inputs import resolve_python_module_sources
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy

    stage, policy = read_stage_policy(context, 'mr_paired_mirror_materialization',
                                      required_roles=('required_evidence', 'solver_native_binary'))
    limits = stage['limits']
    payload_bytes = _materialization_bytes(prepared['members'], prepared['sidecars'])
    overhead = stage.get('runtime', {}).get('materialization_overhead_bytes')
    if (type(overhead) is not int or overhead <= 0
            or type(committed_new_bytes) is not int
            or committed_new_bytes < payload_bytes + overhead
            or limits['compact_final_retained_bytes'] < payload_bytes + overhead
            or committed_new_bytes > limits['transient_run_directory_bytes']):
        raise ValueError('Mirror materialization commitment cannot cover the output and explicit stage overhead')
    with ExitStack() as held:
        modules = resolve_python_module_sources((
            'msplatform.applications.mr_mirror_diagnostic',
            'msplatform.applications.mr_condition_sources',
            'msplatform.applications.mr_field_execution',
            'msplatform.applications.mr_initial_field',
            'msplatform.applications.mr_exact_k',
            'msplatform.adapters.simion.mr_static_field',
            'msplatform.adapters.simion.standalone_pa_composition',
            'msplatform.components.multi_reflection_tof.physical_model',
        ))
        code = {name: guard_source_file(held, path) for name, path in modules.items()}
        assets = [artifact_store.native_run_status(Path(record['path']).parent.name)['asset_id']
                  for record in (prepared['response_record'], *prepared['member_records'].values())]
        with standalone_native_store(artifact_store, task_key='paired-mirror-field:' + run_id,
                                     budget=committed_new_bytes, required_assets=assets) as parent:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project='multi_reflection_tof', mode='paired_mirror_operating_field',
                                software=['Python 3.11', 'SIMION PA format']),
                run_id=run_id, payload=dict(response_manifest=prepared['response_record'],
                    voltage_proposal=prepared['proposal_record'], qualification='unqualified_diagnostic_field'),
                committed_new_bytes=committed_new_bytes,
                commitment_inputs=[policy, prepared['response_record'], prepared['proposal_record'],
                                   prepared['geometry_record'], *prepared['member_records'].values(), *code.values()],
                retention=stage['artifact_retention'], expected_operation_ids=('compose_paired_mirror',),
                operation_dependencies={}, action=partial(_materialize_action, prepared=prepared,
                    limits=limits, code_records=code), action_record=code[__name__],
                completion_api=no_particle_batch_completion_api)
            parent['reported_status'] = result['status']
        published = parent['published_path']
        return dict(result, store_run_id=parent['parent_run_id'],
                    store_run_path=str(published) if published is not None else None)


def _wire_binding(field: Mapping) -> dict:
    """Project held Store records into the regional native adapter's wire."""
    def level(row):
        value = {key: row[key] for key in ('grid',) if key in row}
        value['pa_path'] = row['pa']['path']
        for key in ('name', 'level_label', 'parent_label', 'active_box_mm'):
            if key in row:
                value[key] = row[key]
        if 'surface' in row:
            value['surface_record'] = row['surface']
        return value
    all_levels = [field['parent'], *field['refinement_windows']]
    return dict(schema_version=1, role=field['role'], mirror_voltages_v=field['mirror_voltages_v'],
                geometry_record=field['geometry_record'], parent=level(field['parent']),
                refinement_windows=[level(row) for row in field['refinement_windows']],
                materialization_receipts=[row['composition_receipt'] for row in all_levels])


def _write_evidence(session, path: Path, value: dict) -> Path:
    from msplatform.execution.recorded_file_removal import write_json_atomic
    path = session.declare_file(path, 'required_evidence')
    write_json_atomic(path, value, allow_nan=False, replace=False)
    return path


def _run_probe(session, *, label: str, probe: dict, binding: dict, trajectory: Mapping,
               maximum_flight: float, limits: Mapping, deadline: float,
               operation_ids: tuple, field_records: list) -> tuple[Path, Path]:
    """Run the frozen builder, cold verifier and flight once, retaining exact logs."""
    from msplatform.adapters.simion.oa_mr_trial import prepare_mirror_diagnostic_wire
    from msplatform.execution.powershell_action import unique_records
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record, freeze_file

    probe_dir = session.run_dir / 'simion' / label
    probe_dir.mkdir(parents=True, exist_ok=True)
    wire = prepare_mirror_diagnostic_wire(binding=binding, probe=probe,
        trajectory_profile=trajectory, maximum_flight_us=maximum_flight,
        run_directory=probe_dir, native_run_path=resource_path('native_run_path.lua'),
        workbench_directory=probe_dir)
    probe_path = _write_evidence(session, session.input_dir / (label + '_probe.json'), probe)
    records = [file_record(probe_path, 'required_evidence')]
    companions = {session.canonical_path(path) for path in wire['built_companions']}
    frozen_companions = {}
    def retain_prepared(path):
        target = session.canonical_path(path)
        if target in companions:
            frozen = session.declare_file(session.input_dir / (label + '_wire') /
                (str(len(frozen_companions)) + '_' + target.name), 'required_evidence')
            frozen.parent.mkdir(parents=True, exist_ok=True)
            freeze_file(target, frozen)
            record = file_record(frozen, 'required_evidence')
            frozen_companions[target] = record
        else:
            record = file_record(target, 'required_evidence')
        records.append(record)
    for path, text in wire['materializations'].items():
        target = session.declare_file(path, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError('Native mirror diagnostic input already exists: ' + str(target))
        target.write_text(text, encoding='utf-8', newline='\n')
        retain_prepared(target)
    for destination, source in wire['source_copies'].items():
        target = session.declare_file(destination, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(source), target)
        retain_prepared(target)
    session.declare_file(wire['workbench'], 'required_evidence')
    for destination in wire['built_companions']:
        session.declare_file(destination, 'required_evidence')
    session.add_inputs((label + '_wire_' + str(index), record) for index, record in enumerate(records))
    resources = [dict(record, retention_role='required_evidence') for record in wire['required_sources']]
    iob_records = []
    for phase in ('build', 'verify', 'fly'):
        operation = label + '_' + phase
        remaining = math.floor(deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError('Mirror diagnostic stage budget elapsed before ' + operation)
        bounded = dict(limits, wall_clock_seconds=min(limits['wall_clock_seconds'], remaining))
        if phase != 'build' and not iob_records:
            iob = session.canonical_path(wire['workbench'])
            if not iob.is_file():
                raise ValueError('Native mirror builder did not produce its declared workbench')
            iob_records.append(file_record(iob, 'required_evidence'))
            for destination in wire['built_companions']:
                target = session.canonical_path(destination)
                original = frozen_companions.get(target)
                if original is None:
                    raise ValueError('Native mirror builder lacks one frozen companion identity')
                if target.read_bytes() != Path(original['path']).read_bytes():
                    raise ValueError('Native mirror builder changed its frozen companion')
                iob_records.append(file_record(target, 'required_evidence'))
        session.run_process(operation, executable=session.context.tools['simion'],
            arguments=wire[phase + '_arguments'], role='SIMION',
            stage='fly' if phase == 'fly' else 'prepare', limits=bounded,
            immutable_input_records=unique_records([*records, *resources, *field_records, *iob_records]))
        ordinal = operation_ids.index(operation) + 1
        log = session.canonical_path(session.log_dir / f'operation_{ordinal:04d}.stdout.log')
        marker = {'build': 'REGIONAL_STATIC_TRACING_IOB=PASS',
                  'verify': 'REGIONAL_STATIC_TRACING_IOB_REOPEN=PASS'}.get(phase)
        if marker is not None and marker not in log.read_text(encoding='utf-8-sig'):
            raise ValueError('Native mirror workbench marker is absent: ' + phase)
        if phase == 'fly' and 'MR_MIRROR_REGION_SELECTED slot=' not in log.read_text(encoding='utf-8-sig'):
            raise ValueError('Native mirror flight has no actual regional selection observation')
    return probe_path, log


def _diagnostic_action(session, *, prepared, field, stage, sources, operation_ids):
    """Record real bare-mirror probes without granting analyzer qualification."""
    from msplatform.adapters.simion.mirror_period_observations import read_native_l1_events, read_period_events
    from msplatform.components.multi_reflection_tof.mirror_l0 import derive_mirror_l0_slope_tolerance_per_v
    from msplatform.components.multi_reflection_tof.mirror_period_comparison import (
        analyze_native_l1_events, build_native_l1_probe_contract, compare_native_l1_scales, compare_period_events,
    )
    from msplatform.execution.stage_sources import declare_stage_payload
    from msplatform.io.manifest_records import file_record

    session.add_inputs((name, dict(record, retention_role='required_evidence')) for name, record in sources.items())
    period = prepared['period_probe']
    model = prepared['model']
    profile = model['mirror']['theory_requirements']['real_3d_l1_screen_profile']
    screen = model['mirror']['theory_requirements']['l1_screen_profile']
    limits = stage['limits']
    deadline = time.monotonic() + limits['wall_clock_seconds']
    binding = _wire_binding(field['field'])
    summary = dict(schema_version=1, role='mrtof_fixed_grid_native_mirror_diagnostic',
        status='failed', qualification_passed=False, full_analyser_qualified=False,
        source_field=field['manifest'], voltage_proposal=prepared['proposal_record'],
        theory_reference='ideal_1d__not_sampled_screen_qualification',
        particle_scope='synthetic_bare_mirror_probes__not_oa_mother_population',
        collision_route_qualification='not_established_by_selected_callback_markers')
    try:
        period_path, log = _run_probe(session, label='period', probe=period, binding=binding,
            trajectory=model['simion']['trajectory_profiles'][profile['native_validation_trajectory_profile_id']],
            maximum_flight=profile['maximum_leg_time_us'], limits=limits, deadline=deadline,
            operation_ids=operation_ids, field_records=field['payload_records'])
        comparison = compare_period_events(period, read_period_events(
            log, particle_count=len(period['particles']), require_energy_reference=True))
        _write_evidence(session, session.result_dir / 'mirror_real_field_period_comparison.json', comparison)
        budget = model['mirror']['theory_requirements']['l0_acceptance_budget']
        tolerance = derive_mirror_l0_slope_tolerance_per_v(
            budget['minimum_mass_resolution'], budget['mirror_time_width_fraction'], tuple(period['energy_centers_ev']))
        if any(abs(value) > tolerance for value in comparison['simion_normalized_period_slopes_per_v']):
            summary['failure_reason'] = 'Native period slopes fail the frozen physical gate'
        else:
            period_record = file_record(period_path, 'required_evidence')
            reports = []
            trajectory = model['simion']['trajectory_profiles'][profile['fixed_grid_l1_trajectory_profile_id']]
            for energy_index, energy in enumerate(period['energy_centers_ev']):
                observations = []
                for scale_index, factor in enumerate(screen['probe_convergence_scale_factors']):
                    probe = build_native_l1_probe_contract(period, period_probe_sha256=period_record['sha256'],
                        position_probe_mm=screen['position_probe_mm'] * factor,
                        angle_probe_rad=screen['angle_probe_rad'] * factor, energy_center_ev=energy)
                    label = f'l1_e{energy_index}_s{scale_index}'
                    probe_path, log = _run_probe(session, label=label, probe=probe, binding=binding,
                        trajectory=trajectory, maximum_flight=profile['maximum_leg_time_us'], limits=limits,
                        deadline=deadline, operation_ids=operation_ids, field_records=field['payload_records'])
                    probe_record = file_record(probe_path, 'required_evidence')
                    analysis = analyze_native_l1_events(probe, read_native_l1_events(log, contract=probe),
                                                        native_probe_sha256=probe_record['sha256'])
                    _write_evidence(session, session.result_dir / (label + '.json'), analysis)
                    observations.append(dict(probe=probe, probe_sha256=probe_record['sha256'], analysis=analysis))
                report = compare_native_l1_scales(screen, observations, native_profile=profile)
                reports.append(report)
                _write_evidence(session, session.result_dir / f'l1_energy_{energy_index}.json', report)
                if report['probe_convergence']['status'] != 'pass':
                    summary['failure_reason'] = 'Native L1 fails the frozen stability, gamma or convergence gate'
                    break
            _write_evidence(session, session.result_dir / 'native_three_energy_l1.json', dict(
                role='mrtof_native_three_energy_l1_validation', energy_centers_ev=period['energy_centers_ev'],
                reports=reports, complete=len(reports) == 3))
            if len(reports) == 3 and all(row['probe_convergence']['status'] == 'pass' for row in reports):
                summary.update(status='success', native_three_energy_l1_complete=True,
                               period_slope_tolerance_per_v=tolerance)
        return dict(status=summary['status'], summary=summary, output_paths=declare_stage_payload(session),
                    required_output_paths=[session.artifact_run_dir / 'summary.json'],
                    retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        failure.failure_output_paths = declare_stage_payload(session)
        raise


def run_native_diagnostics(request, *, context, artifact_store, approved_native=False,
                           committed_new_bytes=None, field_committed_new_bytes=None, run_id=None):
    """Publish one bare-mirror diagnostic, reusing an explicitly sealed field.

    The operation measures the frozen proposal only. It never grants whole
    analyzer, collision-routing, OA-mother-cohort, or workpoint qualification.
    """
    from datetime import datetime
    from functools import partial
    from msplatform.contracts.artifact_naming import validate_run_id
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.inputs import resolve_python_module_sources
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.inputs.mr_operations import MirrorNativeDiagnosticsRequest

    if type(request) is not MirrorNativeDiagnosticsRequest:
        raise TypeError('Expected MirrorNativeDiagnosticsRequest')
    if approved_native is not True or not context.tools.get('simion'):
        raise ValueError('Native mirror diagnostic requires explicit approval and SIMION')
    if not Path(context.tools['simion']).is_file():
        raise FileNotFoundError('The explicit SIMION executable does not exist')
    if current_managed_native_store() is not None or os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN'):
        raise ValueError('Native mirror diagnostic requires its own reservation and host grants')
    stage, policy = read_stage_policy(context, 'mr_mirror_native_diagnostic', required_roles=('required_evidence',))
    limits = stage['limits']
    if (type(committed_new_bytes) is not int or committed_new_bytes <= 0
            or committed_new_bytes > limits['transient_run_directory_bytes']):
        raise ValueError('Native mirror diagnostic requires its explicit bounded commitment')
    run_id = run_id or datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__mirror-native-diagnostic'
    validate_run_id(run_id)
    if request.prepared_field_manifest is None:
        validate_run_id(run_id + '__field')
    elif field_committed_new_bytes is not None:
        raise ValueError('A reused field cannot request another materialization budget')
    with ExitStack() as held:
        prepared = _hold_proposal_sources(held, artifact_store,
            response_manifest=Path(request.response_manifest), proposal_path=Path(request.voltage_proposal))
        scales = prepared['model']['mirror']['theory_requirements']['l1_screen_profile']['probe_convergence_scale_factors']
        if not isinstance(scales, list) or len(scales) != 3:
            raise ValueError('Native mirror diagnostic requires its exact three-scale profile')
        if request.prepared_field_manifest is None:
            field_result = _publish_materialized_field(prepared, context=context, artifact_store=artifact_store,
                run_id=run_id + '__field', committed_new_bytes=field_committed_new_bytes)
            if field_result.get('status') != 'success' or field_result.get('writers_confirmed') is not True:
                raise ValueError('Paired mirror materialization did not stop successfully')
            field_path = Path(field_result['manifest']['path'])
        else:
            field_path = Path(request.prepared_field_manifest)
        field = _hold_prepared_field(held, artifact_store, manifest_path=field_path, prepared=prepared)
        labels = ('period', *(f'l1_e{energy}_s{scale}' for energy in range(3) for scale in range(3)))
        operation_ids = tuple(label + '_' + phase for label in labels for phase in ('build', 'verify', 'fly'))
        modules = resolve_python_module_sources((
            'msplatform.applications.mr_mirror_diagnostic',
            'msplatform.applications.mr_field_execution',
            'msplatform.applications.mr_initial_field',
            'msplatform.applications.mr_condition_sources',
            'msplatform.applications.mr_exact_k',
            'msplatform.adapters.simion.oa_mr_trial',
            'msplatform.adapters.simion.mr_static_field',
            'msplatform.adapters.simion.standalone_pa_composition',
            'msplatform.adapters.simion.particle_source_wire',
            'msplatform.adapters.simion.lua_serialization',
            'msplatform.adapters.simion.mirror_period_observations',
            'msplatform.components.multi_reflection_tof.mirror_l0',
            'msplatform.components.multi_reflection_tof.mirror_sampled_axis',
            'msplatform.components.multi_reflection_tof.mirror_period_comparison',
            'msplatform.components.multi_reflection_tof.mirror_sampled_l1',
            'msplatform.components.multi_reflection_tof.physical_model',
            'msplatform.inputs.mr_operations',
        ))
        code = {name: guard_source_file(held, path) for name, path in modules.items()}
        from msplatform.adapters.simion.oa_mr_trial import prepare_mirror_diagnostic_wire
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.execution.resources import resource_path
        probe = _period_probe(prepared, field['manifest'])
        prepared['period_probe'] = probe
        profile = prepared['model']['mirror']['theory_requirements']['real_3d_l1_screen_profile']
        preview = prepare_mirror_diagnostic_wire(binding=_wire_binding(field['field']), probe=probe,
            trajectory_profile=prepared['model']['simion']['trajectory_profiles'][profile['native_validation_trajectory_profile_id']],
            maximum_flight_us=profile['maximum_leg_time_us'],
            run_directory=Path(context.execution_root) / 'mirror-probe-preview',
            native_run_path=resource_path('native_run_path.lua'))
        resource_paths = {Path(path).resolve(strict=True) for path in preview['source_copies'].values()}
        resource_paths.update(native_resource_path(name).resolve(strict=True) for name in (
            'build_tracing_iob.lua', 'iob_core.lua', 'run_iob_flight.lua'))
        resource_paths.add(resource_path('native_run_path.lua').resolve(strict=True))
        resources = {f'resource:{index:02d}': guard_source_file(held, path)
                     for index, path in enumerate(sorted(resource_paths))}
        sources = dict(response_manifest=prepared['response_record'], voltage_proposal=prepared['proposal_record'],
                       physical_model=prepared['sources']['physical_model'],
                       exact_k_manifest=prepared['sources']['exact_k_manifest'],
                       field_manifest=field['manifest'], field_binding=field['field_record'],
                       field_geometry=prepared['geometry_record'])
        sources.update({f'field_payload:{index:02d}': record
                        for index, record in enumerate(field['payload_records'])})
        sources.update({'code:' + name: record for name, record in code.items()})
        sources.update(resources)
        field_asset = artifact_store.native_run_status(Path(field['manifest']['path']).parent.name)['asset_id']
        with standalone_native_store(artifact_store, task_key='mirror-native-diagnostic:' + run_id,
                                     budget=committed_new_bytes, required_assets=(field_asset,)) as parent:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project='multi_reflection_tof', mode='mirror_turn_fixed_operating_grid_validation',
                                software=['SIMION 2020', 'Python 3.11']),
                run_id=run_id, payload=dict(source_records=sources, native_probe_groups=labels,
                    native_scope='bare_mirror_only', full_analyser_qualification=False),
                committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, *sources.values()],
                retention=stage['artifact_retention'], expected_operation_ids=operation_ids,
                operation_dependencies={operation_ids[i]: [operation_ids[i-1]] for i in range(1, len(operation_ids))},
                action=partial(_diagnostic_action, prepared=prepared, field=field, stage=stage,
                               sources=sources, operation_ids=operation_ids),
                action_record=code[__name__], use_short_execution_path=True,
                completion_api=no_particle_batch_completion_api)
            parent['reported_status'] = result['status']
        return dict(result, field_manifest=field['manifest'], store_run_id=parent['parent_run_id'])


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--compose-worker':
        raise SystemExit('Internal managed composition worker only')
    _compose_worker(Path(sys.argv[2]))
