"""Read-only admission of the actually flown MR screening centre.

The caller holds source-run guards. This authority validates lineage, physical
source and field identity; it neither dispatches nor publishes or recovers runs.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from msplatform.io.strict_json import load_json_object, parse_json_object, require_number
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.results.mr_workpoint_checkpoint import manifest_output
from msplatform.execution.manifest_verification import verify_run_manifest
from msplatform.adapters.simion.native_completion import retention_api
from msplatform.applications.mr_bunch_source import load_verified_bunch_source_receipt
from msplatform.applications.static_field_binding import load_binding, native_workpoint_field_problem, native_numerics_match
from msplatform.adapters.simion.refine_numerics import resolve_native_refine_numerics
from msplatform.results.static_field_lineage import _record
from msplatform.applications.mr_field_authority import derive_reference_field_authority
from msplatform.applications.mr_workpoint_observation import read_trial_materialization
from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority

read = load_json_object


def selected_static_center(workpoint_run: Path, handoff: dict) -> dict:
    """Resolve exactly one manifest-bound flown centre, including original drives."""
    selected = handoff['selected_workpoint']
    if not selected.get('field_binding'):
        raise ValueError('Static handoff omits the actually flown field.')
    binding = Path(selected['field_binding']['path']).resolve()
    lineage = read(manifest_output(workpoint_run / 'run_manifest.json', 'iteration_lineage.json'))
    matches = []
    children = list(lineage['children'])
    if lineage.get('root_workpoint_manifest'):
        root = lineage['root_workpoint_manifest']
        children.append(dict(child_manifest=root['path'], child_manifest_sha256=root['sha256']))
    for child in children:
        manifest = Path(child['child_manifest'])
        if file_sha256(manifest).lower() != child['child_manifest_sha256'].lower():
            raise ValueError('Static lineage child manifest identity differs.')
        materialization_path, materialization = read_trial_materialization(manifest, allow_cold_historical=True)
        field = materialization.get('field_binding')
        if field and Path(field['path']).resolve() == binding:
            matches.append((manifest, materialization_path, materialization))
    if len(matches) != 1:
        raise ValueError('Static handoff does not identify one actual centre child.')
    manifest, materialization_path, materialization = matches[0]
    identity = read(manifest)
    if (identity.get('project'), identity.get('mode')) not in (
        ('instrument_assembly', 'oa_mr'),
        ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial'),
    ):
        raise ValueError('Read-only flight evidence has an unsupported owner/mode pair.')
    if (identity['project'], identity['mode']) == ('instrument_assembly', 'oa_mr'):
        projection = dict(consumed_inputs=(('trial_materialization', materialization_path),))
    else:
        projection = dict(consumed_outputs=(materialization_path,))
    verify_run_manifest(manifest, require_status='success', require_project=identity['project'],
        require_mode=identity['mode'], consumer_projection_id='mrtof_static_screening_center_v1',
        retention_api=retention_api, **projection)
    actual = [*materialization['stripe_biases_v'], *materialization['prism_voltages_v']]
    expected = selected['voltages_v']
    if (len(actual) != 4 or len(expected) != 4 or
        [require_number(v, 'centre voltage') for v in actual] !=
        [require_number(v, 'handoff voltage') for v in expected]):
        raise ValueError('Selected centre field belongs to different P/S voltages.')
    if materialization['field_binding']['mode'] != selected['field_binding']['mode']:
        raise ValueError('Selected centre field mode differs from its handoff.')
    return dict(manifest=str(manifest), materialization_path=str(materialization_path),
                materialization=materialization, config=read(manifest.parent / 'run_config.json'))


def validate_source_physics(source_path: Path, mother_path: Path, provider_path: Path) -> None:
    """Allow changed cohort sampling, while preserving the original physical source."""
    source, mother = [load_verified_bunch_source_receipt(Path(p)) for p in (source_path, mother_path)]
    for key in ('nominal_center_state', 'species', 'frame_id', 'clock_basis', 'common_time_of_birth_us', 'source_y_offset_mm', 'center_rule'):
        if source[key] != mother[key]:
            raise ValueError(f'Screening source physical state differs: {key}')
    definitions = [read(Path(r['definition']['path'])) for r in (source, mother)]
    for key in ('coordinate_semantics', 'center_rule', 'field_cache_dependency', 'aperture_plane_axes', 'acceleration_axis', 'position_radius_mm', 'acceleration_axis_full_width_mm', 'kinetic_energy_center_ev', 'kinetic_energy_full_width_ev', 'nominal_direction_workbench', 'angular_full_width_deg', 'mass_th', 'charge_e', 'common_time_of_birth_us'):
        if definitions[0][key] != definitions[1][key]:
            raise ValueError(f'Screening source physical definition differs: {key}')
    for key, default in (('kinetic_energy_distribution', 'uniform'), ('kinetic_energy_sigma_ev', None)):
        if definitions[0].get(key, default) != definitions[1].get(key, default):
            raise ValueError(f'Screening source physical definition differs: {key}')
    if source['geometry_contract']['derived_center_workbench_mm'] != mother['geometry_contract']['derived_center_workbench_mm']:
        raise ValueError('Screening source geometry-derived centre differs')
    providers = [read(Path(r['accelerator_provider_receipt']['path'])) for r in (source, mother)]
    current = read(Path(provider_path))
    for candidate in providers:
        if candidate['role'] != current['role'] or candidate['resolved_campaign']['sha256'] != current['resolved_campaign']['sha256']:
            raise ValueError('Screening source OA campaign authority differs')
        for key in ('accepted_release', 'geometry', 'endpoint_voltages_v', 'ring_voltages_v', 'target_axial_energy_per_charge_v', 'required_source_y_offset_from_accelerator_axis_mm'):
            if candidate['mrtof_projection'][key] != current['mrtof_projection'][key]:
                raise ValueError(f'Screening source OA physical projection differs: {key}')


def static_center_problem(selected: dict, contract_path: Path, source_receipt: Path,
                          geometry_review_run: Path | None = None) -> dict:
    """Read the selected physical problem without rebuilding any original asset."""
    center, config = selected['materialization'], selected['config']
    contract = read(contract_path)
    profile = center['trajectory_profile']
    profile_id = profile.get('base_profile_id', profile['profile_id'])
    base_step = require_number(contract['simion']['trajectory_profiles'][profile_id]['maximum_step_us'], 'trajectory step')
    actual_step = require_number(profile['maximum_step_us'], 'centre trajectory step')
    if base_step <= 0 or actual_step <= 0:
        raise ValueError('Static centre has no valid trajectory step authority.')
    binding = read(Path(center['field_binding']['path']))
    if center['field_binding']['mode'] == 'native_static_pa':
        if geometry_review_run is None:
            raise ValueError('Native static screening requires its original GeometryReviewRunPath; sealed field geometry remains authoritative.')
        geometry = geometry_review_run.resolve(strict=True)
        review = read(geometry / 'run_manifest.json')
        if review['status'] != 'success' or review['project'] != 'multi_reflection_tof':
            raise ValueError('Native static geometry review must be a successful project owner.')
        names = {'native_static_field_provider': 'resolved_geometry',
                 'resolved_engineering_cad_export': 'resolved_geometry.json',
                 'validated_engineering_cad_publication': 'resolved_geometry.json'}
        if review['mode'] not in names:
            raise ValueError('Native static geometry owner has an unsupported mode.')
        record = review['inputs'].get(names[review['mode']])
        if not isinstance(record, dict) or not record.get('exists') or not record.get('path') or not record.get('sha256'):
            raise ValueError('Run manifest lacks the required geometry review input record.')
        if file_sha256(record_path(record, base_dir=geometry)).lower() != record['sha256'].lower():
            raise ValueError('Frozen geometry review differs from the verified parent run manifest.')
        if file_sha256(Path(binding['parent']['geometry_authority_path'])).lower() != record['sha256'].lower():
            raise ValueError('Geometry review differs from the sealed native field geometry.')
    else:
        geometry = Path(binding['collision_manifest']).parent
    inputs = config['inputs']
    provider = manifest_output(Path(inputs['accelerator_run_manifest']), 'mrtof_runtime_receipt.json')
    if file_sha256(provider) != file_sha256(Path(inputs['accelerator_provider_receipt'])):
        raise ValueError('Original OA provider differs from the actually flown receipt.')
    validate_source_physics(source_receipt, Path(inputs['bunch_source_receipt']), provider)
    return dict(geometry=str(geometry), mirror=str(Path(inputs['mirror_run_manifest']).parent),
        stripe=str(Path(inputs['stripe_run_manifest']).parent), accelerator_provider_receipt=str(provider),
        contract_sha256=file_sha256(contract_path).upper(), trajectory_profile=profile_id,
        trajectory_step_scale=actual_step/base_step, source_y_offset_mm=read(source_receipt)['source_y_offset_mm'])


def validate_static_field(selected: dict, binding_path: Path, variation_path: str,
                          contract_path: Path, voltages: list[float]) -> None:
    """Require the selected field, or the exact admitted mirror-only recomputation."""
    values = [require_number(value, 'screening voltage') for value in voltages]
    if len(values) != 4:
        raise ValueError('Screening requires four workpoint voltages')
    materialization = selected['materialization']
    if materialization['field_binding']['mode'] not in {'native_static_pa', 'comsol_static_scalar_v'}:
        raise ValueError('Screening static field representation differs')
    center_path = Path(materialization['field_binding']['path'])
    if materialization['field_binding']['mode'] != 'native_static_pa':
        if file_sha256(binding_path) != file_sha256(center_path):
            raise ValueError('Screening cannot rebind the selected centre to another static field.')
        if variation_path and file_sha256(Path(variation_path)) != file_sha256(Path(selected['config']['inputs']['terminal_time_mirror_voltage_variation'])):
            raise ValueError('Screening mirror variation differs from the selected static centre.')
        return
    materialization_path = selected['materialization_path']
    center, actual = [load_binding(Path(p)) for p in (center_path, binding_path)]
    if center['mode'] != 'native_static_pa' or actual['mode'] != center['mode']:
        raise ValueError('Screening static field representation differs')
    candidate = dict(zip(('s1', 's2', 'p1', 'p2'), values, strict=True))
    if resolve_voltage_authority(center['authority'], candidate) != center['authority']:
        raise ValueError('Selected centre field P/S authority differs')
    manifest = Path(actual['manifest'])
    request_path = Path(read(manifest.parent / 'run_config.json')['inputs']['request'])
    _record(manifest, request_path)
    request = read(request_path)
    if request['role'] != 'mrtof_native_static_field_provider_request' or request['candidate_voltages_v'] != candidate:
        raise ValueError('Screening provider P/S request differs')
    source = load_binding(Path(request['source_binding_path']))
    if Path(request['source_field_manifest']).resolve() != Path(source['manifest']).resolve():
        raise ValueError('Screening provider source parent manifest differs')
    if variation_path:
        if not request.get('mirror_voltage_variation_path'):
            raise ValueError('Screening provider mirror variation differs')
        variations = [read(Path(request['mirror_voltage_variation_path'])), read(Path(variation_path))]
        for variation in variations:
            # Diagnostic locators may change when the same measured fit is republished.
            for sample in variation.get('detector_plane_root_fit', {}).get('samples', []):
                sample.pop('diagnostic_path', None)
        if variations[0] != variations[1]:
            raise ValueError('Screening provider mirror variation differs')
        request.update(mirror_voltage_variation_path=variation_path, mirror_contract_path=str(contract_path))
        expected, _ = derive_reference_field_authority(request, source['authority'])
        center_target = resolve_voltage_authority(center['authority'], candidate,
                                            mirror_voltages_v=expected['analyzer_electrode_voltages_v'][:5])
    else:
        expected = center_target = center['authority']
    if actual['authority'] != expected or expected != center_target or actual['geometry'] != center['geometry']:
        raise ValueError('Screening full voltage or geometry authority differs')
    # Retain the verified centre's actual source when projecting a storage-only view.
    materialization = read(Path(materialization_path))
    materialization.update(analyzer_electrode_voltages_v=expected['analyzer_electrode_voltages_v'],
                           stripe_biases_v=values[:2], prism_voltages_v=values[2:])
    expected_center = copy.deepcopy(center)
    expected_center['authority'] = expected
    if native_workpoint_field_problem(actual, materialization, canonical_consumer_layout=True) != native_workpoint_field_problem(expected_center, materialization, canonical_consumer_layout=True):
        raise ValueError('Screening numerical or collision identity differs')



def validate_native_requested_field(binding_path: Path, request_path: Path, voltages: list[float],
                                    variation_path: str, contract_path: str, reference_manifest: str,
                                    numerical_contract_path: str = "", materialization_path: str = "") -> None:
    """Admit a native field against the requested full operator and sealed provider."""
    if materialization_path and not numerical_contract_path:
        raise ValueError("Centre storage projection requires its frozen numerical contract.")
    request = read(request_path)
    source_path = Path(request['source_binding_path'])
    source, actual = load_binding(source_path), load_binding(Path(binding_path))
    if source['mode'] != 'native_static_pa' or actual['mode'] != source['mode']:
        raise ValueError('Native screening field representation differs')
    if Path(request['source_field_manifest']).resolve() != Path(source['manifest']).resolve():
        raise ValueError('Native source parent manifest differs')
    values = voltages
    request.update(candidate_voltages_v=dict(zip(('s1','s2','p1','p2'), values, strict=True)),
                   mirror_voltage_variation_path=variation_path, mirror_contract_path=contract_path,
                   mirror_reference_trial_manifest=reference_manifest)
    expected, _ = derive_reference_field_authority(request, source['authority'])
    if actual['authority'] != expected or actual['geometry'] != source['geometry']:
        raise ValueError('Native screening full voltage or geometry authority differs')
    materialization = dict(analyzer_electrode_voltages_v=expected['analyzer_electrode_voltages_v'],
                           stripe_biases_v=values[:2], prism_voltages_v=values[2:])
    if materialization_path:
        materialization = read(Path(materialization_path))
        if Path(materialization['field_binding']['path']).resolve() != Path(binding_path).resolve():
            raise ValueError('Centre storage projection materialization binds another field')
    expected_source = copy.deepcopy(source)
    expected_source['authority'] = expected
    target_numerics = None
    if numerical_contract_path:
        target_numerics = resolve_native_refine_numerics(read(Path(numerical_contract_path)))
        if not native_numerics_match(actual, numerical_contract_path):
            raise ValueError('Native screening stopping differs from current numerical contract')
        for level in (expected_source, *expected_source['refinement_windows']):
            level['native_solver_numerics'].update(target_numerics)
    if native_workpoint_field_problem(actual, materialization, canonical_consumer_layout=True) != native_workpoint_field_problem(expected_source, materialization, canonical_consumer_layout=True):
        raise ValueError('Native screening numerical or collision identity differs')
    if Path(actual['manifest']).resolve() != Path(source['manifest']).resolve():
        manifest = Path(actual['manifest'])
        config = read(manifest.parent / 'run_config.json')
        frozen_request = Path(config['inputs']['request'])
        _record(manifest, frozen_request)
        provider_request = read(frozen_request)
        if provider_request['role'] != request['role']:
            raise ValueError('Native screening uses a different provider role')
        frozen_source = Path(config['inputs']['source_binding'])
        _record(manifest, frozen_source)
        if file_sha256(Path(provider_request['source_binding_path'])) != file_sha256(frozen_source):
            raise ValueError('Native provider source differs from its sealed binding input')
        provider_source = load_binding(frozen_source)
        if Path(provider_request['source_field_manifest']).resolve() != Path(provider_source['manifest']).resolve():
            raise ValueError('Native provider source parent manifest differs')
        provider_expected, _ = derive_reference_field_authority(provider_request, provider_source['authority'])
        if provider_expected != actual['authority']:
            raise ValueError('Native provider request full voltage authority differs')
        provider_source['authority'] = provider_expected
        if target_numerics is not None:
            for level in (provider_source, *provider_source['refinement_windows']):
                level['native_solver_numerics'].update(target_numerics)
        # Staged reclosure may rebase on a completed current anchor, not the initial
        # request bytes. Its sealed source must retain the same fixed field problem.
        if (provider_source['geometry'] != source['geometry'] or
                native_workpoint_field_problem(provider_source, materialization, canonical_consumer_layout=True) !=
                native_workpoint_field_problem(expected_source, materialization, canonical_consumer_layout=True)):
            raise ValueError('Native provider source physical or numerical identity differs')


def validate_native_storage_projection(materialization_path: Path, request_path: Path) -> None:
    """Require a full source operator equivalent to the actually flown centre view."""
    materialization = read(Path(materialization_path))
    actual = load_binding(Path(materialization['field_binding']['path']))
    request = read(request_path)
    source = load_binding(Path(request['source_binding_path']))
    if source.get('consumer_view') or Path(request['source_field_manifest']).resolve() != Path(source['manifest']).resolve():
        raise ValueError('Native reclosure source must retain its full frozen operator')
    if source['geometry'] != actual['geometry'] or source['authority'] != actual['authority']:
        raise ValueError('Qualified native storage projection changes geometry or full voltages')
    if native_workpoint_field_problem(actual, materialization, canonical_consumer_layout=True) != native_workpoint_field_problem(source, materialization):
        raise ValueError('Qualified native storage projection changes discretization or collision identity')


def read_screening_result(run_path: Path) -> dict:
    """Read a terminal, manifest-bound screening result without dispatch or repair."""
    manifest = run_path / 'run_manifest.json'
    verify_run_manifest(manifest, require_status='success', require_project='multi_reflection_tof',
        require_mode='mr_bunch_screening', retention_api=retention_api)
    value = read(manifest_output(manifest, 'bunch_screening_result.json'))
    if value.get('status') not in {'complete', 'hard_stop'}:
        raise ValueError('Screening result is incomplete.')
    return value


def inherit_center_source(request: dict) -> dict:
    """Inherit a verified flown release without changing the cohort's sampling."""
    from msplatform.applications.mr_workpoint_observation import read_trial_observation
    from msplatform.assembly.models.oa_mr_flight import _single_center_source_state

    manifest = Path(request['manifest'])
    trial = read_trial_observation(manifest)
    observation_path = manifest_output(manifest, 'two_prism_trial_observation.json')
    _, materialization = read_trial_materialization(manifest, allow_cold_historical=True)
    if materialization.get('source_particle_count') != 1:
        raise ValueError('Qualified source inheritance requires an actually flown N=1 centre.')
    projection = trial['frozen_problem'].get('source_center_projection')
    if projection is not None:
        release = projection['source_release_state']
    else:
        _, release = _single_center_source_state(materialization)
    if read(observation_path).get('source_release_state') != release:
        raise ValueError('Qualified centre release differs from its frozen physical source.')
    definition = copy.deepcopy(request['definition'])
    for key, value in {
        'kinetic_energy_center_ev': release['kinetic_energy_ev'],
        'nominal_direction_workbench': release['direction_project'],
        'mass_th': release['particle_mass_th'], 'charge_e': release['charge_state'],
        'common_time_of_birth_us': release['time_us'],
    }.items():
        definition[key] = value
    definition['condition_center_authority'] = dict(
        method='inherit_complete_qualified_n1_release_state',
        source_y_offset='source_definition.source_y_offset_mm',
        n1_observation=str(observation_path))
    return dict(definition=definition, source_release_state=release,
                observation=str(observation_path), manifest_sha256=trial['manifest_sha256'])


