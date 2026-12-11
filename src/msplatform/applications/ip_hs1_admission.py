"""Admit selected IP gas, original HS1 vendor bytes and placement for tracing."""
from pathlib import Path
import json
from collections.abc import Mapping
from typing import Any
from msplatform.contracts.gas import BoxDomain
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry, resolve_ip_schedule_authorities


def admit_ip_hs1_render_gas(model, plan) -> Mapping[str, float] | None:
    """Resolve native HS1 parameters from the selected, reauthenticated IP environment."""
    from types import MappingProxyType
    from msplatform.adapters.simion.prepared_model import require_prepared_model

    flight = plan['flight']
    kind = flight.get('tracing_kind')
    if kind not in {'rf_ip', 'ip_mr'} and not flight.get('has_hs1'):
        return None
    document = require_prepared_model(model)
    neutral_sampled = kind == 'neutral_sampled'
    options = plan['hs1']
    numerics = options['numerics']
    source_geometry = document['geometry']['frontend_geometry']
    if neutral_sampled:
        composition = source_geometry['source_snapshot']['composition_plan']
        ip_ids = sorted({row['instance_id'] for row in document['native_drive_rows']
                         if row['kind'] == 'ip_schedule'})
    else:
        composition = source_geometry['composition_plan']
        ip_ids = [name for name, component in composition['components'].items()
                  if component['component_id'] == 'ion_processor']
    if len(ip_ids) != 1:
        raise ValueError('RF-IP gas requires the selected IP component')
    poses = [row['transform'] for row in composition['composition']['instances']
             if row['instance_id'] == ip_ids[0]]
    if len(poses) != 1:
        raise ValueError('RF-IP gas requires the selected IP placement')
    pose = RigidTransform.from_contract(poses[0])
    if pose.to_frame_id != options['query_frame_id'] or pose.to_frame_id != document['native_frame_id']:
        raise ValueError('RF-IP gas frame differs from the selected IP placement')
    if plan['flight'].get('grouped') != 0:
        raise ValueError('RF-IP HS1 requires sequential particle processing')
    identity = plan.get('hs1_identity')
    if (not isinstance(identity, dict) or identity.get('environment_instance_id') != ip_ids[0]
            or identity.get('numerics') != numerics):
        raise ValueError('HS1 requires the frozen environment identity')
    from msplatform.components.ion_processor.gas_regions import project_ip_resolved_gas_view
    gas_view = project_ip_resolved_gas_view(identity.get('gas_environment'))
    if identity.get('native_gas_view') != gas_view:
        raise ValueError('HS1 native gas view differs from the frozen environment')
    return MappingProxyType(gas_view)


def compile_continuous_hs1_gas(baseline: dict, *, environment_author: dict, bath_domain: BoxDomain,
                               outer_domain: BoxDomain, placement: RigidTransform,
                               parent_domain: BoxDomain) -> tuple[str, str]:
    """Compile explicit IP bath and outer fields in the selected native frame."""
    from msplatform.adapters.simion.gas_runtime import compile_gas_runtime
    from msplatform.components.ion_processor.gas_regions import (
        resolve_ip_continuous_environment, validate_continuous_hs1_gas, validate_continuous_parent_coverage)
    from msplatform.gas.field import prepare_gas_field

    environment = resolve_ip_continuous_environment(environment_author, baseline, bath_domain=bath_domain,
                                                     outer_domain=outer_domain)
    bath, outer = environment.fields
    validate_continuous_hs1_gas(bath, outer, gas_mass_amu=bath.composition[0].mass_amu)
    validate_continuous_parent_coverage(outer, placement=placement, parent_domain=parent_domain)
    return (compile_gas_runtime(prepare_gas_field(bath), placement=placement),
            compile_gas_runtime(prepare_gas_field(outer), placement=placement))


