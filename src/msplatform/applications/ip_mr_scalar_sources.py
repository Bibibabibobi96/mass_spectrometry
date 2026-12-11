"""Admit explicit IP–MR scalar samples; no field, flight or qualification is created."""
from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version

import copy
from collections.abc import Mapping
from typing import Any

from msplatform.assembly.model import Assembly
from msplatform.assembly.ip_mr_scalar_basis import project_ip_mr_basis_vectors
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.applications.scalar_samples import attach_refinement_windows, scalar_basis_schema_version, verify_scalar_sample
from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.results.artifacts import OpenedArtifact


def project_ip_mr_scalar_basis(model: Any, *, assembly: Assembly, projection: Mapping[str, Any],
                               operator: Mapping[str, Any]) -> dict[str, Any]:
    """Admit the exact SIMION-derived physical model before projecting COMSOL requests."""
    if not isinstance(assembly, Assembly): raise TypeError('complete Assembly required')
    assembly = Assembly(assembly.composition_plan, assembly.components)
    document = require_prepared_model(model)
    geometry = model_geometry(model)
    if geometry.frontend_geometry.get('role') != 'simion_ip_mr_complete_geometry':
        raise ValueError('complete IP–MR model required')
    plan = assembly.composition_plan
    if geometry.frontend_geometry['composition_plan'] != plan or geometry.components_resolved != assembly.components_resolved:
        raise ValueError('model and Assembly physical geometry differ')
    for name, component in assembly.components.items():
        identity=geometry.provider_content_identities[name]
        expected=dict(resolved_content_sha256=canonical_json_sha256(component.resolved_design).lower(),
                      component_interface_sha256=canonical_json_sha256(component.assembly_interface).lower(),
                      source_content_sha256=canonical_json_sha256(component.source_design).lower())
        if identity != expected: raise ValueError('model and Assembly component source identities differ: '+name)
    source_drive=copy.deepcopy(document['drive'])
    # Model compilation derives this field; compare its re-derived value below.
    source_drive['ip_schedule'].pop('native_timing')
    rebuilt=compile_admitted_prepared_model(geometry,assembly.components_resolved,drive=source_drive,physics=document['physics'])
    if require_prepared_model(rebuilt) != document:
        raise ValueError('prepared model is not the canonical source-derived model')
    if not isinstance(projection,Mapping) or 'outer_box_mm' not in projection:
        raise ValueError('explicit COMSOL Assembly projection required')
    snapshot = dict(composition_plan=plan, components_resolved=assembly.components_resolved,
                    components_source=assembly.components_source)
    if canonical_json_sha256(dict(projection)).lower() != canonical_json_sha256(project_assembly_geometry(snapshot,outer_box_mm=projection['outer_box_mm'])).lower():
        raise ValueError('COMSOL projection differs from the canonical Assembly')
    if not isinstance(operator,Mapping) or set(operator) != {'relative_permittivity','exterior','mesh','study'}:
        raise ValueError('explicit material, exterior, mesh and study required')
    if operator['exterior'] != {'kind':'potential','voltage_v':0.}:
        raise ValueError('basis superposition requires explicit zero exterior potential')
    vectors = project_ip_mr_basis_vectors(plan, document['native_drive_rows'], projection['electrode_groups'])
    def request(values):
        return validate_request(projection, dict(values, **copy.deepcopy(dict(operator))))
    ip_bases = [dict(row, request=request(row['request'])) for row in vectors['ip_unit_volt']]
    rf_basis = vectors['rf_reference']
    if rf_basis is not None:
        rf_basis = dict(rf_basis, request=request(rf_basis['request']))
    return dict(schema_version=1,role='ip_mr_stationary_basis_requests',status='not_solved_not_qualified',
        model_identity_sha256=document['model_identity_sha256'],clock=copy.deepcopy(document['drive']['clock']),
        projection_sha256=canonical_json_sha256(projection).lower(),carrier=request(vectors['carrier']),ip_unit_volt=ip_bases,rf_reference=rf_basis)