def _same_path(first, second) -> bool:
    return Path(first).resolve(strict=True) == Path(second).resolve(strict=True)


def _same_voltages(first, second) -> bool:
    left = [require_number(v, 'screening voltage') for v in first]
    right = [require_number(v, 'screening voltage') for v in second]
    return bool(left) and left == right


def validate_screening_evidence_binding(request: dict) -> None:
    """Bind recorded flight authorities to the selected workpoint and source.

    This is admission of existing evidence, not a way to select or rerun a
    historical source. The controller supplies its already selected centre.
    """
    cohort = Path(request['cohort_run'])
    workpoint = Path(request['workpoint_run'])
    config = read(cohort / 'run_config.json')
    summary = read(cohort / 'summary.json')
    workpoint_config = read(workpoint / 'run_config.json')
    handoff = read(workpoint / 'results/best_physical_workpoint_handoff.json')
    inputs = config['inputs']
    static = request['static_field_mode']
    center_config = None
    if static:
        center_config = read(Path(request['center_manifest']).parent / 'run_config.json')
        problem = dict(mirror=str(Path(center_config['inputs']['mirror_run_manifest']).parent),
            stripe=str(Path(center_config['inputs']['stripe_run_manifest']).parent),
            accelerator_provider_receipt=request['accelerator_provider_receipt'])
        if 'static_field_binding' not in inputs:
            raise ValueError('Screening evidence omits its actual static field binding.')
        actual_path = Path(inputs['static_field_binding'])
        source_path = Path(read(Path(request['field_provider_request']))['source_binding_path'])
        actual, source = read(actual_path), read(source_path)
        if request.get('expected_field_binding') and file_sha256(actual_path) != file_sha256(Path(request['expected_field_binding'])):
            raise ValueError('Screening evidence uses a different actual static field binding.')
        if request['static_field_representation'] == 'native_static_pa':
            variation = request.get('variation') or center_config['inputs'].get('terminal_time_mirror_voltage_variation', '')
            validate_native_requested_field(actual_path, Path(request['field_provider_request']),
                handoff['selected_workpoint']['voltages_v'], variation, str(workpoint/'inputs/contract.json'),
                request['mirror_reference_manifest'], request['numerical_contract'])
        else:
            if file_sha256(actual_path) != file_sha256(source_path):
                field_config = read(Path(actual['export_manifest']).parent / 'run_config.json')
                frozen_source = field_config['parameters'].get('source_binding_path')
                if not frozen_source or file_sha256(Path(frozen_source)) != file_sha256(source_path):
                    raise ValueError('Screening evidence uses a different FEM source binding.')
            for role in ('assembly_manifest', 'collision_manifest'):
                if not _same_path(actual[role], source[role]):
                    raise ValueError(f'Screening evidence uses a different static {role}.')
    else:
        problem = workpoint_config['parameters']['native_recovery_problem']
    if not _same_voltages([*summary['stripe_biases_v'], *summary['prism_voltages_v']], handoff['selected_workpoint']['voltages_v']):
        raise ValueError('Screening evidence uses different P/S workpoint voltages.')
    paths = [
        ('source', inputs['bunch_source_run_manifest'], Path(request['source_receipt']).parent.parent/'run_manifest.json'),
        ('mirror authority', inputs['mirror_run_manifest'], Path(problem['mirror'])/'run_manifest.json'),
        ('stripe authority', inputs['stripe_run_manifest'], Path(problem['stripe'])/'run_manifest.json'),
        ('accelerator provider', inputs['accelerator_run_manifest'], Path(problem['accelerator_provider_receipt']).parent.parent/'run_manifest.json')]
    hashes = [('condition contract', inputs['trajectory_contract'], workpoint/'inputs/contract.json')]
    if not static:
        paths.append(('native field bank', inputs['geometry_run_manifest'], Path(request['native_bank_run'])/'run_manifest.json'))
        hashes.append(('native field bundle', inputs['native_system_runtime_bundle'], problem['native_system_runtime_bundle']))
    for role, actual, expected in paths:
        if not _same_path(actual, expected):
            raise ValueError(f'Screening evidence uses a different {role}.')
    for role, actual, expected in hashes:
        if file_sha256(Path(actual)) != file_sha256(Path(expected)):
            raise ValueError(f'Screening evidence uses a different {role}.')
    selected_inputs = center_config['inputs'] if static else workpoint_config['inputs']
    expected_variation = request.get('variation') or selected_inputs.get('terminal_time_mirror_voltage_variation', '')
    actual_variation = inputs.get('terminal_time_mirror_voltage_variation', '')
    if expected_variation:
        if not actual_variation:
            raise ValueError('Screening evidence omits the selected mirror-voltage variation.')
        expected = read(Path(expected_variation))['target_mirror_voltages_v']
        actual = read(Path(actual_variation))['target_mirror_voltages_v']
    else:
        if actual_variation:
            raise ValueError('Screening evidence adds an unexpected mirror-voltage variation.')
        expected = read(Path(problem['mirror'])/'results/fixed_grid_voltage_point.json')['mirror_voltages_v']
        actual = read(Path(inputs['fixed_mirror_stripe_downstream_authority']))['mirror_voltages_v']
    if not _same_voltages(actual, expected):
        raise ValueError('Screening evidence uses different mirror voltages.')