def _prepare_ip_hs1(model: CompiledPreparedModel, request: Mapping[str, Any], *, role: str,
                    common_world_domain: BoxDomain | None = None, common_world_frame_id: str | None = None) -> dict[str, Any]:
    """Validate explicit gas and vendor inputs and derive a deterministic runtime."""
    import hashlib
    from dataclasses import asdict
    from msplatform.adapters.simion.collision_hs1 import adapt_hs1_for_repeat_fly
    from msplatform.io.manifest_records import validate_file_record, verify_record
    from msplatform.adapters.simion.prepared_model import require_prepared_model

    if not isinstance(request, Mapping) or set(request) != {'bath_domain', 'outer_domain', 'vendor_record', 'numerics', 'environment_record', 'environment_instance_id'}:
        raise ValueError('RF-IP HS1 requires explicit bath and outer domains, vendor, numerics and bound environment')
    bath_domain, outer_domain, vendor, numerics = (request[k] for k in ('bath_domain', 'outer_domain', 'vendor_record', 'numerics'))
    if not isinstance(bath_domain, BoxDomain) or not isinstance(outer_domain, BoxDomain):
        raise ValueError('RF-IP HS1 gas inputs require explicit typed domains')
    if (not isinstance(numerics, Mapping) or set(numerics) != {'seed', 'hs1_steps_per_mfp'}
            or type(numerics['seed']) is not int or not 1 <= numerics['seed'] <= 2147483646
            or type(numerics['hs1_steps_per_mfp']) is not int or numerics['hs1_steps_per_mfp'] < 1):
        raise ValueError('RF-IP HS1 requires explicit supported seed and steps')
    if not isinstance(vendor, Mapping) or not Path(str(vendor.get('path', ''))).is_absolute():
        raise ValueError('RF-IP HS1 requires the explicit original vendor file record')
    vendor = validate_file_record(vendor, 'original HS1 vendor')
    verify_record('original HS1 vendor', vendor)
    original = Path(vendor['path']).read_bytes()
    verify_record('original HS1 vendor', dict(vendor))
    adapted = adapt_hs1_for_repeat_fly(original.decode('utf-8-sig'))
    document = require_prepared_model(model)
    geometry = document['geometry']['frontend_geometry']
    if geometry['role'] != role:
        raise ValueError('RF-IP HS1 requires the actual selected joint model')
    composition = (geometry['source_snapshot']['composition_plan']
                   if role == 'simion_neutral_world_collision_geometry' else geometry['composition_plan'])
    if role == 'simion_neutral_world_collision_geometry':
        ids = sorted({row['instance_id'] for row in document['native_drive_rows'] if row['kind'] == 'ip_schedule'})
    else:
        ids = [name for name, row in composition['components'].items()
               if row['component_id'] == 'ion_processor']
    poses = [row['transform'] for row in composition['composition']['instances']
             if len(ids) == 1 and row['instance_id'] == ids[0]]
    if len(poses) != 1:
        raise ValueError('RF-IP HS1 requires one selected IP placement')
    if request['environment_instance_id'] != ids[0]:
        raise ValueError('IP gas environment is bound to a different instance')
    environment_record = validate_file_record(request['environment_record'], 'IP gas environment author')
    if not Path(str(environment_record['path'])).is_absolute():
        raise ValueError('IP gas environment author requires an absolute path')
    environment_bytes = Path(environment_record['path']).read_bytes()
    if (len(environment_bytes) != environment_record['bytes']
            or hashlib.sha256(environment_bytes).hexdigest().lower() != environment_record['sha256'].lower()):
        raise ValueError('IP gas environment author identity differs')
    environment_author = json.loads(environment_bytes)
    pose = RigidTransform.from_contract(poses[0])
    if pose.to_frame_id != document['native_frame_id']:
        raise ValueError('RF-IP HS1 gas frame differs from selected placement')
    if role == 'simion_rf_ip_geometry':
        bounds = geometry['numerical_domains']['parent']['bounds_mm']
        parent = BoxDomain(tuple(bounds[a+'_min'] for a in 'xyz'), tuple(bounds[a+'_max'] for a in 'xyz'),
                           (True, True, True), (True, True, True))
    else:
        if not isinstance(common_world_domain, BoxDomain):
            raise ValueError('IP-MR HS1 requires an explicit common world BoxDomain')
        if common_world_frame_id != document['native_frame_id']:
            raise ValueError('IP-MR common world box frame differs from model')
        parent = common_world_domain
    baseline = resolve_ip_schedule_authorities(document['drive'], set(ids))[ids[0]]['baseline']
    if pose.from_frame_id != baseline['clock']['frame_id']:
        raise ValueError('RF-IP HS1 gas frame differs from selected placement')
    bath, outside = compile_continuous_hs1_gas(baseline, environment_author=environment_author, bath_domain=bath_domain, outer_domain=outer_domain,
                                                placement=pose, parent_domain=parent)
    def sha(data):
        return hashlib.sha256(data).hexdigest()
    from msplatform.components.ion_processor.gas_regions import project_ip_baseline, project_ip_resolved_gas_view, resolve_ip_continuous_environment
    gas_environment = resolve_ip_continuous_environment(environment_author, baseline, bath_domain=bath_domain,
                                                        outer_domain=outer_domain).to_dict()
    native_gas_view = project_ip_resolved_gas_view(gas_environment)
    if native_gas_view != project_ip_baseline(environment_author, baseline)['gas']:
        raise ValueError('IP native gas view differs from its resolved environment')
    identity = dict(bath_domain=asdict(bath_domain), outer_domain=asdict(outer_domain), placement=poses[0], numerics=dict(numerics),
                    environment_instance_id=ids[0], environment_author_sha256=environment_record['sha256'],
                    gas_environment=gas_environment,
                    native_gas_view=native_gas_view,
                    vendor={k: vendor[k] for k in ('bytes', 'sha256')},
                    vendor_adapted_sha256=sha(adapted.encode('utf-8')),
                    bath_runtime_sha256=sha(bath.encode('utf-8')),
                    outer_runtime_sha256=sha(outside.encode('utf-8')))
    if role in {'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry'}:
        identity['common_world_domain'] = asdict(parent)
        identity['common_world_frame_id'] = common_world_frame_id
    return dict(identity=identity, environment_bytes=environment_bytes, vendor_record=dict(vendor), vendor_original=original,
                vendor_adapted=adapted, bath_runtime=bath, outer_runtime=outside,
                query_frame_id=pose.to_frame_id)


