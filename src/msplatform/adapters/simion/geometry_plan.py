"""Pure source-free SIMION geometry build and cold-reopen plans.

The application owns admission, materialization, execution and publication.
"""
from __future__ import annotations
import copy
from pathlib import Path
from typing import Any, Mapping
from .model_types import NativeStagePlan, CompiledSimionGeometry
from . import iob_placement, native_plan_primitives
from .resources import native_resource_path, STRUCTURAL_SEEDS
from .lua_serialization import lua_value
from .particle_source_wire import render_restart_fly2


def geometry_plan_source_paths() -> dict[str, Path]:
    """List the technical plan and its selected operation/placement code."""
    sources = (Path(__file__), Path(native_plan_primitives.__file__), Path(iob_placement.__file__))
    return {path.name: path.resolve(strict=True) for path in sources}


def plan_geometry_build(compiled: CompiledSimionGeometry, *, run_directory: Path,
                        seed_record: Mapping[str, Any], native_path_resource: Path,
                        canonical_neutral_layout: Mapping[str, Any] | None = None,
                        admitted_neutral_members: tuple[dict[str, Any], ...] | None = None,
                        instance_surface_witnesses: Mapping[str, str] | None = None) -> NativeStagePlan:
    """Plan actual raw builds and source-free IOB save/reopen, without writing.

    The supplied structural seed is copied by the admitted owner. Only the
    reviewed Git-controlled four/five-slot seed identities are accepted; no
    author PA is bundled. Tiny neutral placeholders are made privately by Lua.
    Native validation of those seeds remains an explicit subsequent action.
    Raw admitted members are application facts, not a publication proof.
    A solved-field consumer may bind one admitted surface witness per slot;
    raw geometry writes still use their own declared native destinations.
    """
    root = native_plan_primitives.native_ascii_path(run_directory)
    path_resource = native_plan_primitives.native_ascii_path(native_path_resource)
    role = compiled.frontend_geometry.get("role")
    witnesses = {} if instance_surface_witnesses is None else dict(instance_surface_witnesses)
    if instance_surface_witnesses is not None and (
            set(witnesses) != set(compiled.frontend_gems)
            or any(not isinstance(path, str) or not Path(path).is_absolute() for path in witnesses.values())):
        raise ValueError("IOB surface witnesses must bind the exact named geometry slots")
    if role in {"simion_neutral_world_collision_geometry", "simion_neutral_multi_domain_collision_geometry"}:
        multi = role == "simion_neutral_multi_domain_collision_geometry"
        _validate_neutral_build(compiled, multi=multi, canonical_neutral_layout=canonical_neutral_layout,
                                admitted_neutral_members=admitted_neutral_members)
        planner = _plan_neutral_multi_build if multi else _plan_neutral_world_build
        return planner(compiled, root, seed_record, path_resource, witnesses)
    if compiled.frontend_geometry.get("role") in {"simion_rf_ip_geometry", "simion_oa_mr_complete_geometry", "simion_ip_mr_complete_geometry", "simion_rf_oa_geometry"}:
        return _plan_joint_geometry_build(compiled, root, seed_record, path_resource, witnesses)
    if compiled.frontend_geometry.get("role") in {"simion_independent_rf_geometry", "simion_independent_oa_geometry"}:
        return _plan_rf_geometry_build(compiled, root, seed_record, path_resource, witnesses)
    if compiled.frontend_geometry.get("role") != "simion_split_oa_tof_geometry":
        raise ValueError("geometry build requires a current supported assembly or component")
    if witnesses:
        raise ValueError("split geometry slots do not use fractional surface witnesses")
    domains = compiled.frontend_geometry["numerical_domains"]
    names = [name for name in ("parent", "entrance_refinement") if name in domains]
    if "parent" not in domains or set(domains) != set(names):
        raise ValueError("geometry build requires its declared parent and optional fixed refinement")
    count = 3 + len(names)
    if (seed_record.get("bytes"), str(seed_record.get("sha256", "")).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError("geometry bootstrap requires the reviewed structural seed identity")
    native_plan_primitives.absolute_path(Path(seed_record["path"]))
    materializations, operations, rows = {}, [], {}
    empty_control = root / "inputs/no_particles.fly2"
    materializations[str(empty_control)] = render_restart_fly2([])
    specs = {s["role"]:s for s in compiled.downstream_specs}
    projection = root / "inputs/downstream_projection.lua"
    # Existing downstream builders consume the exact legacy projection shape.
    physical = dict(simion={role:specs[role]["template_variables"]["component"]
                           for role in ("flight_tube", "reflectron")})
    detector = specs["detector"]["template_variables"]
    physical["simion"]["detector_body"] = copy.deepcopy(specs["detector"]["physical_detector"])
    # Full original build preconditions need these values, not a fake resolved design.
    contract = compiled.frontend_geometry.get("downstream_build_contract")
    if contract is None:
        raise ValueError("compiled geometry lacks the actual downstream build contract")
    physical["simion"]["detector_marker"] = copy.deepcopy(contract["simion_detector_marker"])
    materializations[str(projection)] = "return " + lua_value(dict(contract, physical_geometry=physical)) + "\n"
    for spec in compiled.downstream_specs:
        role = spec["role"]
        gem, raw = root/"inputs"/(role+".gem"), root/"simion/geometry"/(role+".pa#")
        materializations[str(gem)] = spec["template_text"]
        builder = native_resource_path("build_"+("reflectron" if role=="reflectron" else role)+"_variant.lua")
        surfaces = [str(raw.with_suffix(".pa-surf"))] if role != "reflectron" else []
        operations.append(native_plan_primitives.operation("geometry_"+role, "prepare",
            ["lua",str(builder),str(gem),str(raw),str(projection),"geometry-only"],
            [str(raw),*surfaces], "BUILD_GEOMETRY=PASS ROLE="+role))
        instance = spec["native_instance"]
        mesh = contract["simion_geometry_build"][role]
        cells = ([detector["mmgu_xy"],detector["mmgu_xy"],detector["mmgu_z"]] if role=="detector"
                 else [mesh["cell_axial_mm"],mesh["cell_radial_mm"],mesh["cell_radial_mm"]])
        rows[role] = dict(role=role, path=str(raw),
            grid={**{k:instance[k] for k in ("nx","ny","nz")},
                  **dict(zip(("dx_mm","dy_mm","dz_mm"),cells,strict=True))},
            placement=dict(x_mm=instance["x_mm"],y_mm=instance["y_mm"],z_mm=instance["z_mm"],
                           az_deg=instance["az_deg"],el_deg=0.,rt_deg=0.,scale=1.))
    for name in names:
        domain = domains[name]
        gem, raw = root/"inputs"/("frontend_"+name+".gem"), root/"simion/geometry"/("frontend_"+name+".pa#")
        materializations[str(gem)] = compiled.frontend_gems[name]
        grid = dict(domain["dimensions"], **{f"d{a}_mm":domain["cell_mm_xyz"][a] for a in "xyz"})
        audit = root/"inputs"/("frontend_"+name+"_build.lua")
        materializations[str(audit)] = "return " + lua_value(dict(schema_version=1,
            role="simion_frontend_raw_geometry",domain_id=name,gem=str(gem),output=str(raw),grid=grid,
            physical_samples=compiled.frontend_geometry["raw_physical_samples"][name])) + "\n"
        operations.append(native_plan_primitives.operation("geometry_"+name, "prepare",
            ["lua",str(native_resource_path("build_frontend_geometry.lua")),str(audit)],
            [str(raw)], "BUILD_GEOMETRY=PASS ROLE="+name))
        role = "accelerator" if name=="parent" else name
        rows[role] = dict(role=role,path=str(raw),grid=grid,
            placement=dict(**{a+"_mm":domain["instance_origin_mm"][a] for a in "xyz"},
                           az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.))
    ordered = [rows[role] for role in ("flight_tube","reflectron","accelerator","detector",
                                      *(("entrance_refinement",) if count==5 else ()))]
    for index,row in enumerate(ordered,1):
        row.update(instance_index=index,priority_number=index)
    seed = root/"simion/geometry/iob_seed"/(str(count)+"_instance_seed.iob")
    iob = root/"simion/geometry/geometry.iob"
    spec_path = root/"inputs/geometry_iob.lua"
    materializations[str(spec_path)] = "return " + lua_value(dict(schema_version=1,
        role="single_reflection_iob_build",instances=ordered,seed_iob=str(seed),output_iob=str(iob),
        empty_particle_control=str(empty_control),
        bootstrap_paths=[str(seed.parent/f"iob_seed_placeholder_{i:02d}.pa0") for i in range(1,count+1)])) + "\n"
    for mode in ("build_geometry","verify_geometry"):
        operations.append(native_plan_primitives.operation(mode,"prepare",["lua",str(native_resource_path("build_geometry_iob.lua")),
            str(spec_path),mode,str(path_resource)], [str(iob),str(iob.with_suffix(".fly2"))] if mode=="build_geometry" else [],
            "SINGLE_REFLECTION_GEOMETRY_IOB"+("_REOPEN" if mode=="verify_geometry" else "")+"=PASS"))
    outputs = tuple(dict.fromkeys(path for op in operations for path in op["outputs"]))
    return NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),
                           tuple(operations),outputs)


