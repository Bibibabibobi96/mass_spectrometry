"""SIMION clock, native member projection and model command encoding.

Run/source protection and result publication belong to the application owner.
"""
from __future__ import annotations

from functools import partial
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from msplatform.contracts.clock import ClockIdentity, require_same_clock, require_zero_schedule_epoch
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.io.manifest_records import verify_record
from msplatform.execution.resources import resource_path
from msplatform.adapters.simion.native_io import apply_native_io_mode
from msplatform.adapters.simion.resources import native_resource_path

MODEL_RESOURCES = ('build_model_iob.lua', 'iob_core.lua', 'model_drive.lua', 'rf_drive.lua',
                   'pulse_timing_hook.lua', 'voltage_waveforms.lua')


def _validate_model_clock_epoch(document: dict, read_epoch: Callable[[], object]) -> None:
    """Use the same native schedule rule for frozen snapshots and real clock files."""
    if 'geometry' in document and document['geometry']['frontend_geometry'].get('role') in {
            'simion_rf_ip_geometry', 'simion_ip_mr_complete_geometry'}:
        require_zero_schedule_epoch(read_epoch(), authority='RF–IP model')


def _clock_reference(document: dict, reference: Mapping[str, Any]) -> Path:
    """Validate actual byte authorities through the unique canonical validator."""
    if not isinstance(reference, Mapping) or set(reference) != {'contract', 'authority', 'data_root'}:
        raise ValueError('model clock authority requires contract/authority records and explicit data_root')
    root = Path(reference['data_root'])
    if not root.is_absolute() or any(not Path(reference[key]['path']).is_absolute() for key in ('contract', 'authority')):
        raise ValueError('model clock authority paths must be explicit absolute paths')
    for key in ('contract', 'authority'):
        verify_record('model clock '+key, dict(reference[key]))
    receipt = validate_clock_authority(Path(reference['contract']['path']), root)
    contract = json.loads(Path(reference['contract']['path']).read_text(encoding='utf-8-sig'))
    pointer = Path(contract['authority']['path'])
    if pointer.is_absolute():
        raise ValueError('owned model clock profile requires a relative authority path; original contract is not rewritten')
    authority = (root/pointer).resolve()
    if authority != Path(reference['authority']['path']).resolve() or not authority.is_relative_to(root.resolve()):
        raise ValueError('model epoch record differs from the actual contract authority path')
    _validate_model_clock_epoch(document, lambda: json.loads(authority.read_text(encoding='utf-8-sig')).get('instrument_time_us'))
    expected = document['drive']['clock']
    require_same_clock(ClockIdentity(expected['clock_epoch_id'], expected['authority_sha256']),
        ClockIdentity(receipt['clock_epoch_id'], receipt['authority_sha256']))
    if str(reference['authority']['sha256']).upper() != receipt['authority_sha256'].upper():
        raise ValueError('model epoch record differs from the validated clock bytes')
    return authority.relative_to(root.resolve())


def _require_materializer(materialize_geometry: Callable | None, materializer_record: Mapping[str, Any] | None) -> None:
    """Bind the same actual byte-copy callback for both model preparation callers."""
    if not callable(materialize_geometry) or materializer_record is None:
        raise ValueError('installed native geometry materializer is required; no small-file or source-path fallback')
    verify_record('native geometry materializer', dict(materializer_record))
    function = materialize_geometry.func if isinstance(materialize_geometry, partial) else materialize_geometry
    source = inspect.getsourcefile(inspect.unwrap(function))
    if source is None or Path(source).resolve() != Path(materializer_record['path']).resolve():
        raise ValueError('native geometry materializer source identity differs')



