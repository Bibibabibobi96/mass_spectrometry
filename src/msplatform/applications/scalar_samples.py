"""Admit scalar sample products, cold COMSOL workpoints and ordered sample windows.

Only consumed metadata and native scalar-array headers are read. Native MPH
bytes remain outside this reader; callers keep the same source lifetime guards.
"""
from __future__ import annotations
import copy
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.assembly_field_export import _check_report
from msplatform.adapters.comsol.assembly_field_solution import validate_solution_readback
from msplatform.assembly.scalar_representation import ideal_sheet_grid_projection, validate_window_halo
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.results.comsol_field_source import validate_field_solution_source
from msplatform.contracts.field_solution import validate_field_solution_metadata
from msplatform.results.scalar_sample_lineage import original_sample_source as _original_sample_source
from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product

def co_resident_sources(manifest_record, selected_id):
    """Verify both separately named workpoints against the same cold native report."""
    if selected_id not in {'background', 'on'}:
        raise ValueError('co-resident sample must identify its exact workpoint product')
    names = ('request', 'projection', 'descriptor', 'geometry_validation', 'reopen_geometry',
             'reopen_solution', 'solve_pulse_basis', 'reopen_pulse_basis')
    products = {}
    for product_id in ('background', 'on'):
        owner, product, manifest = read_metadata_product({'manifest': manifest_record, 'product_id': product_id},
                                                   'field_solution', names)
        class Source:
            product_schema_version = product['schema_version']
            metadata = product['metadata']
            def data_path(self, name):
                record = product['data'][name]
                verify_record(name, record, base_dir=manifest.parent)
                return record_path(record, base_dir=manifest.parent)
        if product['metadata'].get('scope') != 'co_resident_stationary_workpoint':
            raise ValueError('co-resident source scope differs')
        validate_field_solution_source(Source(), readback_validator=validate_solution_readback)
        if product['metadata'].get('co_resident_workpoint') != product_id:
            raise ValueError('co-resident product identity differs')
        if product['data']['model'] not in [*owner['inputs'].values(), *owner['outputs']]:
            raise ValueError('co-resident model is not bound by its owner')
        products[product_id] = product
    a, b = products['background'], products['on']
    for key in ('model', 'projection', 'descriptor', 'geometry_validation', 'reopen_geometry', 'solve_pulse_basis', 'reopen_pulse_basis'):
        if a['data'][key] != b['data'][key]:
            raise ValueError('co-resident workpoints do not share the same ' + key)
    base = Path(manifest_record['path']).parent
    computed = read_json_object(record_path(a['data']['solve_pulse_basis'], base_dir=base))
    reopened = read_json_object(record_path(a['data']['reopen_pulse_basis'], base_dir=base))
    from msplatform.adapters.comsol.assembly_particle_tracing import _native_exact_count
    fields = ('model_path', 'off_solution', 'on_solution', 'mesh_identity', 'mesh_element_count',
              'maximum_mesh_elements', 'group_keys', 'off_voltages_v', 'on_voltages_v', 'vacuum_domains')
    if (computed.get('operation') != 'compute' or computed.get('compute_calls') != 2
            or reopened.get('operation') != 'reopen' or reopened.get('compute_calls') != 0
            or any(key not in computed or key not in reopened or computed[key] != reopened[key] for key in fields)
            or not 0 < _native_exact_count(computed['mesh_element_count']) <= _native_exact_count(computed['maximum_mesh_elements'])
            or Path(computed['model_path']).resolve() != record_path(a['data']['model'], base_dir=base).resolve()):
        raise ValueError('co-resident computed and cold-reopened native evidence differs')
    return products[selected_id]