def _validate_neutral_build(compiled, *, multi, canonical_neutral_layout, admitted_neutral_members):
    from . import generic_geometry as neutral

    geometry = compiled.frontend_geometry
    if 'producer_validated_members' in geometry:
        validate = (neutral.validate_published_multi_domain_geometry if multi
                    else neutral.validate_published_neutral_geometry)
        validate(compiled, canonical_neutral_layout=canonical_neutral_layout)
        return
    snapshot = copy.deepcopy(geometry['source_snapshot'])
    numerics = neutral._multi_numerics(geometry) if multi else neutral._neutral_numerics(geometry)
    if (not isinstance(canonical_neutral_layout, Mapping)
            or canonical_neutral_layout != snapshot['composition_plan']
            or not isinstance(admitted_neutral_members, tuple) or not admitted_neutral_members):
        raise ValueError('raw neutral geometry planning requires its admitted canonical plan and members')
    render = neutral._compile_multi_from_members if multi else neutral._compile_generic_from_members
    rebuilt = render(snapshot, numerics=numerics, members=admitted_neutral_members)
    if rebuilt != compiled:
        raise ValueError('multi-domain geometry differs from canonical source' if multi
                         else 'neutral geometry differs from its canonical source snapshot')


def _plan_neutral_multi_build(compiled, root, seed_record, path_resource, instance_witnesses):
    """Build each complete collision domain in its own N-slot geometry IOB."""
    geometry=compiled.frontend_geometry; names=geometry['domain_order']; count=len(names)
    if count not in STRUCTURAL_SEEDS:
        raise ValueError('no registered geometry structural seed for this domain count')
    if set(compiled.frontend_gems)!=set(names) or (seed_record.get('bytes'),str(seed_record.get('sha256','')).lower())!=STRUCTURAL_SEEDS[count]:
        raise ValueError('multi-domain geometry requires its registered N-slot seed')
    native_plan_primitives.absolute_path(Path(seed_record['path']))
    control=root/'inputs/no_particles.fly2';seed=root/'simion/geometry/iob_seed'/f'{count}_instance_seed.iob';iob=root/'simion/geometry/geometry.iob';spec=root/'inputs/geometry_iob.lua'
    materializations={str(control):render_restart_fly2([])};operations=[];rows=[]
    for index,name in enumerate(names,1):
        role=f'domain_{index:02d}';geo=geometry['domains'][name];dims=geo['dimensions'];pitch=geo['pitch_mm'];origin=geo['domain']['minimum_mm']
        grid=dict(zip(('nx','ny','nz'),dims,strict=True),dx_mm=pitch,dy_mm=pitch,dz_mm=pitch)
        raw=root/'simion/geometry'/(role+'.pa#');surface=raw.with_suffix('.pa-surf');witness=root/'results'/(role+'_surface.parquet');state=root/'results'/(role+'_surface_state.json')
        gem=root/'inputs'/(role+'.gem');audit=root/'inputs'/(role+'_build.lua');samples=copy.deepcopy(geo['physical_samples'])
        materializations[str(gem)]=compiled.frontend_gems[name]
        materializations[str(audit)]='return '+lua_value(dict(schema_version=1,role='simion_frontend_raw_geometry',domain_id=role,gem=str(gem),output=str(raw),grid=grid,physical_samples=samples,electrode_witness_ids=geo['electrode_witness_ids'],fractional_surface=str(surface),surface_witnesses=str(witness),surface_state=str(state)))+'\n'
        rows.append(dict(role=role,instance_index=index,priority_number=index,path=str(raw),fractional_surface=str(surface),surface_witnesses=instance_witnesses.get(name, str(witness)),surface_state=str(state),grid=grid,physical_samples=samples,electrode_witness_ids=geo['electrode_witness_ids'],rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)))
        operation=native_plan_primitives.operation('geometry_'+role,'prepare',['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],[str(raw),str(witness),str(state)],'BUILD_GEOMETRY=PASS ROLE='+role)
        operation['optional_surface']=str(surface);operation['asset_id']=name;operations.append(operation)
    materializations[str(spec)]='return '+lua_value(dict(schema_version=1,role='neutral_multi_geometry_iob_build',instances=rows,seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,count+1)]))+'\n'
    for mode in ('build_geometry','verify_geometry'):
        operations.append(native_plan_primitives.operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),str(spec),mode,str(path_resource)],[str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],'NEUTRAL_MULTI_GEOMETRY_IOB'+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs=tuple(dict.fromkeys(path for operation in operations for path in operation['outputs']))
    return NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)