def read_screening_evidence(request: dict) -> dict:
    """Classify the existing N3/N13/N100 physical decision scopes exactly."""
    run = Path(request['run']).resolve(strict=True)
    result = read_screening_result(run)
    cohort_manifest = Path(result['cohort_run_manifest'])
    cohort_identity = read(cohort_manifest)
    if (cohort_identity.get('project'), cohort_identity.get('mode')) not in {
        ('instrument_assembly', 'oa_mr'),
        ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial'),
    }:
        raise ValueError('Read-only flight evidence has an unsupported owner/mode pair.')
    verify_run_manifest(cohort_manifest, require_status='success', require_project=cohort_identity['project'],
        require_mode=cohort_identity['mode'], retention_api=retention_api)
    cohort = cohort_manifest.parent
    summary = read(cohort/'summary.json')
    validate_screening_evidence_binding(dict(request, cohort_run=str(cohort)))
    count = summary['source_particle_count']
    purposes = {3: ('focus_z', 'focus_only_n3'),
        13: ('controlled_aberration', 'controlled_envelope_n13'),
        100: ('candidate_bunch_metrics', 'complete_n100_formal_volume')}
    if type(count) is not int or count not in purposes:
        raise ValueError('Screening evidence must contain N=3, N=13, or N=100.')
    purpose, scope = purposes[count]
    if result['purpose'] != purpose:
        raise ValueError(f'N={count} screening evidence must be a {purpose} diagnostic.')
    requested = request['scope']
    if requested not in {'formal', 'focus', 'envelope'}:
        raise ValueError('Unknown screening evidence scope.')
    if requested == 'formal' and count != 100:
        raise ValueError('Formal screening evidence must contain N=100.')
    if requested == 'focus' and count != 3:
        raise ValueError('Focus screening evidence must contain N=3.')
    expected_hash = request.get('source_states_sha256')
    if expected_hash and summary['source_cohort']['selection']['parent_particle_states_sha256'] != expected_hash:
        raise ValueError('Screening evidence does not use the current frozen source sequence.')
    variation = cohort/'simion/terminal_time_mirror_voltage_variation.json'
    coordinate = require_number(read(variation)['coordinate'], 'Screening TE1 coordinate') if variation.is_file() else 0.0
    field = ''
    if request['static_field_mode']:
        _, materialization = read_trial_materialization(cohort_manifest, allow_cold_historical=True)
        field = materialization['field_binding']['path']
    return dict(run=str(run), result=result, particle_count=count, purpose=purpose,
        evidence_scope=scope, envelope_available=count in {13, 100}, te1_coordinate=coordinate,
        variation_path=str(variation) if variation.is_file() else '', field_binding=field)