def native_model_assets(document, *, native_assets, data_records, data_path):
    """Project explicit published native member bindings without a Run or Store.

    data_path is the caller's verified member lookup; no artifact is reopened.
    """
    assets = {}
    native_sources = native_assets
    if not isinstance(native_sources, Mapping):
        raise ValueError('published geometry lacks explicit native asset bindings')
    independent_component = document['geometry']['frontend_geometry'].get('role') in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry', 'simion_rf_ip_geometry', 'simion_oa_mr_complete_geometry', 'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}
    for domain, names in native_sources.items():
        expected = ({'raw_geometry', 'fractional_surface', 'surface_witnesses'} if independent_component else
                    {'raw_geometry', 'fractional_surface'} if domain in {'flight_tube', 'detector'} else {'raw_geometry'})
        ip_mr = document['geometry']['frontend_geometry'].get('role') == 'simion_ip_mr_complete_geometry'
        frontend = document['geometry']['frontend_geometry']
        mirror_oa = (frontend.get('role') == 'simion_independent_oa_geometry' and
                     frontend['numerical_domains'][domain].get('symmetry') == 'mirror_x' and
                     frontend['numerical_domains'][domain].get('surface') == 'none')
        if mirror_oa and set(names) != (expected - {'fractional_surface'}) | {'surface_state'}:
            raise ValueError('mirror OA requires empty-surface state without a fractional companion')
        if (ip_mr or mirror_oa or frontend.get('role') in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}) and 'surface_state' in names:
            if set(names) not in (expected | {'surface_state'}, (expected - {'fractional_surface'}) | {'surface_state'}):
                raise ValueError('published model geometry surface closure differs')
        elif set(names) != expected:
            raise ValueError('published model geometry surface closure differs')
        if any(name not in data_records for name in names.values()):
            raise ValueError('published geometry native asset binding names an undeclared data record')
        raw = dict(data_records[names['raw_geometry']], path=str(data_path(names['raw_geometry'])))
        surfaces = [dict(data_records[names['fractional_surface']],
            path=str(data_path(names['fractional_surface'])))] if 'fractional_surface' in names else []
        assets[domain] = dict(raw_record=raw, surface_records=surfaces)
        if 'surface_state' in names:
            assets[domain]['state_record'] = dict(data_records[names['surface_state']], path=str(data_path(names['surface_state'])))
        if independent_component:
            assets[domain]['witness_record'] = dict(data_records[names['surface_witnesses']],
                path=str(data_path(names['surface_witnesses'])))
    return assets


def model_preparation_sources(document):
    """Select the exact native model resources used by the existing plan."""
    sources = {name:native_resource_path(name) for name in MODEL_RESOURCES}
    if (document['geometry']['frontend_geometry'].get('role') in {'simion_rf_ip_geometry','simion_ip_mr_complete_geometry'}
            or any(row['kind'] == 'ip_schedule' for row in document['native_drive_rows'])):
        sources['native_drive.lua'] = native_resource_path('native_drive.lua')
    sources['native_run_path.lua'] = resource_path('native_run_path.lua')
    return sources


def model_operation_arguments(operation, *, sources, frozen_directory, executable, allow_asynchronous_io):
    """Encode the existing native model command using its frozen resources."""
    arguments = [str(Path(frozen_directory)/Path(value).name) if value in {str(path) for path in sources.values()} else value
                 for value in operation['arguments']]
    return apply_native_io_mode([str(executable),*arguments],allow_asynchronous_io=allow_asynchronous_io)[1:]


def require_model_operation_outputs(operation, stdout_bytes):
    """Check actual native completion and every declared native output."""
    if operation['success_marker'].encode('ascii') not in stdout_bytes:
        raise ValueError('model native completion marker missing: '+operation['operation_id'])
    for path in operation['outputs']:
        if not Path(path).is_file():
            raise FileNotFoundError('model native declared output missing: '+path)


def model_output_label(path):
    """Read the native output role without applying publication policy."""
    name = Path(path).name
    return 'workbench' if name.endswith('.iob') else 'zero_particle_format_control' if name.endswith('.fly2') else 'drive_readback'


def model_materialization_label(path):
    """Read the native control materialization role used by the plan."""
    return {'model_drive_configuration.lua':'configuration','no_particles.fly2':'zero_particle_input'}.get(Path(path).name,'iob_specification')


def model_seed_placeholder_count(document, assets):
    """Return the native structural-seed arity for this geometry projection."""
    return (len(assets) if document['geometry']['frontend_geometry'].get('role') in {'simion_independent_rf_geometry','simion_independent_oa_geometry','simion_rf_ip_geometry','simion_oa_mr_complete_geometry','simion_ip_mr_complete_geometry','simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}
            else 4 + int('entrance_refinement' in assets))