def _plan_neutral_world_build(compiled, root, seed_record, path_resource, instance_witnesses):
    """Build and cold-reopen one explicitly positioned raw collision PA."""
    geometry = compiled.frontend_geometry
    if set(compiled.frontend_gems) != {'world'} or (seed_record.get('bytes'), str(seed_record.get('sha256', '')).lower()) != STRUCTURAL_SEEDS[1]:
        raise ValueError('neutral world geometry requires its registered one-slot seed')
    native_plan_primitives.absolute_path(Path(seed_record['path']))
    dims = geometry['dimensions']; pitch = geometry['pitch_mm']; origin = geometry['domain']['minimum_mm']
    grid = dict(zip(('nx','ny','nz'),dims,strict=True), dx_mm=pitch, dy_mm=pitch, dz_mm=pitch)
    raw=root/'simion/geometry/world.pa#'; surface=raw.with_suffix('.pa-surf'); witnesses=root/'results/world_surface.parquet'; state=root/'results/world_surface_state.json'
    gem=root/'inputs/world.gem'; audit=root/'inputs/world_build.lua'; control=root/'inputs/no_particles.fly2'
    seed=root/'simion/geometry/iob_seed/1_instance_seed.iob'; iob=root/'simion/geometry/geometry.iob'; spec=root/'inputs/geometry_iob.lua'
    samples=copy.deepcopy(geometry['physical_samples'])
    materializations={str(gem):compiled.frontend_gems['world'], str(control):render_restart_fly2([]),
        str(audit):'return '+lua_value(dict(schema_version=1,role='simion_frontend_raw_geometry',domain_id='world',gem=str(gem),output=str(raw),grid=grid,physical_samples=samples,electrode_witness_ids=geometry['electrode_witness_ids'],fractional_surface=str(surface),surface_witnesses=str(witnesses),surface_state=str(state)))+'\n'}
    row=dict(role='world',instance_index=1,priority_number=1,path=str(raw),fractional_surface=str(surface),surface_witnesses=instance_witnesses.get('world', str(witnesses)),surface_state=str(state),grid=grid,physical_samples=samples,electrode_witness_ids=geometry['electrode_witness_ids'],rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.))
    materializations[str(spec)]='return '+lua_value(dict(schema_version=1,role='neutral_world_geometry_iob_build',instances=[row],seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),bootstrap_paths=[str(seed.parent/'iob_seed_placeholder_01.pa0')]))+'\n'
    operation=native_plan_primitives.operation('geometry_world','prepare',['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],[str(raw),str(witnesses),str(state)],'BUILD_GEOMETRY=PASS ROLE=world')
    operation['optional_surface']=str(surface)
    operations=[operation]
    for mode in ('build_geometry','verify_geometry'):
        operations.append(native_plan_primitives.operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),str(spec),mode,str(path_resource)],[str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],'NEUTRAL_WORLD_GEOMETRY_IOB'+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs=tuple(dict.fromkeys(path for operation in operations for path in operation['outputs']))
    return NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)