def verify_scalar_sample(reference: Mapping[str, Any] | OpenedArtifact,
                         projection: Mapping[str, Any], *,
                         check_workpoint: Callable[[dict[str, Any]], None],
                         resolve_reference: bool = False, allow_partial_sheets: bool = False,
                         require_typed_grid: bool = False) -> dict[str, Any]:
    """Verify one public export and its cold-reopened source, without reading the MPH."""
    item = open_artifact(reference, expected_kind='scalar_field_samples')
    meta = item.metadata
    typed = item.product_schema_version == 2
    if typed != require_typed_grid:
        if require_typed_grid:
            raise ValueError('fresh scalar admission requires canonical HDF5 schema v2')
        raise ValueError('this scalar sample consumer does not admit typed grids')
    if not typed and ({'scalar_grid', 'raw_grid'} & item.data_records.keys()
                      or {'scalar_grid_format', 'scalar_grid_role', 'mask_sha256', 'raw_mask_sha256'} & meta.keys()):
        raise ValueError('scalar grid metadata or records differ from the product schema')
    original = _original_sample_source(item)
    if (item.producer.get('status') != 'success' or meta.get('backend') != 'comsol'
            or meta.get('scope') != 'assembly_world_scalar_samples' or meta.get('field_status') != 'sampled'):
        raise ValueError('successful public world scalar samples required')
    if read_json_object(item.data_path('projection')) != projection:
        raise ValueError('scalar canonical projection differs')
    grid = read_json_object(item.data_path('grid'))
    request = read_json_object(item.data_path('request'))
    if validate_request(projection, request) != request:
        raise ValueError('scalar request differs')
    source_record = item.data_records['field_solution_manifest']
    selected_id = meta.get('field_solution_product_id', 'solution')
    source_ref = {'manifest': dict(source_record, path=str(item.data_path('field_solution_manifest'))), 'product_id': selected_id}
    owner, source, source_path = read_metadata_product(source_ref, 'field_solution',
        ('request', 'projection', 'geometry_validation', 'reopen_geometry', 'reopen_solution'))
    smeta = source['metadata']
    if (validate_field_solution_metadata(source['schema_version'], smeta) != 'comsol' or smeta.get('scope') not in {'single_stationary_workpoint', 'co_resident_stationary_workpoint'}
            or smeta.get('field_status') != 'solved' or smeta.get('native_reopen_verified') is not True):
        raise ValueError('solved reopened source workpoint required')
    if smeta['scope'] == 'single_stationary_workpoint':
        if selected_id != 'solution':
            raise ValueError('single stationary sample must select solution product')
    else:
        if co_resident_sources(source_ref['manifest'], selected_id) != source:
            raise ValueError('co-resident selected solution differs')
    for key in ('request', 'projection', 'geometry_validation', 'reopen_geometry', 'reopen_solution'):
        if any(item.data_records[key][k] != source['data'][key][k] for k in ('bytes', 'sha256')):
            raise ValueError('scalar source workpoint copy differs: ' + key)
    solution = smeta['solution']
    if read_json_object(item.data_path('reopen_solution')).get('solution') != solution:
        raise ValueError('scalar cold solution differs')
    validate_solution_readback(solution, study_tag=grid['study_tag'], solution_tag=grid['solution_tag'], dataset_tag=grid['dataset_tag'])
    model_record = validate_file_record(source['data']['model'], 'source native model')
    if model_record not in [*owner['inputs'].values(), *owner['outputs']]:
        raise ValueError('solution model identity not bound to producer')
    native_owner = original if original is not None else item
    if read_json_object(native_owner.manifest_location)['inputs']['field_solution_model'] != model_record:
        raise ValueError('scalar export native model identity differs')
    report = read_json_object(item.data_path('report'))
    _check_report(report, grid=grid,
        baseline=read_json_object(item.data_path('reopen_geometry')), solution_identity=solution,
        model=record_path(model_record, base_dir=source_path.parent))
    if meta.get('frame_id') != projection['assembly_frame_id'] or grid.get('frame_id') != projection['assembly_frame_id']:
        raise ValueError('scalar frame differs')
    geometry = {k: copy.deepcopy(grid[k]) for k in ('frame_id', 'origin_mm', 'pitch_mm', 'dimensions')}
    check_workpoint(request)
    if typed:
        typed_metadata = _verify_typed_scalar_grid(item, original, grid, report['fem_valid'])
        data_keys = ('scalar_grid', 'grid')
    else:
        from msplatform.adapters.simion.scalar_samples import validate_scalar_sample_pair

        validate_scalar_sample_pair({key: item.data_path(key) for key in ('field_v', 'field_valid')}, grid)
        data_keys = ('field_v', 'field_valid', 'grid')
    records = {key: dict(item.data_records[key], path=str(item.data_path(key))) for key in data_keys}
    if meta.get('conductor_support_policy') is not None:
        if meta['conductor_support_policy'] != 'equipotential_dirichlet_solid_interiors_v2':
            raise ValueError('unsupported conductor support policy')
        records['conductor_support'] = dict(item.data_records['conductor_support'], path=str(item.data_path('conductor_support')))
        support = read_json_object(item.data_path('conductor_support'))
        if support.get('schema_version') != 1 or support.get('role') != 'assembly_scalar_conductor_support':
            raise ValueError('scalar conductor support authority differs')
        for key in ('grid', 'projection', 'request', 'field_solution_manifest'):
            if support.get(key) != item.data_records[key]:
                raise ValueError('scalar conductor support lineage differs: ' + key)
    selected_reference = ({'manifest': dict(item.reference['manifest'], path=str(item.manifest_location)),
                           'product_id': item.product_id} if resolve_reference else item.reference)
    binding = dict(reference=selected_reference, field_solution_reference=source_ref, grid=geometry, records=records,
                   ideal_sheet_projection=ideal_sheet_grid_projection(projection, geometry, allow_partial=allow_partial_sheets))
    if typed:
        binding.update(typed_metadata)
    if original is not None:
        binding['original_samples_reference'] = original.reference
    return binding

