"""Same-Store, stopped-source admission for the finite MR condition calculation."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager, ExitStack
from decimal import Decimal
import json
import math
from pathlib import Path

from msplatform.io.strict_json import load_json_object
from msplatform.results.mr_condition_records import MrProviderReuse
from msplatform.contracts.stage_wire import request_stage_action, stage_wire_version
from msplatform.execution.native_source_guard import (
    guard_ready_store_evidence, guard_scientific_store_evidence, guard_stopped_store_evidence,
    read_canonical_stage_configuration,
)
from msplatform.io.manifest_records import (absolute_stage_record, file_record, guarded_input_records,
    record_path, same_stage_record, validate_file_record)


def _read(path):
    return load_json_object(Path(path))


def _same_record(left, right):
    return (record_path(left).resolve(strict=True) == record_path(right).resolve(strict=True)
            and left['bytes'] == right['bytes'] and left['sha256'].lower() == right['sha256'].lower())


@contextmanager
def _hold_publication(store, manifest_record, *, project, mode, allow_failed=False, producer_source=None):
    """Select MR scientific members after the shared current Store admission."""
    path = record_path(manifest_record).resolve(strict=True)
    with ExitStack() as stack:
        manifest, hold = stack.enter_context(guard_scientific_store_evidence(
            store, manifest_record, allow_failed=allow_failed))
        if manifest.get('project') != project or manifest.get('mode') != mode:
            raise ValueError('MR source project, mode or terminal identity differs')
        inputs = manifest.get('inputs', {})
        outputs = manifest.get('outputs', [])
        def selected(relative, *, output=True):
            target = path.parent / relative
            candidates = outputs if output else list(inputs.values())
            matches = [record for record in candidates if record_path(record, base_dir=path.parent).resolve(strict=True) == target]
            if len(matches) != 1:
                raise ValueError('MR source lacks its unique canonical member: ' + relative)
            hold(matches, outputs_only=output)
            return matches[0]
        summary = _read(record_path(selected('summary.json')))
        request = _read(record_path(inputs['execution_request']))
        _, action = request_stage_action(request)
        if producer_source is not None:
            current = validate_file_record(producer_source, 'current named MR provider owner')
            stack.enter_context(guarded_input_records((current,)))
            source = action.get('source_entrypoint')
            frozen = action.get('entrypoint')
            if (action.get('owner_kind') != 'managed_action' or not isinstance(source, Mapping)
                    or not isinstance(frozen, Mapping) or source['bytes'] != current['bytes']
                    or source['sha256'].lower() != current['sha256'].lower()
                    or frozen['bytes'] != current['bytes'] or frozen['sha256'].lower() != current['sha256'].lower()
                    or Path(source['path']).name != Path(current['path']).name
                    or inputs.get('owner_authority_0') != frozen):
                raise ValueError('MR provider was not published by the current named handoff implementation')
            hold([frozen])
        yield manifest, summary, selected


def _finite(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(label + ' must be a finite number')
    return float(value)


def _provider_physics(receipt, entry):
    if (type(receipt.get('schema_version')) is not int or receipt['schema_version'] != 1
            or receipt.get('role') != 'orthogonal_accelerator_mrtof_runtime_receipt'
            or receipt.get('status') != 'published_standalone_response_bank'):
        raise ValueError('MR provider receipt is not the current accepted OA handoff')
    projection = receipt['mrtof_projection']; accepted = projection['accepted_release']
    acceptance = projection['provider_exit_energy_acceptance']
    if (acceptance.get('passed') is not True
            or any(acceptance[group].get(key) is not True for group in ('center_particle', 'cohort')
                   for key in ('slow_energy_passed', 'axial_energy_passed', 'transverse_energy_passed', 'transverse_velocity_bias_passed'))
            or any(_finite(acceptance['tolerances'][key], key) < 0 for key in
                   ('maximum_exit_transverse_energy_error_per_charge_v', 'maximum_exit_transverse_velocity_bias_mm_per_us'))):
        raise ValueError('MR provider lacks the center and cohort energy acceptance')
    slow = _finite(accepted['slow_energy_center_per_charge_v'], 'slow energy')
    offset = _finite(projection['required_source_y_offset_from_accelerator_axis_mm'], 'source y offset')
    if (abs(slow-_finite(entry.release_slow_energy_per_charge_v, 'selected slow energy')) > 1e-12
            or abs(offset-_finite(entry.required_source_y_offset_mm, 'selected y offset')) > 1e-12):
        raise ValueError('MR provider differs from the selected exact-K energy or required source offset')
    width = _finite(accepted['slow_energy_full_width_per_charge_v'], 'energy width')
    mass = _finite(accepted['mass_th'], 'mass')
    charge = _finite(accepted['charge_e'], 'charge')
    geometry = accepted['geometry']; direction = accepted['nominal_direction']
    if (width < 0 or mass <= 0 or charge == 0 or int(charge) != charge
            or _finite(accepted['angular_full_width_deg'], 'angular width') != 0
            or geometry.get('shape') != 'cylinder' or geometry.get('axis') != 'y'
            or _finite(geometry['radius_mm'], 'radius') != .5 or _finite(geometry['height_mm'], 'height') != 1.
            or not isinstance(direction, list) or direction != [0, 1, 0]
            or not isinstance(geometry['center_mm'], list) or len(geometry['center_mm']) != 3):
        raise ValueError('MR provider accepted release geometry or species differs')
    for value in [*direction, *geometry['center_mm']]:
        _finite(value, 'release coordinate')
    # Full geometry/direction/species binding is against the actual frozen release,
    # not a reconstructed mass or a default direction.
    return accepted


@contextmanager
def hold_provider(store, point, entry):
    if isinstance(entry, Mapping):
        entry = MrProviderReuse(**entry)
    if not isinstance(entry, MrProviderReuse) or _finite(entry.K, 'provider K') != _finite(point.K, 'condition K'):
        raise ValueError('MR provider is not the selected K-specific entry')
    from msplatform.applications import oa_focus_handoff
    owner_source = file_record(Path(oa_focus_handoff.__file__).resolve())
    with ExitStack() as stack:
        manifest, summary, selected = stack.enter_context(_hold_publication(store, entry.manifest,
            project='orthogonal_accelerator', mode='component_focus_mr_handoff',
            producer_source=owner_source))
        receipt_record = selected('results/mrtof_runtime_receipt.json')
        if (not _same_record(entry.runtime_receipt, receipt_record)
                or summary.get('role') != 'orthogonal_accelerator_focus_mr_handoff'
                or not _same_record(summary['runtime_receipt'], receipt_record)):
            raise ValueError('MR provider selected summary or receipt identity differs')
        receipt = _read(record_path(receipt_record)); accepted = _provider_physics(receipt, entry)
        campaign_record = validate_file_record(receipt['resolved_campaign'], 'provider campaign')
        # Read the producer's actual frozen bytes. The external author path in
        # the receipt is provenance; it need not remain a live mutable source.
        frozen_campaign = [record for name, record in manifest['inputs'].items()
            if name.startswith('handoff_source_') and record.get('bytes') == campaign_record['bytes']
            and record.get('sha256', '').lower() == campaign_record['sha256'].lower()]
        if len(frozen_campaign) != 1:
            raise ValueError('Provider release source was not uniquely frozen by its current handoff')
        frozen_path = record_path(frozen_campaign[0]).resolve(strict=True)
        source_root = record_path(entry.manifest).parent/'inputs/handoff_sources'
        if not frozen_path.is_relative_to(source_root):
            raise ValueError('Provider release source escapes its actual frozen source members')
        stack.enter_context(guarded_input_records((frozen_campaign[0],)))
        release = _read(frozen_path)['release_spec']
        species = release['species']; sampling = release['sampling']
        charge = species['charge_state']
        expected = dict(slow_energy_center_per_charge_v=sampling['kinetic_energy']['center_ev']/abs(charge),
            slow_energy_full_width_per_charge_v=sampling['kinetic_energy']['full_width_ev']/abs(charge),
            mass_th=species['mass_amu'], charge_e=charge, nominal_direction=sampling['nominal_direction'],
            angular_full_width_deg=sampling['angular_full_width_deg'], geometry=release['geometry'])
        for name in ('slow_energy_center_per_charge_v', 'slow_energy_full_width_per_charge_v', 'mass_th', 'charge_e', 'angular_full_width_deg'):
            if abs(_finite(accepted[name], name)-_finite(expected[name], name)) > 1e-12:
                raise ValueError('OA provider release differs from its exact frozen species or energy')
        for actual, original in zip([*accepted['nominal_direction'], *accepted['geometry']['center_mm']],
                                    [*expected['nominal_direction'], *expected['geometry']['center_mm']], strict=True):
            if abs(_finite(actual, 'release position/direction')-_finite(original, 'frozen position/direction')) > 1e-12:
                raise ValueError('OA provider geometry or direction differs from its frozen release')
        private = receipt.get('private_runtime_checkpoint')
        runtime = None if private is None else private.get('checkpoint')
        if entry.runtime_checkpoint is not None and (runtime is None or not _same_record(entry.runtime_checkpoint, runtime)):
            raise ValueError('Explicit provider runtime checkpoint differs from its actual receipt')
        if runtime is not None:
            parent_record = receipt['pa_child_manifest']
            parent, hold = stack.enter_context(guard_ready_store_evidence(store, parent_record))
            if parent.get('project') != 'orthogonal_accelerator' or parent.get('mode') != 'component_focus_pa_build':
                raise ValueError('Provider runtime checkpoint has a different PA producer')
            hold([runtime], outputs_only=True)
            checkpoint = _read(record_path(runtime))
            if (checkpoint.get('role') != 'orthogonal_accelerator_shared_runtime_checkpoint'
                    or checkpoint.get('status') != 'prepared' or checkpoint.get('cache_key') != receipt['pa_family']['cache_key']
                    or checkpoint.get('generation_sha256') != receipt['pa_family']['generation_sha256']
                    or checkpoint.get('directory') != private.get('directory')):
                raise ValueError('Provider runtime checkpoint identity differs')
        yield MrProviderReuse(entry.K, entry.manifest, entry.runtime_receipt,
            entry.release_slow_energy_per_charge_v, entry.required_source_y_offset_mm, runtime)


@contextmanager
def hold_checkpoint(store, record, request, source_records):
    if not isinstance(record, Mapping) or set(record) != {'manifest', 'checkpoint'}:
        raise ValueError('Current grid continuation requires explicit manifest and checkpoint records')
    current_grid = file_record(Path(__file__).with_name('mr_condition_grid.py'), 'required_evidence')
    core = source_records.get('code:msplatform.applications.mr_condition_grid')
    if not isinstance(core, Mapping) or not _same_record(core, current_grid):
        raise ValueError('Grid continuation requires the actual current controller source identity')
    with ExitStack() as stack:
        verify = stack.enter_context(guarded_input_records(source_records.values()))
        manifest, _, selected = stack.enter_context(_hold_publication(store, record['manifest'],
            project='multi_reflection_tof', mode='mr_condition_grid', allow_failed=True))
        actual = selected('results/condition_grid_checkpoint.json')
        if not _same_record(record['checkpoint'], actual):
            raise ValueError('Selected checkpoint is not the exact canonical current grid output')
        state = _read(record_path(actual))
        if (type(state.get('schema_version')) is not int or state['schema_version'] != 2
                or state.get('role') != 'mr_condition_grid_checkpoint' or state.get('origin') != request.origin
                or state.get('input_identities') != source_records):
            raise ValueError('Current grid checkpoint source identity or version differs')
        for name, original in source_records.items():
            frozen = manifest['inputs'].get('condition_grid:'+name)
            if (not isinstance(frozen, Mapping) or frozen['bytes'] != original['bytes']
                    or frozen['sha256'].lower() != original['sha256'].lower()):
                raise ValueError('Grid checkpoint did not freeze its exact current source inputs')
        verify()
        yield state
        verify()


def stage_output(stack, manifest, hold, name):
    matches = [record for record in manifest.get('outputs', ())
               if isinstance(record, Mapping) and Path(str(record.get('path', ''))).name == name]
    if len(matches) != 1:
        raise ValueError('Resume source requires exactly one bound ' + name)
    hold(matches, outputs_only=True)
    return matches[0], _read(matches[0]['path'])



def enter_native_stage(stack, store, record, *, mode=None, ready=None):
    record = absolute_stage_record(record)
    path = Path(record['path'])
    if (path.name != 'run_manifest.json'
            or not path.is_relative_to(store.root / 'assets' / 'native_stage')):
        raise ValueError('Condition resume requires a registered same-Store native manifest')
    registered = store.native_run_status(path.parent.name)
    if (registered is None or registered['path'] / 'runs' / path.parent.name / 'run_manifest.json' != path
            or registered['state'] not in ('ready', 'failed')):
        raise ValueError('Condition resume source is not registered sealed same-Store evidence')
    is_ready = registered['state'] == 'ready'
    if ready is not None and ready != is_ready:
        raise ValueError('Condition resume source has the wrong sealed state')
    guard = guard_ready_store_evidence if is_ready else guard_stopped_store_evidence
    manifest, hold = stack.enter_context(guard(store, record))
    if (manifest.get('schema_version') != 2 or manifest.get('role') != 'simulation_run_manifest'
            or manifest.get('run_id') != path.parent.name
            or (mode is not None and manifest.get('mode') != mode)):
        raise ValueError('Condition resume source identity differs from its current registered role')
    config, request_record = read_canonical_stage_configuration(manifest, path.parent, config_stack=stack)
    # The Store guard already holds this canonical input for the whole read.
    request = _read(request_record['path'])
    from msplatform.execution.native_source_guard import select_stage_terminal_record

    completion_record = select_stage_terminal_record(manifest['outputs'], path.parent, 'execution_completion.json')
    hold([completion_record], outputs_only=True)
    completion = _read(record_path(completion_record, base_dir=path.parent))
    if stage_wire_version(request, 'request') != 2 or stage_wire_version(completion, 'completion') != 2:
        raise ValueError('Historical checkpoint wire cannot authorize a current condition resume')
    stage, _ = request_stage_action(request)
    if any(stage.get(name) != manifest.get(name) for name in ('run_id','project','mode')):
        raise ValueError('Resume source execution request identity differs')
    if (completion.get('project') != manifest.get('project')
            or not same_stage_record(completion.get('execution_request'), request_record, path.parent)
            or not same_stage_record(completion.get('run_config'), manifest['run_config'], path.parent)):
        raise ValueError('Resume source completion does not bind its exact request/configuration')
    summary_record = select_stage_terminal_record(manifest['outputs'], path.parent, 'summary.json')
    hold([summary_record], outputs_only=True)
    summary = _read(record_path(summary_record, base_dir=path.parent))
    return record, manifest, config, summary, hold



def registered_native_manifest_record(store, value):
    """Resolve one explicit handoff path against its registered immutable seal.

    This is not a filesystem discovery or freshly hashed replacement identity.
    The caller must immediately enter the existing ready Store evidence guard.
    """
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ValueError('Resume handoff requires an explicit absolute native manifest path')
    path = Path(value).resolve(strict=True)
    registered = store.native_run_status(path.parent.name)
    if (path.name != 'run_manifest.json' or registered is None
            or registered['state'] != 'ready'
            or registered['path'] / 'runs' / path.parent.name / path.name != path
            or not path.is_relative_to(store.root / 'assets' / 'native_stage')):
        raise ValueError('Resume handoff is not a registered ready same-Store native manifest')
    with store._db() as db:
        row = db.execute('SELECT path,state,work,records FROM assets WHERE id=?',
                         (registered['asset_id'],)).fetchone()
    if (row is None or row[1] != 'ready' or not row[2].startswith('inplace:')
            or (store.root / row[0]).resolve(strict=True) != registered['path']):
        raise ValueError('Resume handoff catalogue seal differs from its registered native identity')
    records = json.loads(row[3])
    selected = records.get(path.relative_to(registered['path']).as_posix())
    if not isinstance(selected, Mapping):
        raise ValueError('Resume handoff manifest is absent from its immutable catalogue seal')
    return dict(validate_file_record(dict(selected, path=str(path), exists=True),
                                    'sealed resume handoff manifest'),
                retention_role='required_evidence')


MIRROR_GEOMETRY_INPUTS = ('physical_model', 'numerical_contract', 'oa_component_contract', 'oa_provider_plan')


def physical_sample_axis(row):
    """Regional samples are authored in mm, not on the coarse parent lattice."""
    if (not isinstance(row, Mapping) or set(row) != {"start_mm", "step_mm", "count"}
            or any(type(row[key]) not in (int, float) or not math.isfinite(row[key])
                   for key in ("start_mm", "step_mm"))
            or row["step_mm"] <= 0 or type(row["count"]) is not int or row["count"] < 2):
        raise ValueError("Regional mirror sampling requires a finite increasing physical lattice in mm")
    return Decimal(str(row["start_mm"])), Decimal(str(row["step_mm"])), row["count"]


def _hold_sampled_response_member(held, store, records, producer, group, expected):
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.applications.field_admission import hold_sampled_simion_field_member

    def physical_voltage(value):
        assembly = value['assembly']
        oa = assembly['accelerator_geometry_authority']
        return dict(value, assembly=dict(assembly, accelerator_geometry_authority={
            key: item for key, item in oa.items() if key != 'source_refs'}))

    gem_paths = {label: f"simion/{label}/{'c0_static' if label == 'parent' else 'c0_local'}.gem"
                 for label in expected['levels']}
    run, member, authority = hold_sampled_simion_field_member(
        held, store, records['member_' + group], records['member_descriptor_' + group],
        project='multi_reflection_tof', mode='mirror_response_field_provider',
        descriptor_path='results/response_basis.json', expected=expected, gem_paths=gem_paths,
        project_authority=physical_voltage, boundary_builder=native_resource_path('build_dirichlet_patch_basis.lua'),
    )
    origin = authority['assembly']['accelerator_geometry_authority']['source_refs']
    if (member.get('schema_version') != 2 or member.get('role') != 'mrtof_paired_mirror_response_member'
            or member.get('response_group') != group
            or member.get('active_electrode_ids') != expected['active_electrode_ids']
            or member.get('basis_normalization_v') != expected['basis_normalization_v']
            or member.get('manifest') != str(run / 'run_manifest.json')
            or member.get('voltage_authority_path') != str(run / 'inputs/frozen_input.json')
            or member.get('geometry_authority_path') != str(run / 'inputs/resolved_geometry.json')
            or member.get('fly_authorized') is not False or member.get('qualification_passed') is not False
            or not isinstance(origin, list) or len(origin) != 1
            or not same_stage_record(origin[0], producer['oa_component_contract'])
            or any(not same_stage_record(member['source_records'][name], producer[name])
                   for name in ('source_request', 'composition_plan', *MIRROR_GEOMETRY_INPUTS))):
        raise ValueError('Sampled mirror response member identity differs: ' + group)


def hold_reused_focused_mirror_sources(held, store, response, manifest, summary, records, *, run, proof):
    """Preserve the original OA and prove this consumer's effective field and sampling independently."""
    from msplatform.applications.field_admission import require_sampled_field_coverage
    from msplatform.applications.mr_initial_field import GEOMETRY_MIRROR_RESPONSE_ROLE, compile_geometry_mirror_responses
    from msplatform.applications.mr_operating_point import hold_focused_mirror_sources
    from msplatform.io.manifest_records import owned_portable_file

    if (not isinstance(proof, Mapping) or set(proof) != {'focused_input_asset', 'response_manifest_sha256'}
            or proof['response_manifest_sha256'] != response['sha256']):
        raise ValueError('Sampled mirror response reuse requires its original manifest seal')
    producer_focus = records['oa_focus_manifest']
    held.enter_context(guarded_input_records([producer_focus]))
    original_run = _read(producer_focus['path'])['run_id']
    _, original = hold_focused_mirror_sources(held, store, records, run=original_run)
    if not same_stage_record(original, producer_focus):
        raise ValueError('Sampled mirror response differs from its original OA focus')

    def request_members(request, root):
        if request.get('role') != GEOMETRY_MIRROR_RESPONSE_ROLE:
            raise ValueError('Sampled mirror reuse requires the focused field request')
        return {name: absolute_stage_record(request[name], root)
                for name in ('composition_plan', *MIRROR_GEOMETRY_INPUTS)}

    old_request = _read(records['source_request']['path'])
    old_members = request_members(old_request, Path(records['source_request']['path']).parent)
    if any(not same_stage_record(row, records[name]) for name, row in old_members.items()):
        raise ValueError('Sampled mirror response request differs from its sealed producer')
    old_sampling = _read(records['sampling_plan']['path'])
    if old_sampling.get('regional_ownership') != summary.get('regional_ownership'):
        raise ValueError('Sampled mirror response ownership differs from the frozen sampling plan')

    target, target_seals = held.enter_context(store.claim_with_records(proof['focused_input_asset']))
    target_records = {name: dict(target_seals[name], path=str(owned_portable_file(
                          target, name, label='sampled field consumer input')), exists=True)
                      for name in ('request.json', 'sampling_plan.json', 'composition_plan.json')}
    held.enter_context(guarded_input_records(target_records.values()))
    source = dict(target_records['request.json'], retention_role='required_evidence')
    current = _read(source['path'])
    current_members = request_members(current, target)
    held.enter_context(guarded_input_records(current_members.values()))
    sampling = _read(target_records['sampling_plan.json']['path'])
    if not same_stage_record(current_members['composition_plan'], target_records['composition_plan.json']):
        raise ValueError('Sampled mirror response has a different consumer composition')
    require_sampled_field_coverage(old_sampling, sampling, producer_request=records['source_request'],
        consumer_request=source, units=summary.get('units'),
        expected_units={'position': 'mm', 'potential': 'V', 'electric_field': 'V/mm'})
    design, current_focus = hold_focused_mirror_sources(held, store, current_members, run=run)
    plans = compile_geometry_mirror_responses(current)['plans']

    members = {}
    for group in plans:
        for key in ('member_' + group, 'member_descriptor_' + group):
            actual = manifest.get('inputs', {}).get(key)
            declared = summary.get('sources', {}).get(key)
            if actual is None or declared is None or not same_stage_record(actual, declared, Path(response['path']).parent):
                raise ValueError('Sampled mirror response lacks an exact source member: ' + key)
            members[key] = absolute_stage_record(actual, Path(response['path']).parent)
    for group, expected in plans.items():
        _hold_sampled_response_member(held, store, members, records, group, expected)
    return design, original, current_focus, source, current_members['physical_model']