def _plan_joint_geometry_build(compiled, root, seed_record, path_resource, instance_witnesses):
    """Use the existing geometry owner for explicit joint physical assets."""
    geometry = compiled.frontend_geometry
    rf_ip = geometry["role"] == "simion_rf_ip_geometry"
    rf_oa = geometry["role"] == "simion_rf_oa_geometry"
    ip_mr = geometry["role"] == "simion_ip_mr_complete_geometry"
    single_parent = rf_ip or rf_oa
    names = list(compiled.frontend_gems)
    count = 1 if single_parent else len(names) if ip_mr else 3
    if ip_mr and count not in (3, 4):
        raise ValueError("IP閳ユ彈R geometry requires three or four complete local assets")
    if ip_mr:
        plan = geometry['composition_plan']
        projects = {name:plan['components'][name]['component_id'] for name in plan['scope']['instance_ids']}
        ips = [name for name,project in projects.items() if project == 'ion_processor']
        mrs = [name for name,project in projects.items() if project == 'multi_reflection_tof']
        rfs = [name for name,project in projects.items() if project == 'rf_multipole_ion_optics']
        if len(ips) != 1 or len(mrs) != 1 or len(rfs) != count-3 or len(projects) != count-1:
            raise ValueError('IP閳ユ彈R geometry selected components differ')
        expected = {ips[0]:ips[0],mrs[0]+'_analyzer':mrs[0],mrs[0]+'_detector':mrs[0]}
        if rfs: expected[rfs[0]] = rfs[0]
        if geometry['asset_components'] != expected or set(names) != set(expected):
            raise ValueError('IP閳ユ彈R geometry asset roles differ')
        poses = {row['instance_id']:row['transform'] for row in plan['composition']['instances']}
        if geometry['asset_poses'] != {asset:poses[component] for asset,component in expected.items()}:
            raise ValueError('IP閳ユ彈R geometry asset poses differ')
    if len(names) != count or (seed_record.get("bytes"), str(seed_record.get("sha256", "")).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError("joint geometry requires the exact asset count and reviewed structural seed")
    native_plan_primitives.absolute_path(Path(seed_record["path"]))
    if single_parent:
        from msplatform.adapters.simion.gem_domain import _numerical_box
        domain = geometry["parent_domain"]
        box, dimensions = _numerical_box(domain["pa_bounds_mm"], domain["cell_mm_xyz"])
        domains = {"parent": dict(dimensions=dimensions, cell_mm_xyz=domain["cell_mm_xyz"],
                   instance_origin_mm={a: box[a+"_min"] for a in "xyz"})}
        if names != ["parent"]:
            raise ValueError("RF閳ユ彂P requires exactly its parent geometry asset")
    else:
        domains = geometry["numerical_domains"]
    samples = geometry.get("raw_physical_samples")
    if set(domains) != set(names) or not isinstance(samples, Mapping) or set(samples) != set(names):
        raise ValueError("joint geometry requires represented samples for every exact asset")
    materializations, operations, instances = {}, [], []
    for index, name in enumerate(names, 1):
        domain = domains[name]
        rows = samples[name]
        if not isinstance(rows, list) or not rows or not any(row.get("metal") is False for row in rows):
            raise ValueError("joint geometry requires explicit represented metal and vacuum samples")
        if not any(row.get("metal") is not False and type(row.get("electrode_id")) is int and row["electrode_id"] > 0 for row in rows):
            raise ValueError("joint geometry requires a positive physical metal sample")
        if single_parent:
            allowed = {value for mapping in geometry["electrode_bindings"].values() for value in mapping.values()}
        else:
            allowed = set(geometry["electrode_bindings"][geometry["asset_components"][name]].values())
        if any(type(value) is not int or value <= 0 for value in allowed):
            raise ValueError("joint geometry mappings require positive native electrode IDs")
        sampled = set()
        for row in rows:
            gu = row.get("gu")
            if (not isinstance(gu, list) or len(gu) != 3 or any(type(v) is not int or v < 0 or v >= domain["dimensions"]["n"+a] for v,a in zip(gu,"xyz",strict=True))):
                raise ValueError("joint geometry witness grid coordinate differs")
            if row.get("metal") is not False:
                eid = row.get("electrode_id")
                if type(eid) is not int or (eid not in allowed and not (single_parent and eid == 0)):
                    raise ValueError("joint geometry sample has undeclared native electrode ID")
                if eid > 0: sampled.add(eid)
        if single_parent and sampled != allowed:
            raise ValueError("RF閳ユ彂P witnesses must cover all physical groups")
        zero = [row for row in rows if row.get("electrode_id") == 0]
        if (single_parent and (len(zero) != 1 or zero[0].get("metal") is not True or zero[0].get("label") != "declared_grounded_pa_face" or zero[0].get("gu") != [0, 0, 0])) or (not single_parent and zero):
            raise ValueError("numeric zero is reserved for the explicit RF閳ユ彂P grounded PA face")
        grid = dict(domain["dimensions"], **{"d"+a+"_mm":domain["cell_mm_xyz"][a] for a in "xyz"})
        raw = root/"simion/geometry"/(name+".pa#")
        surface, witnesses = raw.with_suffix(".pa-surf"), root/"results"/(name+"_surface.parquet")
        gem, audit = root/"inputs"/(name+".gem"), root/"inputs"/(name+"_build.lua")
        materializations[str(gem)] = compiled.frontend_gems[name]
        state = root/"results"/(name+"_surface_state.json") if ip_mr else None
        audit_fields=dict(schema_version=1, role="simion_frontend_raw_geometry", domain_id=name,
            gem=str(gem), output=str(raw), grid=grid, physical_samples=rows,
            fractional_surface=str(surface), surface_witnesses=str(witnesses))
        if state is not None: audit_fields['surface_state']=str(state)
        materializations[str(audit)] = "return "+lua_value(audit_fields)+"\n"
        operation=native_plan_primitives.operation("geometry_"+name, "prepare",
            ["lua", str(native_resource_path("build_frontend_geometry.lua")), str(audit)],
            [str(raw), str(witnesses), str(state)] if ip_mr else [str(raw), str(surface), str(witnesses)], "BUILD_GEOMETRY=PASS ROLE="+name)
        if ip_mr: operation['optional_surface']=str(surface)
        operations.append(operation)
        if single_parent:
            rotation = [[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]]
            placement = dict(**{a+"_mm":domain["instance_origin_mm"][a] for a in "xyz"},
                             az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)
        else:
            transform = geometry["asset_poses"][name]
            rotation = transform["rotation"]
            placement = iob_placement.rigid_iob_placement(transform, origin_mm=[domain["instance_origin_mm"][a] for a in "xyz"])
        instance=dict(role=name, instance_index=index, priority_number=index, path=str(raw),
            fractional_surface=str(surface), surface_witnesses=instance_witnesses.get(name, str(witnesses)), grid=grid,
            physical_samples=rows, rotation=rotation, placement=placement)
        if state is not None: instance['surface_state']=str(state)
        instances.append(instance)
    control = root/"inputs/no_particles.fly2"
    materializations[str(control)] = render_restart_fly2([])
    seed = root/"simion/geometry/iob_seed"/(str(count)+"_instance_seed.iob")
    iob, spec = root/"simion/geometry/geometry.iob", root/"inputs/geometry_iob.lua"
    role = "rf_oa_geometry_iob_build" if rf_oa else "rf_ip_geometry_iob_build" if rf_ip else "ip_mr_geometry_iob_build" if ip_mr else "oa_mr_geometry_iob_build"
    marker = "RF_OA_GEOMETRY_IOB" if rf_oa else "RF_IP_GEOMETRY_IOB" if rf_ip else "IP_MR_GEOMETRY_IOB" if ip_mr else "OA_MR_GEOMETRY_IOB"
    materializations[str(spec)] = "return "+lua_value(dict(schema_version=1, role=role, instances=instances,
        seed_iob=str(seed), output_iob=str(iob), empty_particle_control=str(control),
        bootstrap_paths=[str(seed.parent/f"iob_seed_placeholder_{i:02d}.pa0") for i in range(1,count+1)]))+"\n"
    for mode in ("build_geometry", "verify_geometry"):
        operations.append(native_plan_primitives.operation(mode,"prepare",["lua",str(native_resource_path("build_geometry_iob.lua")),
            str(spec),mode,str(path_resource)], [str(iob),str(iob.with_suffix(".fly2"))] if mode=="build_geometry" else [],
            marker+("_REOPEN" if mode=="verify_geometry" else "")+"=PASS"))
    outputs = tuple(dict.fromkeys(path for operation in operations for path in operation["outputs"]))
    return NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)


