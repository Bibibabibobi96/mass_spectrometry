"""Explicit solved-field action planning; the existing RunSession remains sole owner."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Mapping

from msplatform.adapters.simion.downstream_fields_worker import DOWNSTREAM_RESOURCES
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.backends.simion.native_plans import plan_solve_fields


def plan_fields_execution(model, *, numerics: dict, reuse_fields_reference=None, compensated_basis=None) -> dict:
    """Derive the actual stage-worker graph without source, I/O or native side effects.

    Reuse still executes real member/downstream workers, copies an owned response
    closure, and builds/reopens the new run's field workbench. It is not whole-run
    zero-native reuse. Reference validation belongs to the admitted action.
    """
    document = require_prepared_model(model)
    if compensated_basis is not None:
        if (reuse_fields_reference is not None or not isinstance(compensated_basis, Mapping)
                or set(compensated_basis) != {'reference', 'fit', 'regularization'}
                or not isinstance(compensated_basis['reference'], Mapping)
                or not isinstance(compensated_basis['fit'], Mapping)):
            raise ValueError('compensated basis requires its explicit reference, fit and regularization; ordinary reuse is exclusive')
        import math
        regularization = compensated_basis['regularization']
        if (type(regularization) not in (int, float) or not math.isfinite(regularization) or regularization < 0
                or compensated_basis['fit'].get('status') != 'success'
                or compensated_basis['fit'].get('role') != 'oatof_reflectron_monotone_axis_field_voltage_fit'):
            raise ValueError('compensated basis requires a successful fit and explicit nonnegative regularization')
        if model_geometry(model).frontend_geometry.get('role') != 'simion_split_oa_tof_geometry':
            raise ValueError('compensated reflectron requires the explicit split OA–TOF model')
    if (model_geometry(model).frontend_geometry.get('role') == 'simion_neutral_world_collision_geometry'
            and any(row['kind'] != 'static' for row in document['native_drive_rows'])):
        raise ValueError('dynamic neutral-world fields require a separately admitted scalar basis')
    if model_geometry(model).frontend_geometry.get('role') in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry', 'simion_rf_ip_geometry', 'simion_neutral_world_collision_geometry'}:
        from msplatform.adapters.simion.rf_fields import plan_rf_fields
        return plan_rf_fields(model, numerics=numerics, reuse_fields_reference=reuse_fields_reference)
    if not isinstance(numerics, dict) or 'downstream_convergence_v' not in numerics:
        raise ValueError('field numerics require explicit downstream convergence')
    frontend = {key:value for key,value in numerics.items() if key != 'downstream_convergence_v'}
    field_plan = plan_solve_fields(model, numerics=frontend)
    # Reject unsupported field-container science before any expensive member,
    # not after producing otherwise valid responses. The writer repeats these
    # same canonical projections at its later input-publication boundary.
    from msplatform.backends.simion.field_validation import interface_field_probes, native_priority_occupancy_probes
    from msplatform.backends.simion.frontend import native_frontend_instances
    geometry = model_geometry(model).frontend_geometry
    if geometry.get('role') == 'simion_split_oa_tof_geometry':
        tof = geometry['tof_instance_id']
    else:
        _, tof = native_frontend_instances(geometry['composition_plan'])
    native_priority_occupancy_probes(geometry, field_plan['field_design'])
    interface_field_probes(geometry, require_prepared_model(model)['components_resolved'][tof])
    roles = {'flight_tube','reflectron','detector'}
    convergence = numerics['downstream_convergence_v']
    import math
    if (not isinstance(convergence, dict) or set(convergence) != roles
            or any(isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0
                   for value in convergence.values())):
        raise ValueError('downstream convergence requires three finite positive values')
    ids = ['materialize_geometry']
    dependencies = {}
    if compensated_basis is not None:
        ids.append('compose_reflectron')
        dependencies['compose_reflectron'] = ['materialize_geometry']
        ids.append('audit_rebiased_downstream')
        dependencies['audit_rebiased_downstream'] = ['compose_reflectron']
    for member in field_plan['ordered_members']:
        domain, point = member['domain_id'], member['member_id']
        name = 'frontend_' + domain + '_' + point
        parents = ['materialize_geometry']
        if member['requires_published_parent']:
            parents.append('frontend_parent_' + member['requires_published_parent'])
        dependencies[name] = parents
        ids.append(name)
    ids.extend(['downstream_fields','materialize_field_responses','build_fields','verify_fields'])
    dependencies['downstream_fields'] = (['materialize_geometry', 'audit_rebiased_downstream']
                                         if compensated_basis is not None else ['materialize_geometry'])
    dependencies['materialize_field_responses'] = ids[1:-3]
    dependencies['build_fields'] = ['materialize_field_responses']
    dependencies['verify_fields'] = ['build_fields']
    return dict(field_plan=field_plan, expected_operation_ids=ids, operation_dependencies=dependencies,
        downstream_convergence_v=dict(convergence),
        reuse_requested=reuse_fields_reference is not None or compensated_basis is not None,
        compensated_basis_requested=compensated_basis is not None)


FIELD_RESOURCES = (*DOWNSTREAM_RESOURCES, 'build_dirichlet_patch_operating_pa.lua',
    'export_detached_standalone_pa.lua', 'audit_frontend_working_fields.lua', 'build_field_iob.lua', 'iob_core.lua',
    'compose_standalone_pa.lua')


def _copy_records(session, copies: list[dict], *, callback: Callable, operation_id: str) -> list[dict]:
    """Consume the unique admitted payload worker's actual guarded-copy records."""
    for row in copies:
        session.declare_file(row['destination'], 'solver_native_binary')
    actual = callback(copies, session=session, operation_id=operation_id)
    operations = [row for row in session.operations if row['operation_id'] == operation_id]
    if (len(operations) != 1 or operations[0]['observation'].get('exit_confirmed') is not True
            or operations[0]['observation'].get('returncode') != 0 or not isinstance(actual, (list,tuple))
            or len(actual) != len(copies)):
        raise ValueError('field materializer did not complete its actual declared payload operation')
    records = []
    for copy, record in zip(copies, actual, strict=True):
        path, source = session.canonical_path(copy['destination']), copy['source_record']
        if (Path(record['path']).resolve() != path or not path.is_file() or path.is_symlink()
                or path.stat().st_size != source['bytes'] or record.get('exists') is not True
                or record['bytes'] != source['bytes'] or str(record['sha256']).upper() != str(source['sha256']).upper()
                or path.samefile(source['path'])):
            raise ValueError('field copy receipt differs from its independent declared source/destination')
        records.append(dict(path=str(path), exists=True, bytes=record['bytes'], sha256=str(record['sha256']).upper(),
                            retention_role='solver_native_binary'))
    return records