def hold_sampled_mirror_response_pair(held: ExitStack, artifact_store, response_manifest: Path,
                                      *, hold_focus: Callable | None = None, reuse_focus=None):
    """Reopen a stopped same-Store regional response without accepting legacy CSV."""
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
        GROUPS,
        AxisFieldResponseBasis,
        AxisResponseBasis,
    )
    from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import ResponseBasis
    from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples
    from msplatform.io.mirror_field_response_samples import read_mirror_field_response_samples

    manifest_record = registered_native_manifest_record(artifact_store, str(response_manifest))
    _, manifest, _, summary, hold_records = enter_native_stage(
        held, artifact_store, manifest_record, mode='mirror_paired_response_samples', ready=True,
    )
    regional_ownership = summary.get('regional_ownership')
    if (
        manifest.get('project') != 'multi_reflection_tof'
        or summary.get('schema_version') != 2
        or summary.get('role') != 'mrtof_paired_mirror_sampled_response_basis'
        or summary.get('status') != 'success'
        or summary.get('fly_authorized') is not False
        or summary.get('qualification_passed') is not False
        or summary.get('basis_normalization_v') != 10000.0
        or not isinstance(regional_ownership, list) or not regional_ownership
    ):
        raise ValueError('Mirror analysis requires a current, explicitly regional sampled response pair')

    run_root = Path(manifest_record['path']).parent
    sources = summary.get('sources')
    if not isinstance(sources, Mapping):
        raise ValueError('Sampled mirror response differs from its sealed source records')
    focused = 'oa_focus_manifest' in sources or 'oa_focus_manifest' in manifest['inputs']
    if (focused != (hold_focus is not None or reuse_focus is not None)
            or (hold_focus is not None and (reuse_focus is not None or not callable(hold_focus)))):
        raise ValueError('Focused sampled mirror response requires its sealed OA focus hold')
    source_names = (('sampling_plan', *MIRROR_GEOMETRY_INPUTS, 'composition_plan', 'oa_focus_manifest') if focused
                    else ('sampling_plan', 'physical_model', 'numerical_contract', 'exact_k_manifest'))
    if reuse_focus is not None:
        source_names += ('source_request',)
    if any(
        key not in sources or key not in manifest['inputs']
        or not same_stage_record(sources[key], manifest['inputs'][key], run_root)
        for key in source_names
    ):
        raise ValueError('Sampled mirror response differs from its sealed source records')
    source_records = {key: absolute_stage_record(manifest['inputs'][key], run_root) for key in source_names}
    if not focused:
        exact = registered_native_manifest_record(artifact_store, source_records['exact_k_manifest']['path'])
        if not same_stage_record(exact, source_records['exact_k_manifest']):
            raise ValueError('Sampled mirror response differs from the exact-K Store generation')
        enter_native_stage(held, artifact_store, exact, mode='analytic_mirror_exact_k_operating_point', ready=True)
    held.enter_context(guarded_input_records([record for key, record in source_records.items()
                                             if key not in ('exact_k_manifest', 'oa_focus_manifest')]))
    if focused:
        if reuse_focus is None:
            _, focus = hold_focus(held, artifact_store, source_records)
        else:
            run, proof = reuse_focus
            _, focus, _, _, consumer_model = hold_reused_focused_mirror_sources(
                held, artifact_store, manifest_record, manifest, summary, source_records, run=run, proof=proof)
            source_records['consumer_physical_model'] = consumer_model
        if not same_stage_record(focus, source_records['oa_focus_manifest']):
            raise ValueError('Sampled mirror response differs from the OA focus workpoint')
    sampling_plan = load_json_object(Path(source_records['sampling_plan']['path']))
    probe_y_mm = sampling_plan.get('axis_y_mm')
    if (sampling_plan.get('schema_version') != 2 or sampling_plan.get('regional_ownership') != regional_ownership
            or type(probe_y_mm) not in (float, int) or not math.isfinite(probe_y_mm)):
        raise ValueError('Sampled mirror response ownership differs from the frozen sampling plan')

    publications = summary.get('outputs')
    if not isinstance(publications, Mapping) or set(publications) != {'axis', 'field'}:
        raise ValueError('Sampled mirror response must declare one axis and one field Parquet')
    response_paths = {}
    for role, filename in (
        ('axis', 'mirror_axis_response_basis.parquet'),
        ('field', 'mirror_l1_response_basis.parquet'),
    ):
        publication = absolute_stage_record(publications[role], run_root)
        if Path(publication['path']) != run_root / 'results' / filename:
            raise ValueError('Sampled mirror response output escapes its canonical Parquet role')
        matches = [record for record in manifest['outputs'] if same_stage_record(record, publication, run_root)]
        if len(matches) != 1:
            raise ValueError('Sampled mirror response output is not uniquely bound by its manifest')
        hold_records(matches, outputs_only=True)
        response_paths[role] = Path(publication['path'])

    normalization_v = summary['basis_normalization_v']
    axis = read_mirror_axis_response_samples(response_paths['axis'], groups=GROUPS)
    field = read_mirror_field_response_samples(response_paths['field'], groups=GROUPS)
    for name, actual in (("x_grid", field["x_mm"]), ("z_grid", field["z_mm"]),
                         ("z_grid", axis["z_mm"])):
        start, step, count = physical_sample_axis(sampling_plan.get(name))
        if len(actual) != count or any(
            not math.isclose(float(value), float(start + i * step), rel_tol=0, abs_tol=1e-10)
            for i, value in enumerate(actual)
        ):
            raise ValueError("Sampled mirror response coordinates differ from the frozen physical lattice")
    return (
        source_records, regional_ownership,
        AxisResponseBasis(axis['z_mm'], axis['response_v'], normalization_v),
        AxisFieldResponseBasis(axis['z_mm'], axis['ez_response_v_per_mm'], normalization_v),
        ResponseBasis(normalization_v=normalization_v, probe_y_mm=probe_y_mm, **field),
    )
