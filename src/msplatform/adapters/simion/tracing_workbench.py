"""Lower admitted fields and original births to native structural SIMION IOB plans."""
from pathlib import Path
from collections.abc import Mapping
from typing import Any
from msplatform.adapters.simion.model_types import NativeStagePlan
from msplatform.adapters.simion.geometry_plan import plan_geometry_build
from msplatform.adapters.simion.resources import structural_seed_path,native_resource_path
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.particle_source_wire import render_restart_fly2
from msplatform.io.manifest_records import file_record

def plan_neutral_sampled_tracing_workbench(compiled: Any, *, admission: Mapping[str, Any],
        run_directory: Path, program: str, native_source_rows: list[Mapping[str, Any]],
        native_path_resource: Path) -> NativeStagePlan:
    """Build the same background/world priority slots with a fresh flight Program."""
    import json
    from msplatform.adapters.simion.lua_serialization import lua_value
    from msplatform.adapters.simion.particle_source_wire import render_restart_fly2
    if not native_source_rows or not program:
        raise ValueError('neutral sampled tracing requires original births and Program')
    root = Path(run_directory)
    source, basis, plan = admission['source'], admission['basis'], admission['plan']
    geometry = compiled.frontend_geometry
    if geometry.get('role')=='simion_neutral_multi_domain_collision_geometry':
        return _plan_neutral_multi_tracing_workbench(compiled,admission=admission,run_directory=root,program=program,native_source_rows=native_source_rows,native_path_resource=native_path_resource)
    task = plan['geometry_plan']['tasks'][0]
    dimensions, origin, pitch = geometry['dimensions'], geometry['domain']['minimum_mm'], geometry['pitch_mm']
    grid = dict(zip(('nx', 'ny', 'nz'), dimensions, strict=True), dx_mm=pitch, dy_mm=pitch, dz_mm=pitch)
    placement = dict(x_mm=origin[0], y_mm=origin[1], z_mm=origin[2], az_deg=0., el_deg=0., rt_deg=0., scale=1.)
    rotation = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    def record(key):
        return dict(source.data_records[key], path=str(source.data_path(key)))
    background, collision = record('background'), record('collision')
    if 'collision_surface' in source.data_records:
        if Path(record('collision_surface')['path']).resolve() != Path(collision['path']).with_suffix('.pa-surf').resolve():
            raise ValueError('collision surface must be the published adjacent companion')
    elif 'surface_state' not in task['source_records']:
        raise ValueError('collision surface state or companion required')
    first = dict(role='background', instance_index=1, priority_number=1, path=background['path'],
                 grid=grid, rotation=rotation, placement=placement)
    second = dict(role='world', instance_index=2, priority_number=2, path=collision['path'],
                  grid=grid, rotation=rotation, placement=placement, physical_samples=geometry['physical_samples'],
                  electrode_witness_ids=geometry['electrode_witness_ids'],
                  surface_witnesses=task['source_records']['surface_witnesses']['path'],
                  fractional_surface=str(Path(collision['path']).with_suffix('.pa-surf')))
    if 'surface_state' in task['source_records']:
        second['surface_state'] = task['source_records']['surface_state']['path']
    seed_record = file_record(structural_seed_path(2), 'required_evidence')
    seed, output = root/'inputs/structural_seed/2_instance_seed.iob', root/'simion/tracing/instrument.iob'
    binding, spec_path = root/'inputs/sampled_basis.json', root/'inputs/tracing_iob.lua'
    bootstraps = tuple(str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1, 3))
    spec = dict(schema_version=1, role='neutral_sampled_tracing_iob',
        field_representation='neutral_sampled_basis_with_collision_geometry', scalar_binding=str(binding),
        collision_roles=dict(background='background', world='world'), instances=[first, second],
        seed_iob=str(seed), output_iob=str(output), response_fields=[], bootstrap_paths=list(bootstraps))
    materials = {str(spec_path): 'return '+lua_value(spec)+'\n',
        str(binding): json.dumps(basis, ensure_ascii=False, allow_nan=False, indent=2)+'\n',
        str(output.with_suffix('.lua')): program,
        str(output.with_suffix('.fly2')): render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path('build_tracing_iob.lua')
    ops = tuple(dict(operation_id=name, role='SIMION', stage='prepare',
        arguments=['--nogui', '--noprompt', 'lua', str(wrapper), str(spec_path), mode, str(native_path_resource)],
        outputs=[str(output), *bootstraps] if mode=='build' else [], success_marker=marker)
        for name, mode, marker in [('build_tracing_iob', 'build', 'NEUTRAL_SAMPLED_TRACING_IOB=PASS'),
            ('verify_tracing_iob', 'verify', 'NEUTRAL_SAMPLED_TRACING_IOB_REOPEN=PASS')])
    return NativeStagePlan(materials, (dict(source_record=seed_record, destination=str(seed)),), ops,
                           (str(output), *bootstraps))


def plan_rf_tracing_workbench(compiled,*,carriers,run_directory,program,native_source_rows,native_path_resource,program_metadata=None,
                              canonical_neutral_layout=None):
    root=Path(run_directory)
    joint=compiled.frontend_geometry.get('role')=='simion_rf_ip_geometry'
    static_world=compiled.frontend_geometry.get('role')=='simion_neutral_world_collision_geometry'
    from msplatform.adapters.simion.rf_fields import _mirror_oa
    mirror_oa = _mirror_oa(compiled.frontend_geometry)
    names=['world'] if static_world else ['parent'] if joint else compiled.frontend_geometry['composition_plan']['scope']['instance_ids']
    if not native_source_rows or set(carriers)!=set(names):
        raise ValueError('RF tracing workbench needs its nonempty source and exact field domains')
    seed=file_record(structural_seed_path(len(names)),'required_evidence')
    projection=plan_geometry_build(compiled,run_directory=root,seed_record=seed,native_path_resource=native_path_resource,
        canonical_neutral_layout=canonical_neutral_layout,
        instance_surface_witnesses={name: carriers[name]['witness_record']['path'] for name in names})
    output=root/'simion/tracing/instrument.iob'
    spec=root/'inputs/tracing_iob.lua'
    original=projection.materializations[str(root/'inputs/geometry_iob.lua')]
    text='local spec=(function()\n'+original+'\nend)()\n'
    kind='STATIC_WORLD' if static_world else 'RF_IP' if joint else 'OA' if compiled.frontend_geometry['role']=='simion_independent_oa_geometry' else 'RF'
    text+="spec.role="+lua_value('static_world_tracing_iob' if static_world else 'rf_ip_tracing_iob' if joint else 'independent_'+kind.lower()+'_tracing_iob')+"\nspec.output_iob="+lua_value(str(output))+"\nspec.response_fields={}\n"
    for index,name in enumerate(names,1):
        asset=carriers[name]
        if static_world:
            import math
            if (not {'carrier_record','witness_record'} <= set(asset)
                    or set(asset)-{'carrier_record','surface_record','witness_record','state_record'}):
                raise ValueError('static operating field requires exact operating and surface evidence records')
            from msplatform.adapters.simion.rf_fields import _static_surface_mode, _field_domains
            surface=asset.get('surface_record'); carrier=Path(asset['carrier_record']['path'])
            mode='present'
            if 'state_record' in asset:
                domain=_field_domains(compiled.frontend_geometry)['world']
                grid=dict(domain['dimensions'], **{'d'+axis+'_mm':domain['cell_mm_xyz'][axis] for axis in 'xyz'})
                mode=_static_surface_mode(asset['state_record'],surface,grid)
            elif surface is None:
                raise ValueError('static surface state or fractional surface is required')
            if (carrier.suffix.lower()!='.pa' or (surface is not None and carrier.with_suffix('.pa-surf') != Path(surface['path']))
                    or (mode=='empty' and carrier.with_suffix('.pa-surf').exists())):
                raise ValueError('static operating PA and fractional surface must be matching standalone siblings')
            values=program_metadata.get('static_operating_voltages') if isinstance(program_metadata,Mapping) else None
            labels=sorted(row['native_id'] for row in compiled.frontend_geometry['electrode_mapping'])
            if (not isinstance(values,list) or len(values)!=len(labels)
                    or [row.get('electrode_id') for row in values if isinstance(row,Mapping)]!=labels
                    or any(set(row)!={'electrode_id','voltage_v'} or type(row['electrode_id']) is not int or type(row['voltage_v']) not in (int,float)
                           or not math.isfinite(row['voltage_v']) for row in values)):
                raise ValueError('static operating voltage map differs from native electrodes')
            text+='spec.instances['+str(index)+'].operating_voltages='+lua_value(values)+'\n'
        elif mirror_oa:
            from msplatform.adapters.simion.rf_fields import _static_surface_mode, _field_domains
            domain = _field_domains(compiled.frontend_geometry)[name]
            grid = dict(domain['dimensions'], **{'d'+axis+'_mm':domain['cell_mm_xyz'][axis] for axis in 'xyz'})
            if _static_surface_mode(asset.get('state_record'), None, grid) != 'empty':
                raise ValueError('mirror OA tracing requires verified empty surface')
            carrier = Path(asset['carrier_record']['path'])
            surface = None
            if carrier.with_suffix('.pa-surf').exists():
                raise ValueError('mirror OA forbids a fractional surface companion')
        else:
            surface=next(row for row in asset['family_records'] if row['path'].endswith('.pa-surf'))
        text+='spec.instances['+str(index)+'].path='+lua_value(asset['carrier_record']['path'])+'\n'
        surface_path = str(carrier.with_suffix('.pa-surf')) if (static_world or mirror_oa) and surface is None else surface['path']
        text+='spec.instances['+str(index)+'].fractional_surface='+lua_value(surface_path)+'\n'
        if static_world or mirror_oa:
            text+='spec.instances['+str(index)+'].surface_state='+lua_value(asset['state_record']['path'] if 'state_record' in asset else None)+'\n'
        mappings=compiled.frontend_geometry.get('electrode_bindings', {})
        labels=sorted(row['native_id'] for row in compiled.frontend_geometry['electrode_mapping']) if static_world else sorted({value for group in mappings.values() for value in group.values()}) if joint else sorted(set(mappings[name].values()))
        text+='spec.instances['+str(index)+'].response_ids='+lua_value(labels)+'\n'
    text+='return spec\n'
    materials={str(spec):text,str(output.with_suffix('.lua')):program,str(output.with_suffix('.fly2')):render_restart_fly2(native_source_rows)}
    wrapper=native_resource_path('build_tracing_iob.lua')
    # The same canonical writer creates these neutral container inputs before
    # replacing all slots. Declare them even if a failed writer retains them.
    bootstraps=tuple(str(Path(projection.input_copies[0]['destination']).parent/f'iob_seed_placeholder_{index:02d}.pa0')
        for index in range(1,len(names)+1))
    marker_prefix='STATIC_WORLD' if static_world else 'RF_IP' if joint else 'INDEPENDENT_'+kind
    operations=tuple(dict(operation_id=name,role='SIMION',stage='prepare',
        arguments=['--nogui','--noprompt','lua',str(wrapper),str(spec),mode,str(native_path_resource)],
        outputs=[str(output),*bootstraps] if mode=='build' else [],success_marker=marker)
        for name,mode,marker in [('build_tracing_iob','build',marker_prefix+'_TRACING_IOB=PASS'),
                                ('verify_tracing_iob','verify',marker_prefix+'_TRACING_IOB_REOPEN=PASS')])
    return NativeStagePlan(materials,projection.input_copies,operations,(str(output),*bootstraps))


def plan_ip_mr_tracing_workbench(compiled: Any, *, admission: Mapping[str, Any],
                                run_directory: Path, program: str,
                                program_metadata: Mapping[str, Any],
                                native_source_rows: list[Mapping[str, Any]],
                                native_path_resource: Path) -> NativeStagePlan:
    """Project the verified five-slot sampled bundle into the existing writer."""
    import copy
    import json
    from msplatform.adapters.simion.ip_mr_collision import project_collision_iob
    if not native_source_rows or not isinstance(program, str) or not program:
        raise ValueError('sampled tracing requires original source and Program')
    if not isinstance(program_metadata, dict) or program_metadata.get('collision_priority_applied') is not True:
        raise ValueError('sampled tracing requires the verified collision priority Program')
    root = Path(run_directory)
    if not root.is_absolute() or not str(root).isascii():
        raise ValueError('tracing requires the existing absolute ASCII native projection')
    source, policy = admission['source'], admission['priority']
    roles = policy['roles']
    external_copies = []
    copy_paths = {}
    def record(key, *, copy_asset=True):
        source_record = source.data_records[key]
        source_path = source.data_path(key)
        if not copy_asset:
            # Keep the admitted witness identity for managed private-wire lowering.
            return dict(source_record, path=str(source_path))
        stem = key[:-len('_surface')]+'_collision' if key.endswith('_surface') else key
        destination = root/'inputs/native_fields'/(stem+source_path.suffix)
        external_copies.append(dict(source_record=source_record,destination=str(destination)))
        copy_paths[str(source_path)] = str(destination)
        return dict(source_record)
    assets = {roles['background']: {'pa': record('background')}}
    for name in (roles['rf'], roles['ip'], roles['analyzer'], roles['detector']):
        assets[name] = {'pa': record(name + '_collision'), 'surface_witnesses': record(name + '_witness', copy_asset=False)}
        if name + '_surface' in source.data_records: assets[name]['fractional_surface'] = record(name + '_surface')
        if name + '_surface_state' in source.data_records: assets[name]['surface_state'] = record(name + '_surface_state')
        if 'fractional_surface' not in assets[name] and 'surface_state' not in assets[name]:
            raise ValueError('collision surface evidence missing')
    seed_record = file_record(structural_seed_path(5), 'required_evidence')
    seed = root/'inputs/structural_seed/5_instance_seed.iob'
    output = root/'simion/tracing/instrument.iob'
    projected = project_collision_iob(compiled, policy=policy, asset_records=assets,
        seed_record=seed_record, empty_control_record=record('zero_particle_format_control'), output_iob=output)
    if projected['policy'] != policy:
        raise ValueError('tracing collision projection differs from admitted priority')
    def localize(value):
        if isinstance(value, dict):
            return {key:localize(item) for key,item in value.items()}
        if isinstance(value, list):
            return [localize(item) for item in value]
        return copy_paths.get(value,value) if isinstance(value,str) else value
    spec = localize(copy.deepcopy(projected['spec']))
    for instance in spec['instances'][1:]:
        local_companion = str(Path(instance['path']).with_suffix('.pa-surf'))
        instance['fractional_surface'] = local_companion
    binding = root/'inputs/sampled_basis.json'
    spec.update(role='ip_mr_sampled_tracing_iob',
                field_representation='assembly_sampled_basis_with_collision_geometry',
                scalar_binding=str(binding), seed_iob=str(seed), response_fields=[],
                bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1, 6)])
    spec_path = root/'inputs/tracing_iob.lua'
    materializations = {str(spec_path): 'return '+lua_value(spec)+'\n',
        str(binding): json.dumps(admission['basis'], ensure_ascii=False, allow_nan=False, indent=2)+'\n',
        str(output.with_suffix('.lua')): program,
        str(output.with_suffix('.fly2')): render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path('build_tracing_iob.lua')
    bootstraps = tuple(spec['bootstrap_paths'])
    operations = tuple(dict(operation_id=name, role='SIMION', stage='prepare',
        arguments=['--nogui', '--noprompt', 'lua', str(wrapper), str(spec_path), mode, str(native_path_resource)],
        outputs=[str(output), *bootstraps] if mode == 'build' else [], success_marker=marker)
        for name, mode, marker in [('build_tracing_iob', 'build', 'IP_MR_SAMPLED_TRACING_IOB=PASS'),
                                    ('verify_tracing_iob', 'verify', 'IP_MR_SAMPLED_TRACING_IOB_REOPEN=PASS')])
    return NativeStagePlan(materializations,
                           (dict(source_record=seed_record, destination=str(seed)), *external_copies),
                           operations, (str(output), *bootstraps))


def _plan_neutral_multi_tracing_workbench(compiled, *, admission, run_directory, program, native_source_rows, native_path_resource):
    import json
    from msplatform.adapters.simion.lua_serialization import lua_value
    from msplatform.adapters.simion.particle_source_wire import render_restart_fly2
    root=Path(run_directory);source,basis,plan=admission['source'],admission['basis'],admission['plan'];geometry=compiled.frontend_geometry;tasks=plan['geometry_plan']['tasks']
    background_grid=admission['background_grid'];dims=background_grid['dimensions'];origin=background_grid['origin_mm'];pitch=background_grid['pitch_mm']
    grid=dict(zip(('nx','ny','nz'),dims,strict=True),**dict(zip(('dx_mm','dy_mm','dz_mm'),pitch,strict=True)))
    rotation=[[1,0,0],[0,1,0],[0,0,1]]
    def placement(v):return dict(x_mm=v[0],y_mm=v[1],z_mm=v[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)
    def record(key):return dict(source.data_records[key],path=str(source.data_path(key)))
    first=dict(role='background',instance_index=1,priority_number=1,path=record('background')['path'],grid=grid,rotation=rotation,placement=placement(origin));instances=[first]
    for index,task in enumerate(tasks,1):
        role=f'domain_{index:02d}';geo=geometry['domains'][task['role']];dims=geo['dimensions'];pitch=geo['pitch_mm'];native_grid=dict(zip(('nx','ny','nz'),dims,strict=True),dx_mm=pitch,dy_mm=pitch,dz_mm=pitch)
        key=source.metadata['collision_assets'][task['role']]['collision'];collision=record(key);surface_key=source.metadata['collision_assets'][task['role']].get('surface')
        if surface_key is not None:
            if Path(record(surface_key)['path']).resolve()!=Path(collision['path']).with_suffix('.pa-surf').resolve():raise ValueError('collision surface must be adjacent')
        elif 'surface_state' not in task['source_records']:raise ValueError('collision surface state or companion required')
        row=dict(role=role,instance_index=index+1,priority_number=index+1,path=collision['path'],grid=native_grid,rotation=rotation,placement=placement(geo['domain']['minimum_mm']),physical_samples=geo['physical_samples'],electrode_witness_ids=geo['electrode_witness_ids'],surface_witnesses=task['source_records']['surface_witnesses']['path'],fractional_surface=str(Path(collision['path']).with_suffix('.pa-surf')))
        if 'surface_state' in task['source_records']:row['surface_state']=task['source_records']['surface_state']['path']
        instances.append(row)
    count=len(instances);seed_record=file_record(structural_seed_path(count),'required_evidence');seed=root/'inputs/structural_seed'/f'{count}_instance_seed.iob';output=root/'simion/tracing/instrument.iob';binding=root/'inputs/sampled_basis.json';spec_path=root/'inputs/tracing_iob.lua';bootstraps=tuple(str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,count+1))
    spec=dict(schema_version=1,role='neutral_multi_sampled_tracing_iob',field_representation='neutral_multi_sampled_basis_with_collision_geometry',scalar_binding=str(binding),collision_roles=dict(background='background',domains=[row['role'] for row in instances[1:]]),instances=instances,seed_iob=str(seed),output_iob=str(output),response_fields=[],bootstrap_paths=list(bootstraps))
    materials={str(spec_path):'return '+lua_value(spec)+'\n',str(binding):json.dumps(basis,ensure_ascii=False,allow_nan=False,indent=2)+'\n',str(output.with_suffix('.lua')):program,str(output.with_suffix('.fly2')):render_restart_fly2(native_source_rows)}
    wrapper=native_resource_path('build_tracing_iob.lua');ops=tuple(dict(operation_id=name,role='SIMION',stage='prepare',arguments=['--nogui','--noprompt','lua',str(wrapper),str(spec_path),mode,str(native_path_resource)],outputs=[str(output),*bootstraps] if mode=='build' else [],success_marker=marker) for name,mode,marker in [('build_tracing_iob','build','NEUTRAL_SAMPLED_TRACING_IOB=PASS'),('verify_tracing_iob','verify','NEUTRAL_SAMPLED_TRACING_IOB_REOPEN=PASS')])
    return NativeStagePlan(materials,(dict(source_record=seed_record,destination=str(seed)),),ops,(str(output),*bootstraps))


def plan_world_collision_carrier(*, gem, grid, physical_samples, run_directory, native_work_directory,
                                 native_path_resource, x_mirror=False, retain_definition=False):
    """Rasterize mounted solids and retain only the standalone collision carrier."""
    from msplatform.adapters.simion.native_plan_primitives import native_ascii_path, operation

    root = native_ascii_path(run_directory)
    path_resource = native_ascii_path(native_path_resource)
    gem_path, spec_path = root / "inputs/world_collision.gem", root / "inputs/world_collision.lua"
    scratch = native_ascii_path(native_work_directory)
    raw = (root / "simion/collision/definition" if retain_definition else scratch) / "world.pa#"
    wire = scratch / "world_surface.csv"
    carrier = root / "simion/collision/world.pa"
    witness = root / "results/world_surface.parquet"
    state = root / "results/world_surface_state.json"
    raw_surface, surface = raw.with_suffix(".pa-surf"), carrier.with_suffix(".pa-surf")
    spec = dict(schema_version=1, role="simion_frontend_raw_geometry", domain_id="world",
                gem=str(gem_path), output=str(raw), grid=grid, physical_samples=physical_samples,
                mirror_x=x_mirror, fractional_surface=str(raw_surface), surface_witnesses=str(wire),
                surface_state=str(state))
    raster = operation("raster_world_collision", "prepare",
        ["lua", str(native_resource_path("build_frontend_geometry.lua")), str(spec_path)],
        [str(raw), str(wire), str(state)], "BUILD_GEOMETRY=PASS ROLE=world")
    convert = operation("build_world_collision", "prepare",
        ["lua", str(native_resource_path("raw_collision_pa.lua")), "build", str(raw), str(carrier),
         str(path_resource), str(state), "-", *(["x"] if x_mirror else [])],
        [str(carrier)], "RAW_COLLISION_BUILD=PASS")
    raster["optional_surface"] = str(raw_surface)
    convert["optional_surface"] = str(surface)
    return NativeStagePlan({str(gem_path): gem, str(spec_path): "return " + lua_value(spec) + "\n"},
                           (), (raster, convert), (str(carrier), str(witness), str(state)))


def plan_assembly_pulse_tracing_workbench(*, instances, geometry_identity, source_identity,
        cold_probes, run_directory, program, native_source_rows, native_path_resource,
        native_carrier_paths: Mapping[str, Path | str] | None = None):
    """Plan a pulse workbench with either one world carrier or split carriers.

    Rows carry manifest-bound collision PA, surface state/offsets and witness
    records. The solved OFF/ON arrays belong to the Program binding, not slots.
    The owner can supply disposable native paths for specific collision roles;
    only the vendor spelling changes, never the canonical borrowed records.
    Cold probes describe raw native slot selection only; they do not prove the
    Program's instance_adjust active-window selection during particle flight.
    """
    import copy
    import math
    from msplatform.adapters.simion.native_plan_primitives import native_ascii_path
    from msplatform.io.manifest_records import validate_file_record
    if not program or not native_source_rows:
        raise ValueError('assembly pulse tracing requires Program and original births')
    root = Path(run_directory)
    if not root.is_absolute():
        raise ValueError('assembly pulse workbench requires an absolute run directory')
    identities = {name: validate_file_record(value, name) for name, value in
                  [('geometry', geometry_identity), ('source', source_identity)]}
    if not isinstance(instances, list) or len(instances) not in (1, 3):
        raise ValueError('assembly pulse requires a world slot or background, oa and tof slots')
    count = len(instances)
    roles = ('world',) if count == 1 else ('background', 'oa', 'tof')
    if native_carrier_paths is None:
        native_carrier_paths = {}
    elif not isinstance(native_carrier_paths, Mapping) or set(native_carrier_paths) - set(roles):
        raise ValueError('native collision carrier paths must name declared roles')
    def vector(value):
        return isinstance(value, list) and len(value) == 3 and all(
            type(v) in (int, float) and math.isfinite(v) for v in value)
    rows = copy.deepcopy(instances)
    boxes = []
    for index, (role, row) in enumerate(zip(roles, rows, strict=True), 1):
        if row.get('role') != role:
            raise ValueError('assembly pulse collision roles differ from declared slot order')
        record = validate_file_record(row['source_record'], role)
        canonical = Path(record['path'])
        if canonical.suffix.lower() != '.pa' or not canonical.is_absolute():
            raise ValueError('assembly collision carrier requires an absolute standalone .pa')
        native = canonical
        if role in native_carrier_paths:
            native = native_ascii_path(native_carrier_paths[role])
            if ('..' in native.parts or native.name != canonical.name
                    or not native.is_file() or native.resolve(strict=True) != canonical.resolve(strict=True)):
                raise ValueError('native collision carrier path differs from its canonical file')
        row.update(path=str(native) if role in native_carrier_paths else record['path'],
                   instance_index=index, priority_number=index)
        grid = row['grid']
        if (set(grid) != {'nx', 'ny', 'nz', 'dx_mm', 'dy_mm', 'dz_mm'}
                or any(type(grid[k]) is not int or grid[k] < 3 for k in ('nx','ny','nz'))
                or any(type(grid[k]) not in (int,float) or not math.isfinite(grid[k]) or grid[k] <= 0
                       for k in ('dx_mm','dy_mm','dz_mm'))):
            raise ValueError('exact positive per-axis native grid required')
        pose = row['placement']
        if (set(pose) != {'x_mm','y_mm','z_mm','az_deg','el_deg','rt_deg','scale'}
                or not vector([pose[k] for k in ('x_mm','y_mm','z_mm')])
                or any(pose[k] != 0 for k in ('az_deg','el_deg','rt_deg')) or pose['scale'] != 1):
            raise ValueError('assembly pulse collision slots require world-aligned unscaled placement')
        mirrored = count == 1 and row.get('x_mirror') is True
        if mirrored and pose['x_mm'] != 0:
            raise ValueError('mirrored collision carrier must use the instrument symmetry plane')
        if count == 3 and row.get('x_mirror'):
            raise ValueError('split collision carriers do not use the world mirror')
        row['rotation'] = [[1,0,0],[0,1,0],[0,0,1]]
        witness = validate_file_record(row['witness_record'], role+' witnesses')
        state = validate_file_record(row['state_record'], role+' surface state')
        native_surface = native.with_suffix('.pa-surf')
        row.update(surface_witnesses=witness['path'], surface_state=state['path'],
                   fractional_surface=str(native_surface))
        if row.get('surface_record') is not None:
            surface = validate_file_record(row['surface_record'], role+' surface')
            canonical_surface = canonical.with_suffix('.pa-surf')
            if Path(surface['path']).resolve() != canonical_surface.resolve():
                raise ValueError('collision fractional surface must be the adjacent companion')
            if role in native_carrier_paths and (Path(surface['path']).name != native_surface.name
                    or not native_surface.is_file() or native_surface.resolve(strict=True) != canonical_surface.resolve(strict=True)):
                raise ValueError('native collision fractional surface differs from its canonical file')
        elif role in native_carrier_paths and (native_surface.exists() or native_surface.is_symlink()):
            raise ValueError('native collision fractional surface has no canonical record')
        if not row.get('physical_samples'):
            raise ValueError('collision carrier requires exact physical node samples')
        for sample in row['physical_samples']:
            if (not vector(sample.get('gu'))
                    or any(type(v) is not int or not 0 <= v < grid[k] for v,k in zip(sample['gu'],('nx','ny','nz')))
                    or type(sample.get('metal')) is not bool
                    or type(sample.get('potential_v')) not in (int,float)
                    or not math.isfinite(sample['potential_v'])):
                raise ValueError('physical samples require native gu, metal and potential_v')
        box = row.get('active_box_mm')
        if (not isinstance(box,list) or len(box)!=3 or any(not isinstance(a,list) or len(a)!=2
                or not all(type(v) in (int,float) and math.isfinite(v) for v in a) or a[0]>=a[1] for a in box)):
            raise ValueError('explicit world active box required')
        for axis, (lower, upper) in enumerate(box):
            origin = pose[('x_mm','y_mm','z_mm')[axis]]
            end = origin+(grid[('nx','ny','nz')[axis]]-1)*grid[('dx_mm','dy_mm','dz_mm')[axis]]
            if mirrored and axis == 0:
                origin = -end
            if lower < origin or upper > end:
                raise ValueError('active box outside collision PA')
        boxes.append(box)
    for box in boxes[1:]:
        if any(a[0]<b[0] or a[1]>b[1] for a,b in zip(box,boxes[0])):
            raise ValueError('local active box outside background')
    if count == 3 and all(max(a[0],b[0]) <= min(a[1],b[1]) for a,b in zip(boxes[1],boxes[2])):
        raise ValueError('ambiguous overlapping local active boxes')
    if not isinstance(cold_probes,list) or not cold_probes:
        raise ValueError('explicit raw-domain cold probes required')
    covered = set()
    for probe in cold_probes:
        if (probe.get('scope') not in ('raw_domain','disjoint_interior') or not vector(probe.get('point_mm'))
                or type(probe.get('expected_instance')) is not int or not 1 <= probe['expected_instance'] <= count
                or type(probe.get('expected_electrode')) is not bool or not probe.get('label')):
            raise ValueError('cold probes require raw static instance and electrode expectations')
        selected = rows[probe['expected_instance']-1]
        point = probe['point_mm']
        def in_raw(row, strict=False):
            for axis, key in enumerate(('x_mm','y_mm','z_mm')):
                lo = row['placement'][key]
                hi = lo+(row['grid'][('nx','ny','nz')[axis]]-1)*row['grid'][('dx_mm','dy_mm','dz_mm')[axis]]
                if row.get('x_mirror') is True and axis == 0:
                    lo = -hi
                if not (lo < point[axis] < hi if strict else lo <= point[axis] <= hi):
                    return False
            return True
        if not in_raw(selected, strict=True):
            raise ValueError('cold probe must be strictly inside the expected raw PA domain')
        if probe['scope'] == 'disjoint_interior' and any(
                in_raw(other) for other in rows[probe['expected_instance']:]):
            raise ValueError('cold disjoint interior probe overlaps a higher-priority raw domain')
        covered.add((probe['scope'],probe['expected_instance']))
    if count == 3 and any((scope,index) not in covered for scope in ('raw_domain','disjoint_interior')
                          for index in range(1, count + 1)):
        raise ValueError('cold probes must cover all raw domains and disjoint interiors')
    if count == 1 and {probe['expected_electrode'] for probe in cold_probes} != {False, True}:
        raise ValueError('world carrier cold probes require one metal and one vacuum witness')
    seed = root/'inputs/structural_seed'/f'{count}_instance_seed.iob'
    output = root/'simion/tracing/instrument.iob'
    spec_path = root/'inputs/tracing_iob.lua'
    bootstraps = tuple(str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1, count + 1))
    spec = dict(schema_version=1, role='assembly_pulse_tracing_iob', instances=rows,
                input_identities=identities, cold_static_probes=copy.deepcopy(cold_probes),
                seed_iob=str(seed), output_iob=str(output), response_fields=[], bootstrap_paths=list(bootstraps))
    materials = {str(spec_path):'return '+lua_value(spec)+'\n', str(output.with_suffix('.lua')):program,
                 str(output.with_suffix('.fly2')):render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path('build_tracing_iob.lua')
    operations = tuple(dict(operation_id=name,role='SIMION',stage='prepare',
        arguments=['--nogui','--noprompt','lua',str(wrapper),str(spec_path),mode,str(native_path_resource)],
        outputs=[str(output),*bootstraps] if mode=='build' else [],success_marker=marker)
        for name,mode,marker in [('build_tracing_iob','build','ASSEMBLY_PULSE_TRACING_IOB=PASS'),
                                ('verify_tracing_iob','verify','ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS')])
    return NativeStagePlan(materials,(dict(source_record=file_record(structural_seed_path(count),'required_evidence'),
        destination=str(seed)),),operations,(str(output),*bootstraps))

def plan_assembly_pulse_collision_carriers(*, background_geometry: Mapping[str, Any],
        source_records: Mapping[str, Mapping[str, Any]],
        source_report_records: Mapping[str, Mapping[str, Any]],
        source_report_binding: Mapping[str, Mapping[str, Any]],
        projection_mask_record: Mapping[str, Any], run_directory: Path) -> NativeStagePlan:
    """Plan detached collision-only slots from caller-protected solved sources.

    The caller admits the background geometry and authenticates the report and its interpretation while holding the
    source records protected. This planner reads only the sparse mask, never a
    PA, and neither materializes files nor launches native operations.
    """
    from msplatform.io.simion_projected_nodes import read_projected_nodes
    from msplatform.io.manifest_records import validate_file_record, verify_record
    roles = ('background', 'oa', 'tof')
    if set(source_records) != set(roles) or set(source_report_binding) != set(roles) or set(source_report_records) != set(roles):
        raise ValueError('carrier sources require exact background, oa and tof roles')
    sources = {role: validate_file_record(source_records[role], role) for role in roles}
    bound = {role: validate_file_record(source_report_binding[role], role) for role in roles}
    if sources != bound:
        raise ValueError('carrier source report binding differs from selected sources')
    reports = {role: validate_file_record(source_report_records[role], role+' source report') for role in roles}
    for role, record in reports.items():
        verify_record(role+' source report', record)
    mask = validate_file_record(projection_mask_record, 'projection mask')
    root = Path(run_directory)
    if not root.is_absolute():
        raise ValueError('carrier plan requires an absolute run directory')
    for record in [*sources.values(), *reports.values(), mask]:
        if not Path(record['path']).is_absolute():
            raise ValueError('carrier inputs require absolute FileRecord paths')
    if any(Path(record['path']).suffix.lower() not in ('.pa', '.pa0') for record in sources.values()):
        raise ValueError('carrier sources must be ordinary PA or controller PA0')
    if Path(sources['background']['path']).suffix.lower() != '.pa0':
        raise ValueError('background collision export requires ordinary operating PA0')
    rendered = background_geometry['rendered']
    ids = sorted(row['native_id'] for row in rendered['electrode_mapping'])
    sheets = {row['native_id']: row for row in rendered['ideal_surface_projection']}
    if len(sheets) != len(rendered['ideal_surface_projection']):
        raise ValueError('projection sheets require unique native IDs')
    counts = dict.fromkeys(sheets, 0)
    seen = set()
    extra_count = 0
    verify_record('projection mask', mask)
    first_extra = None
    for row in read_projected_nodes(Path(mask['path'])):
        x, y, z, sheet_id, actual_id = (row[key] for key in ('x_gu', 'y_gu', 'z_gu', 'sheet_native_id', 'actual_native_id'))
        point = (x, y, z)
        if (point in seen or sheet_id not in sheets or actual_id not in ids
                or any(v >= n for v, n in zip(point, rendered['dimensions']))):
            raise ValueError('projection mask has duplicate, unknown or out-of-domain nodes')
        sheet = sheets[sheet_id]
        if any(not lo <= v <= hi for v, lo, hi in zip(point, sheet['gu_start'], sheet['gu_end'])):
            raise ValueError('projection mask node differs from compiled sheet bounds')
        inclusion = sheet['inclusion']
        pitch = rendered['pitch_mm']
        pitch = pitch if isinstance(pitch, list) else [pitch]*3
        if inclusion['kind'] == 'disk':
            distance = sum((rendered['domain']['minimum_mm'][i]+point[i]*pitch[i]-inclusion['center_mm'][i])**2
                           for i in range(3) if i != sheet['axis'])
            if distance > inclusion['radius_mm']**2:
                raise ValueError('projection mask node outside compiled disk')
        if row['is_extra_projected_node']:
            if sheet_id != actual_id:
                raise ValueError('extra projection native IDs differ')
            if first_extra is None:
                first_extra = row
            extra_count += 1
        seen.add(point)
        counts[sheet_id] += 1
    verify_record('projection mask', mask)
    if any(counts[key] != sheet['node_count'] for key, sheet in sheets.items()) or not extra_count:
        raise ValueError('projection mask counts differ from compiled sheets')
    metadata = dict(schema_version=1, role='simion_background_collision_carrier',
        source_kind='ordinary_operating_pa', source_sha256=sources['background']['sha256'],
        mask_sha256=mask['sha256'], expected_rows=len(seen), expected_extra_nodes=extra_count,
        allowed_native_ids=ids)
    metadata_path = root/'inputs/background_collision_mask.lua'
    wrapper = native_resource_path('export_detached_standalone_pa.lua')
    operations = []
    outputs = []
    for role in roles:
        output = root/'simion/tracing'/f'{role}_collision.pa'
        if str(output.resolve()).casefold() in {str(Path(record['path']).resolve()).casefold()
                for record in [*sources.values(), *reports.values(), mask]}:
            raise ValueError('carrier output must not overwrite an input')
        arguments = ['--nogui','--noprompt','lua',str(wrapper),sources[role]['path'],str(output)]
        immutable = [sources[role], reports[role]]
        if role == 'background':
            arguments += ['--collision-carrier',mask['path'],str(metadata_path)]
            immutable.append(mask)
        operations.append(dict(operation_id='export_'+role+'_collision_carrier',role='SIMION',stage='prepare',
            arguments=arguments,outputs=[str(output)],success_marker='DETACHED_STANDALONE_PA_EXPORT=PASS',
            optional_surface=str(output.with_suffix('.pa-surf')),immutable_input_records=immutable))
        if role == 'background':
            operations[-1]['projection_mask_argument_index'] = len(arguments) - 2
            operations[-1]['first_projected_extra'] = first_extra
        outputs.append(str(output))
    return NativeStagePlan({str(metadata_path):'return '+lua_value(metadata)+'\n'}, (),
                           tuple(operations), tuple(outputs))