def _plan_rf_geometry_build(compiled, root, seed_record, path_resource, instance_witnesses):
    """Use the same native owner and IOB transport for independent RF arrays."""
    geometry = compiled.frontend_geometry
    names = geometry['composition_plan']['scope']['instance_ids']
    count = len(names)
    if count not in STRUCTURAL_SEEDS or (seed_record.get('bytes'), str(seed_record.get('sha256', '')).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError('RF geometry requires the registered matching structural seed')
    native_plan_primitives.absolute_path(Path(seed_record['path']))
    poses = {row['instance_id']: row['transform'] for row in geometry['composition_plan']['composition']['instances']}
    materializations, operations, instances = {}, [], []
    for index, name in enumerate(names, 1):
        domain = geometry['numerical_domains'][name]
        grid = dict(domain['dimensions'], **{'d'+axis+'_mm': domain['cell_mm_xyz'][axis] for axis in 'xyz'})
        raw = root/'simion/geometry'/(name+'.pa#')
        surface, witnesses = raw.with_suffix('.pa-surf'), root/'results'/(name+'_surface.parquet')
        empty_surface = domain.get('symmetry') == 'mirror_x' and domain.get('surface') == 'none'
        state = root/'results'/(name+'_surface_state.json')
        gem, audit = root/'inputs'/(name+'.gem'), root/'inputs'/(name+'_build.lua')
        materializations[str(gem)] = compiled.frontend_gems[name]
        samples = geometry['raw_physical_samples'][name]
        if not samples or not any(row.get('metal') is False for row in samples):
            raise ValueError('RF geometry requires physical metal and vacuum witnesses')
        materializations[str(audit)] = 'return '+lua_value(dict(schema_version=1,
            role='simion_frontend_raw_geometry', domain_id=name, gem=str(gem), output=str(raw), grid=grid,
            physical_samples=samples, fractional_surface=str(surface), surface_witnesses=str(witnesses),
            **({'surface_state': str(state), 'mirror_x': True} if empty_surface else {})))+'\n'
        operation = native_plan_primitives.operation('geometry_'+name,'prepare',
            ['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],
            [str(raw),str(witnesses),str(state)] if empty_surface else [str(raw),str(surface),str(witnesses)],'BUILD_GEOMETRY=PASS ROLE='+name)
        if empty_surface:
            operation['optional_surface'] = str(surface)
        operations.append(operation)
        transform = poses[name]
        rotation = transform['rotation']
        placement = iob_placement.rigid_iob_placement(transform, origin_mm=[domain['instance_origin_mm'][axis] for axis in 'xyz'])
        instances.append(dict(role=name, instance_index=index, priority_number=index, path=str(raw),
            fractional_surface=str(surface), surface_witnesses=instance_witnesses.get(name, str(witnesses)),grid=grid,
            **({'surface_state': str(state)} if empty_surface else {}),
            physical_samples=samples, rotation=rotation,
            placement=placement))
    control = root/'inputs/no_particles.fly2'
    materializations[str(control)] = render_restart_fly2([])
    seed = root/'simion/geometry/iob_seed'/(str(count)+'_instance_seed.iob')
    iob = root/'simion/geometry/geometry.iob'
    spec = root/'inputs/geometry_iob.lua'
    materializations[str(spec)] = 'return '+lua_value(dict(schema_version=1,role=('independent_oa_geometry_iob_build' if geometry['role']=='simion_independent_oa_geometry' else 'independent_rf_geometry_iob_build'),
        instances=instances, seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),
        bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,count+1)]))+'\n'
    for mode in ('build_geometry','verify_geometry'):
        operations.append(native_plan_primitives.operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),
            str(spec),mode,str(path_resource)], [str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],
            ('INDEPENDENT_OA_GEOMETRY_IOB' if geometry['role']=='simion_independent_oa_geometry' else 'INDEPENDENT_RF_GEOMETRY_IOB')+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs = tuple(dict.fromkeys(path for op in operations for path in op['outputs']))
    return NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)