def _cohort_output(manifest: Path, name: str) -> Path:
    identity = read(manifest)
    if (identity.get('project'), identity.get('mode')) not in {
        ('instrument_assembly', 'oa_mr'),
        ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial'),
    }:
        raise ValueError('Read-only flight evidence has an unsupported owner/mode pair.')
    if identity.get('status') != 'success':
        raise ValueError('Read-only flight evidence is not successful.')
    return manifest_output(manifest, name)


def read_collection_gate(result: dict) -> dict:
    """Read the exact gate published by the identified flown cohort."""
    manifest = Path(result['cohort_run_manifest'])
    path = _cohort_output(manifest, 'bunch_collection_gate.json')
    if not _same_path(path, result['cohort_collection_gate']):
        raise ValueError('Bunch collection gate belongs to another cohort.')
    gate = read(path)
    if (gate.get('role') != 'mrtof_bunch_collection_gate'
            or type(gate.get('hard_stop')) is not bool
            or type(gate.get('continue_downstream')) is not bool):
        raise ValueError(f'Bunch collection gate is invalid: {path}')
    return gate


def read_center_workpoint_gate(request: dict) -> dict:
    """Bind recorded centre residuals, then use the component's single policy."""
    from msplatform.components.multi_reflection_tof.workpoint_decisions import candidate_policy
    manifest = Path(request['result']['cohort_run_manifest'])
    observation_path = _cohort_output(manifest, 'two_prism_trial_observation.json')
    observation = read(observation_path)
    validation = observation.get('center_particle_workpoint_validation')
    contract = request['contract']
    tolerances = dict(contract['downstream_fixed_grid_workpoint_profile']['automatic_iteration']['acceptance_tolerances'])
    names = ['P1_P2_positive_mirror_turn_y_mm', 'P1_P2_P2_shield_low_field_angle_degrees',
             'Stripe_slow_turn_y_minus_L_mm', 'Stripe_target_phase_y_minus_origin_mm']
    authored = contract.get('prism_transport', {}).get('handoff_target')
    if authored is not None:
        _, materialization = read_trial_materialization(manifest, allow_cold_historical=True)
        target = materialization['prism_handoff_target']
        if authored['mode'] != 'converging_clean_phase_energy' or target['mode'] != authored['mode']:
            raise ValueError('Centre gate Prism handoff target differs from its frozen contract.')
        if any(key not in target or target[key] != value for key, value in authored.items()):
            raise ValueError('Centre gate Prism handoff authority differs.')
        names[1] = 'P1_P2_clean_phase_effective_slow_energy_error_per_charge_v'
        tolerances[names[1]] = target['energy_tolerance_per_charge_v']
    status = validation.get('status') if isinstance(validation, dict) else None
    residuals = validation.get('physical_acceptance_residuals', {}) if isinstance(validation, dict) else {}
    result = candidate_policy(dict(action='center_feedback', status=status, names=names,
        residuals=residuals, tolerances=tolerances, focus=request.get('focus')))
    return dict(result, validation=validation, observation=str(observation_path))