def _verify_typed_scalar_grid(item, original, grid, fem_valid):
    from msplatform.io.cartesian_scalar_grid import (
        CARTESIAN_SCALAR_GRID_FORMAT, MAX_BLOCK_POINTS, iter_cartesian_scalar_grid,
    )

    meta = item.metadata
    role = 'filled' if original is not None else 'raw'
    legacy = {'field_v', 'field_valid', 'sampled_field_v', 'sampled_field_valid'}
    if (meta.get('scalar_grid_format') != CARTESIAN_SCALAR_GRID_FORMAT
            or meta.get('scalar_grid_role') != role or 'mask_sha256' not in meta
            or 'scalar_grid' not in item.data_records or legacy & item.data_records.keys()
            or ('raw_grid' in item.data_records) != (original is not None)
            or ('raw_mask_sha256' in meta) != (original is not None)
            or (meta.get('conductor_support_policy') is not None) != (original is not None)):
        raise ValueError('typed scalar grid format, role or required records differ')

    def read(owner, sample_role):
        return iter_cartesian_scalar_grid(owner.data_path('scalar_grid'), grid=grid, sample_role=sample_role,
                                          block_points=MAX_BLOCK_POINTS,
                                          expected_mask_sha256=owner.metadata['mask_sha256'])

    if original is None:
        raw_count = sum(int(valid.sum()) for _, valid in read(item, 'raw'))
    else:
        if (original.metadata.get('scalar_grid_format') != CARTESIAN_SCALAR_GRID_FORMAT
                or 'raw_grid' in original.data_records or legacy & original.data_records.keys()
                or 'raw_mask_sha256' in original.metadata or original.metadata.get('conductor_support_policy') is not None):
            raise ValueError('typed scalar grid original raw records differ')
        raw_count = 0
        for (raw_v, raw_mask), (filled_v, filled_mask) in zip(read(original, 'raw'), read(item, 'filled'), strict=True):
            valid = raw_mask != 0
            raw_count += int(raw_mask.sum())
            if not filled_mask[valid].all() or raw_v[valid].tobytes() != filled_v[valid].tobytes():
                raise ValueError('filled scalar grid changes an original valid point')
    if raw_count != fem_valid:
        raise ValueError('typed scalar grid raw validity count differs from the report')
    return {key: meta[key] for key in ('scalar_grid_format', 'scalar_grid_role', 'mask_sha256', 'raw_mask_sha256')
            if key in meta}


def scalar_basis_schema_version(bindings: Mapping[str, Any]) -> int:
    """One canonical representation must cover every basis and refinement window."""
    formats = {level.get("scalar_grid_format") for row in bindings.values()
               for level in (row, *row.get("refinement_windows", []))}
    if len(formats) != 1:
        raise ValueError("linear scalar basis cannot mix typed and legacy sample formats")
    return 1 if None in formats else 2


def attach_refinement_windows(bindings: dict[str, Any], refinement_windows: list[Mapping[str, Any]] | None, *,
                              admit_level: Callable[[Any], dict[str, Any]]) -> None:
    """Apply the existing ordered named windows to every admitted basis."""
    if refinement_windows is None:
        return
    if not isinstance(refinement_windows, list): raise ValueError('ordered scalar refinement windows must be a list')
    names = set()
    for window in refinement_windows:
        if not isinstance(window, Mapping) or set(window) != {'name', 'active_box_mm', 'samples'}:
            raise ValueError('scalar refinement window requires name, active box and samples')
        label = window['name']; box = window['active_box_mm']
        if not isinstance(label, str) or not label.strip() or label in names:
            raise ValueError('scalar refinement window names must be nonempty and unique')
        names.add(label)
        if (not isinstance(box, (list, tuple)) or len(box) != 3 or
            any(not isinstance(axis, (list, tuple)) or len(axis) != 2 or
                any(type(value) not in (int, float) or not math.isfinite(value) for value in axis) or axis[0] >= axis[1] for axis in box)):
            raise ValueError('scalar refinement active box must contain three finite ordered intervals')
        levels = admit_level(window['samples'])['bases']
        if set(levels) != set(bindings): raise ValueError('scalar refinement basis coverage differs')
        for name, base in bindings.items():
            level = levels[name]
            left, right = base['field_solution_reference']['manifest'], level['field_solution_reference']['manifest']
            if any(left[k] != right[k] for k in ('bytes', 'sha256')):
                raise ValueError('scalar refinement source workpoint differs: ' + name)
            grid = level['grid']
            validate_window_halo(grid,box,label)
            level.update(name=label, active_box_mm=copy.deepcopy(box))
            base.setdefault('refinement_windows', []).append(level)