def resolve_ip_mr_scalar_basis(*, model: Any, assembly: Assembly,
                               geometry_artifact: Mapping[str, Any] | OpenedArtifact,
                               operator: Mapping[str, Any],
                               samples: Mapping[str, Mapping[str, Any] | OpenedArtifact],
                               refinement_windows: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Bind all actual carrier/unit/RF products to one complete source-derived model.

    The admission does not assert interpolation coverage or scientific qualification.
    Every basis, including zero-coefficient bases, remains required at runtime.
    """
    producer, product, manifest_path = read_metadata_product(geometry_artifact, 'geometry_artifact', ('projection',))
    meta = product['metadata']
    if meta.get('backend') != 'comsol' or meta.get('scope') != 'geometry_only' or meta.get('native_reopen_verified') is not True:
        raise ValueError('successful reopened public geometry required')
    record = validate_file_record(producer['inputs']['execution_request'], 'geometry execution request')
    path = record_path(record, base_dir=manifest_path.parent)
    verify_record('geometry execution request', record, base_dir=manifest_path.parent)
    frozen = read_json_object(path)
    stage_wire_version(frozen, 'request')
    if frozen['payload'].get('action') != 'build_comsol_geometry':
        raise ValueError('geometry producer action differs')
    projection = read_json_object(record_path(product['data']['projection'], base_dir=manifest_path.parent))
    payload = frozen['payload']
    snapshot = dict(composition_plan=assembly.composition_plan, components_resolved=assembly.components_resolved,
                    components_source=assembly.components_source)
    if payload['assembly'] != snapshot or payload['projection'] != projection:
        raise ValueError('geometry producer Assembly or projection differs')
    plan = project_ip_mr_scalar_basis(model, assembly=assembly, projection=projection, operator=operator)
    expected = {'carrier': plan['carrier']}
    expected.update({'ip_'+str(row['schedule_index']): row['request'] for row in plan['ip_unit_volt']})
    if plan['rf_reference'] is not None:
        expected['rf_reference'] = plan['rf_reference']['request']
    def admit_level(level_samples):
        if not isinstance(level_samples, Mapping) or set(level_samples) != set(expected):
            raise ValueError('complete explicit scalar basis products required')
        level_bindings = {}; level_grid = None
        for name, request in expected.items():
            def check_workpoint(actual):
                if actual != request: raise ValueError('scalar workpoint request differs')
            binding = verify_scalar_sample(level_samples[name], projection, check_workpoint=check_workpoint,
                                           resolve_reference=True, require_typed_grid=True)
            if level_grid is not None and binding['grid'] != level_grid:
                raise ValueError('scalar basis grids differ')
            level_grid = binding['grid']; level_bindings[name] = binding
        return {'bases': level_bindings, 'grid': level_grid}

    base = admit_level(samples)
    bindings, common_grid = base['bases'], base['grid']
    attach_refinement_windows(bindings, refinement_windows, admit_level=admit_level)
    reference = ({'manifest': dict(geometry_artifact.reference['manifest'], path=str(manifest_path)),
                  'product_id': geometry_artifact.product_id} if isinstance(geometry_artifact, OpenedArtifact)
                 else copy.deepcopy(dict(geometry_artifact)))
    return dict(schema_version=scalar_basis_schema_version(bindings), role='ip_mr_scalar_basis_binding', model_identity_sha256=plan['model_identity_sha256'],
        clock=copy.deepcopy(plan['clock']), projection_sha256=plan['projection_sha256'],
        ip_groups=[{key: row[key] for key in ('instance_id', 'electrode_group_id', 'schedule_index', 'coefficient')}
                   for row in plan['ip_unit_volt']],
        rf=({key: value for key, value in plan['rf_reference'].items() if key != 'request'}
            if plan['rf_reference'] is not None else None),
        geometry_reference=reference, geometry_execution_request=dict(record, path=str(path)),
        grid=common_grid, bases=bindings, scope='identity_admission_only_not_coverage_or_qualification')