def bound_native_family(workpoint_manifest: Path, expected) -> dict:
    """Verify the selected current workpoint references the requested producer."""
    actual = validate_file_record(read(workpoint_manifest)['inputs'].get('native_family_manifest'),
                                 'workpoint native family manifest')
    expected = validate_file_record(expected, 'requested native family manifest')
    path = record_path(actual, base_dir=workpoint_manifest.parent).resolve(strict=True)
    if (path != record_path(expected).resolve(strict=True) or actual['bytes'] != expected['bytes']
            or actual['sha256'].lower() != expected['sha256'].lower()):
        raise ValueError('Workpoint refers to a different native family producer')
    verify_record('workpoint native family manifest', actual, base_dir=workpoint_manifest.parent)
    return dict(actual, path=str(path))


def validate_workpoint_physical_binding(request: dict) -> None:
    """Admit the selected frozen physical operator without running a controller."""
    run = Path(request['workpoint_run'])
    contract_path = run/'inputs/contract.json'
    verify_run_manifest(run/'run_manifest.json', require_status='success',
        require_project='multi_reflection_tof', require_mode='downstream_fixed_grid_workpoint_iteration',
        consumer_projection_id='mr_workpoint_frozen_numerical_profile_v1',
        consumed_inputs=(('contract', contract_path),), retention_api=retention_api)
    contract = read(contract_path)
    profile = contract.get('downstream_fixed_grid_workpoint_profile')
    if not isinstance(profile, dict):
        raise ValueError('Frozen workpoint numerical profile is missing.')
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import relative_voltage_step
    relative_voltage_step(profile, None)
    config = read(run/'run_config.json')
    if request['static_field_mode']:
        representation = request['static_field_representation']
        if config['parameters']['corridor_field'] != representation:
            raise ValueError('Qualified workpoint uses a different static field representation.')
        handoff = read(manifest_output(run/'run_manifest.json', 'best_physical_workpoint_handoff.json'))
        selected = selected_static_center(run, handoff)
        provider_request = read(Path(config['inputs']['field_provider_request']))
        if not _same_path(provider_request['source_binding_path'], request['source_binding']):
            if representation != 'native_static_pa':
                raise ValueError('Qualified workpoint uses a different source field binding.')
            materialization = Path(selected['materialization_path'])
            validate_native_storage_projection(materialization, Path(request['field_provider_request']))
        center_config = selected['config']
        inputs = center_config['inputs']
        provider = manifest_output(Path(inputs['accelerator_run_manifest']), 'mrtof_runtime_receipt.json')
        if file_sha256(provider) != file_sha256(Path(inputs['accelerator_provider_receipt'])):
            raise ValueError('Original OA provider differs from the actually flown receipt.')
        bindings = [('mirror', inputs['mirror_run_manifest'], Path(request['mirror'])/'run_manifest.json'),
                    ('stripe', inputs['stripe_run_manifest'], Path(request['stripe'])/'run_manifest.json'),
                    ('accelerator provider', provider, request['provider_receipt'])]
        if any(not _same_path(actual, expected) for _, actual, expected in bindings):
            name = next(name for name, actual, expected in bindings if not _same_path(actual, expected))
            raise ValueError(f'Qualified static workpoint uses a different {name} authority.')
        if request.get('contract') and file_sha256(Path(config['inputs']['contract'])) != file_sha256(Path(request['contract'])):
            raise ValueError('Qualified workpoint uses a different condition contract.')
        return
    problem = config['parameters']['native_recovery_problem']
    bound_native_family(run/'run_manifest.json', request.get('native_family_manifest'))
    for key, label in [('geometry', 'geometry'), ('mirror', 'mirror'), ('stripe', 'stripe'),
                       ('accelerator_provider_receipt', 'accelerator provider')]:
        expected = request['provider_receipt'] if key == 'accelerator_provider_receipt' else request[key]
        if not _same_path(problem[key], expected):
            raise ValueError(f'Qualified workpoint uses a different {label} authority.')
    if file_sha256(Path(problem['native_system_runtime_bundle'])) != file_sha256(Path(request['runtime_bundle'])):
        raise ValueError('Qualified workpoint uses a different native field bundle.')
    if request.get('contract') and file_sha256(Path(request['contract'])).upper() != problem['contract_sha256'].upper():
        raise ValueError('Qualified workpoint uses a different condition contract.')