def prepare_rf_ip_hs1(model: CompiledPreparedModel, request: Mapping[str, Any]) -> dict[str, Any]:
    """Retain the existing RF-IP parent-domain authority and validation."""
    return _prepare_ip_hs1(model, request, role='simion_rf_ip_geometry')


def prepare_ip_mr_hs1(model: CompiledPreparedModel, request: Mapping[str, Any], *,
                      common_world_domain: BoxDomain, common_world_frame_id: str) -> dict[str, Any]:
    """Bind selected IP gas to the caller's verified common world query box."""
    return _prepare_ip_hs1(model, request, role='simion_ip_mr_complete_geometry',
                           common_world_domain=common_world_domain, common_world_frame_id=common_world_frame_id)


def prepare_neutral_ip_hs1(model: CompiledPreparedModel, request: Mapping[str, Any], *, basis: Mapping[str, Any]) -> dict[str, Any]:
    """Bind gas coverage to the intersection of verified scalar and collision boxes."""
    geometry = model_geometry(model).frontend_geometry
    grid = basis['grid']
    domain = geometry['domain']
    if grid['frame_id'] != domain['frame_id']:
        raise ValueError('neutral scalar and collision frames differ')
    # Windows are ordered by the existing router, but every active box may
    # be selected. Their bounding union is conservative even where masks leave
    # holes; it does not declare those holes to be valid field support.
    base_upper = [origin + (count - 1) * pitch for origin, pitch, count in
                  zip(grid['origin_mm'], grid['pitch_mm'], grid['dimensions'], strict=True)]
    boxes = [(grid['origin_mm'], base_upper)]
    for sample in basis.get('bases', {}).values():
        for window in sample.get('refinement_windows', []):
            if window['grid']['frame_id'] != domain['frame_id']:
                raise ValueError('neutral refinement and collision frames differ')
            active = window['active_box_mm']
            boxes.append(([axis[0] for axis in active], [axis[1] for axis in active]))
    lower = [min(box[0][i] for box in boxes) for i in range(3)]
    upper = [max(box[1][i] for box in boxes) for i in range(3)]
    lo = tuple(max(a, b) for a, b in zip(lower, domain['minimum_mm'], strict=True))
    hi = tuple(min(a, b) for a, b in zip(upper, domain['maximum_mm'], strict=True))
    if any(a >= b for a, b in zip(lo, hi, strict=True)):
        raise ValueError('neutral scalar and collision domains do not overlap')
    return _prepare_ip_hs1(model, request, role='simion_neutral_world_collision_geometry',
        common_world_domain=BoxDomain(lo, hi, (True, True, True), (True, True, True)),
        common_world_frame_id=grid['frame_id'])