def main() -> None:
    """Transport admitted JSON between the installed application and PowerShell."""
    import sys
    action, *arguments = sys.argv[1:]
    if action in {'screening-result', 'evidence-binding', 'screening-evidence', 'collection-gate', 'center-gate', 'workpoint-binding', 'inherit-source'}:
        if action == 'screening-result':
            result = read_screening_result(Path(arguments[0]))
        else:
            request = parse_json_object(sys.stdin.buffer.read(), source='screening admission request')
            handlers = {'evidence-binding': validate_screening_evidence_binding,
                'screening-evidence': read_screening_evidence, 'collection-gate': read_collection_gate,
                'center-gate': read_center_workpoint_gate, 'workpoint-binding': validate_workpoint_physical_binding,
                'inherit-source': inherit_center_source}
            result = handlers[action](request)
        if result is not None:
            print(json.dumps(result, allow_nan=False))
        return
    if action == 'storage-projection':
        validate_native_storage_projection(Path(arguments[0]), Path(arguments[1]))
        return
    if action == 'requested-field':
        validate_native_requested_field(Path(arguments[0]), Path(arguments[1]), json.loads(arguments[2]),
                                        *arguments[3:])
        return
    if action == 'select':
        result = selected_static_center(Path(arguments[0]), json.loads(arguments[1]))
    elif action == 'problem':
        result = static_center_problem(json.loads(arguments[0]), Path(arguments[1]), Path(arguments[2]),
                                       Path(arguments[3]) if arguments[3] else None)
    elif action == 'field':
        validate_static_field(json.loads(arguments[0]), Path(arguments[1]), arguments[2],
                              Path(arguments[3]), json.loads(arguments[4]))
        return
    else:
        raise ValueError('Unknown screening admission action')
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
