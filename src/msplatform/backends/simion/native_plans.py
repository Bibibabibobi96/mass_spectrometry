"""Real SIMION operation plans; the existing execution owner alone runs/publishes."""
from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.adapters.simion import model_types
from .fields import prepare_field_design
from .field_identity import frontend_field_identity, working_point_member_id, _require_sha256, render_audit_spec
from msplatform.adapters.simion.resources import native_resource_path, STRUCTURAL_SEEDS
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.particle_source_wire import render_restart_fly2


def preflight_frontend_resources(design: dict, limits: dict, *, reused_member_ids: tuple[str, ...] | list[str] = ()) -> dict:
    """Reject impossible direct-field budgets without predicting process peaks.

    SIMION 2020 uses 8 bytes/node on disk and about 10 in RAM. Each numerical
    domain publishes its declared common working fields. Parent Refine/export opens two
    parent arrays; a patch boundary transfer opens parent plus patch, then
    Refine/export opens two patch arrays. Published fields and construction scratch
    determine the cold disk floor. Headers and process overhead are excluded.
    """
    kinds = [point['kind'] for point in (design.get('working_points') or [])]
    expected_kinds = ['carrier_off', *[kind for kind in kinds if kind == 'rf_reference'],
                      *(['pulse_delta'] if 'pulse_delta' in kinds else [])]
    if (design.get("schema_version") != 3
            or design.get("role") != "frontend_native_field_design"
            or design.get("surface") != "none"
            or kinds != expected_kinds):
        raise ValueError("frontend resource preflight requires ordered OFF, RF and optional pulse fields")
    field_count = len(design["working_points"])
    members = [working_point_member_id(point) for point in design["working_points"]]
    if len(members) != len(set(members)) or len(reused_member_ids) != len(set(reused_member_ids)) or not set(reused_member_ids) <= set(members):
        raise ValueError("frontend reused members must be unique actual working members")
    missing_count = len(set(members) - set(reused_member_ids))
    domains = design.get("domains", [])
    if ([row.get("domain_id") for row in domains] not in
            (["parent"], ["parent", "entrance_refinement"])
            or domains[0].get("boundary_policy") != "native_zero_neumann"
            or (len(domains) == 2 and (domains[1].get("boundary_policy") != "parent_dirichlet"
                or domains[1].get("parent_domain_id") != "parent"))):
        raise ValueError("frontend resources require ordered parent and optional entrance refinement domains")
    arrays = []
    for domain in domains:
        dimensions = [domain["dimensions"][axis] for axis in ("nx", "ny", "nz")]
        if any(type(value) is not int or value < 2 for value in dimensions):
            raise ValueError(f"{domain['domain_id']}: resource dimensions must be positive PA grid sizes")
        nodes = math.prod(dimensions)
        arrays.append(dict(domain_id=domain["domain_id"], nodes=nodes,
                           disk_payload_bytes=nodes * 8, ram_bytes=nodes * 10))
    parent_nodes = arrays[0]["nodes"]
    patch_nodes = arrays[1]["nodes"] if len(arrays) == 2 else 0
    total_nodes = parent_nodes + patch_nodes
    disk_floor = 8 * missing_count * total_nodes
    ram_floor = max(20 * parent_nodes, 10 * total_nodes, 20 * patch_nodes)
    cache_peak = 0
    preceding_nodes = 0
    if missing_count:
        for array in arrays:
            cache_peak = max(cache_peak, 8 * (
                missing_count * preceding_nodes + (missing_count + 2) * array["nodes"]))
            preceding_nodes += array["nodes"]
        cache_peak = max(cache_peak, disk_floor)
    required = () if not missing_count else (
        ("transient_run_directory_bytes", disk_floor),
        ("process_tree_working_set_bytes", ram_floor),
    )
    for name, floor in required:
        limit = limits[name]
        if type(limit) is not int or limit <= floor:
            raise ValueError(f"frontend mandatory PA lower bound {name}={floor} requires positive "
                             f"headroom; budget={limit}. Headers, other payloads and process overhead "
                             "are excluded; this is not a peak guarantee.")
    return dict(domain_arrays=arrays, working_point_count=field_count, missing_working_member_count=missing_count, runtime_array_count=field_count * len(arrays),
        mandatory_new_disk_payload_bytes_lower_bound=disk_floor,
        construction_process_array_bytes_lower_bound=ram_floor,
        flight_process_array_bytes_lower_bound=10 * field_count * total_nodes,
        cache_miss_new_disk_payload_bytes_lower_bound=cache_peak,
        scope="mandatory_array_lower_bounds_only__headers_other_payloads_and_process_overhead_excluded",
        cache_policy="each_domain_publishes_only_common_standalone_fields__not_a_rebuild_decision")


def plan_analytic_ground_carriers(model, *, boundary_conditions: Mapping, run_directory: Path, native_path_resource: Path) -> model_types.NativeStagePlan:
    """Plan private geometry regeneration and independently verified zero-ground PAs."""
    from .model import model_geometry, require_prepared_model

    document = require_prepared_model(model)
    if boundary_conditions != {'flight_tube': 'ground_dirichlet_zero_outer_homogeneous_neumann', 'detector': 'ground_dirichlet_zero_outer_homogeneous_neumann'}:
        raise ValueError('analytic ground requires explicit grounded-electrode and homogeneous-Neumann boundary conditions for both domains')
    geometry = model_geometry(model, downstream_drive=True)
    if geometry.frontend_geometry.get('role') != 'simion_split_oa_tof_geometry':
        raise ValueError('analytic ground requires the explicit split OA–TOF model')
    tof = geometry.frontend_geometry['tof_instance_id']
    rows = [row for row in document['native_drive_rows']
            if row.get('instance_id') == tof and any(
                target.get('domain') in {'flight_tube', 'detector'}
                for target in row.get('native_targets', []))]
    if (len(rows) != 1 or rows[0].get('kind') != 'static' or isinstance(rows[0].get('voltage_v'), bool)
            or rows[0].get('voltage_v') != 0):
        raise ValueError('analytic ground requires a unique static zero boundary')
    for role in ('flight_tube', 'detector'):
        targets = [target for target in rows[0]['native_targets'] if target.get('domain') == role]
        if targets != [dict(domain=role, electrode_id=1)]:
            raise ValueError('analytic ground requires the exact sole grounded electrode')
    root, path_resource = _native_ascii(run_directory), _native_ascii(native_path_resource)
    contract = geometry.frontend_geometry['downstream_build_contract']
    specs = {row['role']: row for row in geometry.downstream_specs}
    physical = dict(simion={role: copy.deepcopy(specs[role]['template_variables']['component'])
                            for role in ('flight_tube', 'reflectron')})
    physical['simion']['detector_body'] = copy.deepcopy(specs['detector']['physical_detector'])
    physical['simion']['detector_marker'] = copy.deepcopy(contract['simion_detector_marker'])
    projection, authority = root/'inputs/ground_projection.lua', root/'inputs/ground_authority.lua'
    materializations = {
        str(projection): 'return ' + lua_value(dict(contract, physical_geometry=physical)) + '\n',
        str(authority): 'return ' + lua_value(dict(schema_version=1, role='analytic_zero_ground',
            electrode_id=1, voltage_v=0, boundary_condition='ground_dirichlet_zero_outer_homogeneous_neumann')) + '\n',
    }
    operations, outputs = [], []
    for role in ('flight_tube', 'detector'):
        gem, raw = root/'inputs'/(role+'.gem'), root/'simion/ground_raw'/(role+'.pa#')
        output = root/'simion/ground_carriers'/(role+'.pa')
        materializations[str(gem)] = specs[role]['template_text']
        operations.append(_operation('ground_geometry_'+role, 'prepare', ['lua',
            str(native_resource_path('build_'+role+'_variant.lua')), str(gem), str(raw), str(projection),
            'geometry-only'], [str(raw), str(raw.with_suffix('.pa-surf'))], 'BUILD_GEOMETRY=PASS ROLE='+role))
        for mode in ('build', 'verify'):
            operations.append(_operation('ground_'+mode+'_'+role, 'prepare', ['lua',
                str(native_resource_path('raw_collision_pa.lua')), mode, str(raw), str(output),
                str(path_resource), '-', str(authority)], [str(output), str(output.with_suffix('.pa-surf'))]
                if mode == 'build' else [], 'ANALYTIC_ZERO_GROUND_'+mode.upper()+'=PASS'))
        outputs.extend((str(output), str(output.with_suffix('.pa-surf'))))
    return model_types.NativeStagePlan(materializations, (), tuple(operations), tuple(outputs))


def rigid_iob_placement(transform, *, origin_mm=(0., 0., 0.)):
    """Project the existing proper-rotation convention to official IOB controls.

    This is the single representation conversion used by RF and dual-cone;
    scientific position/vector transforms remain owned by RigidTransform.
    """
    from msplatform.contracts.rigid_transform import RigidTransform

    RigidTransform.from_contract(transform)
    rotation, translation = transform['rotation'], transform['translation_mm']
    cos_el = math.hypot(rotation[0][0], rotation[2][0])
    el = math.atan2(rotation[1][0], cos_el)
    if cos_el > 0.:
        az, rt = math.atan2(-rotation[2][0], rotation[0][0]), math.atan2(-rotation[1][2], rotation[1][1])
    else:
        az, rt = math.atan2(rotation[0][2], rotation[2][2]), 0.
    world_origin = [sum(rotation[a][k] * origin_mm[k] for k in range(3)) + translation[a] for a in range(3)]
    return dict(zip(('x_mm', 'y_mm', 'z_mm'), world_origin, strict=True),
                az_deg=math.degrees(az), el_deg=math.degrees(el), rt_deg=math.degrees(rt),
                scale=1., ox=0., oy=0., oz=0.)


def _operation(name: str, stage: str, arguments: list[str], outputs: list[str], marker: str) -> dict:
    return dict(operation_id=name, role="SIMION", stage=stage,
        arguments=["--nogui", "--noprompt", *arguments], outputs=outputs, success_marker=marker)


def _absolute(path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("native plan destinations must be explicit absolute paths")
    return path


def _native_ascii(path: Path) -> Path:
    """Consume the existing owner's projection; never invent another alias."""
    path=_absolute(path)
    if not str(path).isascii():
        raise ValueError("Lua path transport requires the public owner's ASCII native projection")
    return path



def plan_split_scalar_world_build(projection: Mapping[str, Any], *, run_directory: Path,
                                  seed_record: Mapping[str, Any], native_path_resource: Path, canonical_run_directory: Path | None = None) -> model_types.NativeStagePlan:
    """Plan existing native background build/reopen and five-slot world IOB."""
    root = _native_ascii(run_directory)
    path_resource = _native_ascii(native_path_resource)
    if projection.get("role") != "split_scalar_world_projection":
        raise ValueError("authenticated split scalar world projection required")
    if (seed_record.get("bytes"), str(seed_record.get("sha256", "")).lower()) != STRUCTURAL_SEEDS[5]:
        raise ValueError("split scalar world requires the reviewed five-slot seed")
    _absolute(Path(seed_record["path"]))
    background = root / "simion/world/background.pa"
    slots = copy.deepcopy(projection["slots"])
    if slots[0]["path"] != str(background):
        raise ValueError("world projection background differs from owned destination")
    if canonical_run_directory is not None:
        slots[0]["path"] = str(_native_ascii(canonical_run_directory) / "simion/world/background.pa")
    grid = projection["grid"]
    args = [str(background), *map(str, grid["dimensions"]),
            *(format(value, ".17g") for value in grid["pitch_mm"]), str(path_resource)]
    seed = root / "inputs/world_seed/5_instance_seed.iob"
    control = root / "inputs/world_empty.fly2"
    iob = (_native_ascii(canonical_run_directory) if canonical_run_directory is not None else root) / "simion/world/world.iob"
    spec = root / "inputs/world_iob.lua"
    materializations = {str(control): render_restart_fly2([]), str(spec): "return " + lua_value(dict(
        schema_version=1, role="split_scalar_world_iob_build", instances=slots,
        background_probes=projection["background_probes"], seed_iob=str(seed), output_iob=str(iob),
        preserve_canonical_output=canonical_run_directory is not None,
        preserve_canonical_instances=canonical_run_directory is not None,
        empty_particle_control=str(control),
        bootstrap_paths=[str(seed.parent / f"iob_seed_placeholder_{index:02d}.pa0") for index in range(1,6)])) + "\n"}
    operations = (
        _operation("background_build", "prepare", ["lua",str(native_resource_path("create_numerical_background.lua")),*args],
                   [str(background)], "NUMERICAL_CARRIER_REOPEN=PASS"),
        _operation("background_verify", "prepare", ["lua",str(native_resource_path("reopen_numerical_background.lua")),*args],
                   [], "NUMERICAL_CARRIER_COLD_REOPEN=PASS"),
        _operation("collision_iob_build", "prepare", ["lua",str(native_resource_path("build_geometry_iob.lua")),str(spec),"build_geometry",str(path_resource)],
                   [str(iob),str(iob.with_suffix(".fly2"))], "SINGLE_REFLECTION_GEOMETRY_IOB=PASS"),
        _operation("collision_iob_verify", "prepare", ["lua",str(native_resource_path("build_geometry_iob.lua")),str(spec),"verify_geometry",str(path_resource)],
                   [], "SPLIT_SCALAR_WORLD_PRIORITY=PASS"),
    )
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),operations,
        tuple(path for row in operations for path in row["outputs"]))


def plan_split_scalar_world_tracing(projection: Mapping[str, Any], *, world_iob_record: Mapping[str, Any],
                                     program: str, native_source_rows: list[dict], run_directory: Path,
                                     native_path_resource: Path, canonical_run_directory: Path | None = None) -> model_types.NativeStagePlan:
    """Plan a source-bearing copy of the verified five-slot world workbench."""
    root = _native_ascii(run_directory)
    path_resource = _native_ascii(native_path_resource)
    if projection.get("role") != "split_scalar_world_projection":
        raise ValueError("verified split scalar world projection required")
    from .split_scalar_workbench import WORLD_SLOTS
    if projection.get("role_slots") != WORLD_SLOTS or [row.get("role") for row in projection["slots"]] != list(WORLD_SLOTS):
        raise ValueError("split scalar world slot roles differ")
    for index, row in enumerate(projection["slots"], 1):
        if row.get("instance_index") != index or row.get("priority_number") != index:
            raise ValueError("split scalar world slot priority differs")
        _native_ascii(Path(row["path"]))
    seed = _native_ascii(Path(world_iob_record["path"]))
    if (seed.suffix.lower() != ".iob" or type(world_iob_record.get("bytes")) is not int or world_iob_record["bytes"] <= 0):
        raise ValueError("verified source-free world IOB record required")
    _require_sha256(world_iob_record.get("sha256"), "world workbench")
    if not isinstance(program, str) or not program or not isinstance(native_source_rows, list) or not native_source_rows:
        raise ValueError("world tracing requires an explicit program and original birth rows")
    from msplatform.adapters.simion.resources import structural_seed_path
    seed_source = structural_seed_path(5)
    seed_size, seed_digest = STRUCTURAL_SEEDS[5]
    structural_seed = root / "inputs/world_tracing_seed/5_instance_seed.iob"
    output = (_native_ascii(canonical_run_directory) if canonical_run_directory is not None else root) / "simion/tracing/instrument.iob"
    spec = root / "inputs/tracing_world_iob.lua"
    materializations = {str(spec): "return " + lua_value(dict(schema_version=1,
        role="split_scalar_world_tracing_iob", instances=copy.deepcopy(projection["slots"]),
        preserve_canonical_output=canonical_run_directory is not None,
        preserve_canonical_instances=canonical_run_directory is not None,
        background_probes=copy.deepcopy(projection["background_probes"]), seed_iob=str(structural_seed), output_iob=str(output),
        world_source_iob=dict(world_iob_record),
        bootstrap_paths=[str(structural_seed.parent / f"iob_seed_placeholder_{index:02d}.pa0") for index in range(1,6)])) + "\n",
        str(output.with_suffix(".lua")): program, str(output.with_suffix(".fly2")): render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path("build_tracing_iob.lua")
    operations = tuple(_operation(name, "prepare", ["lua",str(wrapper),str(spec),mode,str(path_resource)],
        [str(output)] if mode == "build" else [], marker)
        for name, mode, marker in (("build_tracing_iob", "build", "SPLIT_SCALAR_WORLD_TRACING=PASS"),
                                  ("verify_tracing_iob", "verify", "SPLIT_SCALAR_WORLD_TRACING_REOPEN=PASS")))
    copies = (dict(source_record=dict(path=str(seed_source), bytes=seed_size, sha256=seed_digest), destination=str(structural_seed)),)
    return model_types.NativeStagePlan(materializations, copies, operations, (str(output),))

def plan_geometry_build(compiled: model_types.CompiledSimionGeometry, *, run_directory: Path,
                        seed_record: Mapping[str, Any], native_path_resource: Path) -> model_types.NativeStagePlan:
    """Plan actual raw builds and source-free IOB save/reopen, without writing.

    The supplied structural seed is copied by the admitted owner. Only the
    reviewed Git-controlled four/five-slot seed identities are accepted; no
    author PA is bundled. Tiny neutral placeholders are made privately by Lua.
    Native validation of those seeds remains an explicit subsequent action.
    """
    root = _native_ascii(run_directory)
    path_resource = _native_ascii(native_path_resource)
    if compiled.frontend_geometry.get("role") == "simion_neutral_multi_domain_collision_geometry":
        return _plan_neutral_multi_build(compiled, root, seed_record, path_resource)
    if compiled.frontend_geometry.get("role") == "simion_neutral_world_collision_geometry":
        return _plan_neutral_world_build(compiled, root, seed_record, path_resource)
    if compiled.frontend_geometry.get("role") in {"simion_rf_ip_geometry", "simion_oa_mr_complete_geometry", "simion_ip_mr_complete_geometry", "simion_rf_oa_geometry"}:
        return _plan_joint_geometry_build(compiled, root, seed_record, path_resource)
    if compiled.frontend_geometry.get("role") in {"simion_independent_rf_geometry", "simion_independent_oa_geometry"}:
        return _plan_rf_geometry_build(compiled, root, seed_record, path_resource)
    domains = compiled.frontend_geometry["numerical_domains"]
    count = 4 + int("entrance_refinement" in domains)
    if (seed_record.get("bytes"), str(seed_record.get("sha256", "")).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError("geometry bootstrap requires the reviewed structural seed identity")
    _absolute(Path(seed_record["path"]))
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
        operations.append(_operation("geometry_"+role, "prepare",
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
    for name, domain in domains.items():
        gem, raw = root/"inputs"/("frontend_"+name+".gem"), root/"simion/geometry"/("frontend_"+name+".pa#")
        materializations[str(gem)] = compiled.frontend_gems[name]
        grid = dict(domain["dimensions"], **{f"d{a}_mm":domain["cell_mm_xyz"][a] for a in "xyz"})
        audit = root/"inputs"/("frontend_"+name+"_build.lua")
        materializations[str(audit)] = "return " + lua_value(dict(schema_version=1,
            role="simion_frontend_raw_geometry",domain_id=name,gem=str(gem),output=str(raw),grid=grid,
            physical_samples=compiled.frontend_geometry["raw_physical_samples"][name])) + "\n"
        operations.append(_operation("geometry_"+name, "prepare",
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
        operations.append(_operation(mode,"prepare",["lua",str(native_resource_path("build_geometry_iob.lua")),
            str(spec_path),mode,str(path_resource)], [str(iob),str(iob.with_suffix(".fly2"))] if mode=="build_geometry" else [],
            "SINGLE_REFLECTION_GEOMETRY_IOB"+("_REOPEN" if mode=="verify_geometry" else "")+"=PASS"))
    outputs = tuple(dict.fromkeys(path for op in operations for path in op["outputs"]))
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),
                           tuple(operations),outputs)



def _plan_neutral_multi_build(compiled, root, seed_record, path_resource):
    """Build each complete collision domain in its own N-slot geometry IOB."""
    from types import SimpleNamespace
    from .generic_geometry import compile_generic_multi_domain_geometry, validate_published_multi_domain_geometry, _multi_numerics
    geometry=compiled.frontend_geometry; names=geometry['domain_order']; count=len(names)
    if 'producer_validated_members' in geometry:
        validate_published_multi_domain_geometry(compiled)
    elif compile_generic_multi_domain_geometry(SimpleNamespace(**copy.deepcopy(geometry['source_snapshot'])), numerics=_multi_numerics(geometry)) != compiled:
        raise ValueError('multi-domain geometry differs from canonical source')
    if count not in STRUCTURAL_SEEDS:
        raise ValueError('no registered geometry structural seed for this domain count')
    if set(compiled.frontend_gems)!=set(names) or (seed_record.get('bytes'),str(seed_record.get('sha256','')).lower())!=STRUCTURAL_SEEDS[count]:
        raise ValueError('multi-domain geometry requires its registered N-slot seed')
    _absolute(Path(seed_record['path']))
    control=root/'inputs/no_particles.fly2';seed=root/'simion/geometry/iob_seed'/f'{count}_instance_seed.iob';iob=root/'simion/geometry/geometry.iob';spec=root/'inputs/geometry_iob.lua'
    materializations={str(control):render_restart_fly2([])};operations=[];rows=[]
    for index,name in enumerate(names,1):
        role=f'domain_{index:02d}';geo=geometry['domains'][name];dims=geo['dimensions'];pitch=geo['pitch_mm'];origin=geo['domain']['minimum_mm']
        grid=dict(zip(('nx','ny','nz'),dims,strict=True),dx_mm=pitch,dy_mm=pitch,dz_mm=pitch)
        raw=root/'simion/geometry'/(role+'.pa#');surface=raw.with_suffix('.pa-surf');witness=root/'results'/(role+'_surface.csv');state=root/'results'/(role+'_surface_state.json')
        gem=root/'inputs'/(role+'.gem');audit=root/'inputs'/(role+'_build.lua');samples=copy.deepcopy(geo['physical_samples'])
        materializations[str(gem)]=compiled.frontend_gems[name]
        materializations[str(audit)]='return '+lua_value(dict(schema_version=1,role='simion_frontend_raw_geometry',domain_id=role,gem=str(gem),output=str(raw),grid=grid,physical_samples=samples,electrode_witness_ids=geo['electrode_witness_ids'],fractional_surface=str(surface),surface_witnesses=str(witness),surface_state=str(state)))+'\n'
        rows.append(dict(role=role,instance_index=index,priority_number=index,path=str(raw),fractional_surface=str(surface),surface_witnesses=str(witness),surface_state=str(state),grid=grid,physical_samples=samples,electrode_witness_ids=geo['electrode_witness_ids'],rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)))
        operation=_operation('geometry_'+role,'prepare',['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],[str(raw),str(witness),str(state)],'BUILD_GEOMETRY=PASS ROLE='+role)
        operation['optional_surface']=str(surface);operation['asset_id']=name;operations.append(operation)
    materializations[str(spec)]='return '+lua_value(dict(schema_version=1,role='neutral_multi_geometry_iob_build',instances=rows,seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,count+1)]))+'\n'
    for mode in ('build_geometry','verify_geometry'):
        operations.append(_operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),str(spec),mode,str(path_resource)],[str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],'NEUTRAL_MULTI_GEOMETRY_IOB'+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs=tuple(dict.fromkeys(path for operation in operations for path in operation['outputs']))
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)

def _plan_neutral_world_build(compiled, root, seed_record, path_resource):
    """Build and cold-reopen one explicitly positioned raw collision PA."""
    from types import SimpleNamespace
    from .generic_geometry import compile_generic_collision_geometry
    geometry = compiled.frontend_geometry
    snapshot = geometry['source_snapshot']
    if 'producer_validated_members' in geometry:
        from .generic_geometry import validate_published_neutral_geometry
        validate_published_neutral_geometry(compiled)
    else:
        source = SimpleNamespace(**copy.deepcopy(snapshot))
        rebuilt = compile_generic_collision_geometry(source, numerics=dict(
            representation='neutral_world_collision', domain=geometry['domain'], pitch_mm=geometry['pitch_mm'],
            boundary=geometry['boundary'], metal_witnesses=geometry['metal_witnesses'], void_witnesses=geometry['void_witnesses']))
        if rebuilt != compiled:
            raise ValueError('neutral geometry differs from its canonical source snapshot')
    if set(compiled.frontend_gems) != {'world'} or (seed_record.get('bytes'), str(seed_record.get('sha256', '')).lower()) != STRUCTURAL_SEEDS[1]:
        raise ValueError('neutral world geometry requires its registered one-slot seed')
    _absolute(Path(seed_record['path']))
    dims = geometry['dimensions']; pitch = geometry['pitch_mm']; origin = geometry['domain']['minimum_mm']
    grid = dict(zip(('nx','ny','nz'),dims,strict=True), dx_mm=pitch, dy_mm=pitch, dz_mm=pitch)
    raw=root/'simion/geometry/world.pa#'; surface=raw.with_suffix('.pa-surf'); witnesses=root/'results/world_surface.csv'; state=root/'results/world_surface_state.json'
    gem=root/'inputs/world.gem'; audit=root/'inputs/world_build.lua'; control=root/'inputs/no_particles.fly2'
    seed=root/'simion/geometry/iob_seed/1_instance_seed.iob'; iob=root/'simion/geometry/geometry.iob'; spec=root/'inputs/geometry_iob.lua'
    samples=copy.deepcopy(geometry['physical_samples'])
    materializations={str(gem):compiled.frontend_gems['world'], str(control):render_restart_fly2([]),
        str(audit):'return '+lua_value(dict(schema_version=1,role='simion_frontend_raw_geometry',domain_id='world',gem=str(gem),output=str(raw),grid=grid,physical_samples=samples,electrode_witness_ids=geometry['electrode_witness_ids'],fractional_surface=str(surface),surface_witnesses=str(witnesses),surface_state=str(state)))+'\n'}
    row=dict(role='world',instance_index=1,priority_number=1,path=str(raw),fractional_surface=str(surface),surface_witnesses=str(witnesses),surface_state=str(state),grid=grid,physical_samples=samples,electrode_witness_ids=geometry['electrode_witness_ids'],rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.))
    materializations[str(spec)]='return '+lua_value(dict(schema_version=1,role='neutral_world_geometry_iob_build',instances=[row],seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),bootstrap_paths=[str(seed.parent/'iob_seed_placeholder_01.pa0')]))+'\n'
    operation=_operation('geometry_world','prepare',['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],[str(raw),str(witnesses),str(state)],'BUILD_GEOMETRY=PASS ROLE=world')
    operation['optional_surface']=str(surface)
    operations=[operation]
    for mode in ('build_geometry','verify_geometry'):
        operations.append(_operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),str(spec),mode,str(path_resource)],[str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],'NEUTRAL_WORLD_GEOMETRY_IOB'+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs=tuple(dict.fromkeys(path for operation in operations for path in operation['outputs']))
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)


def _plan_joint_geometry_build(compiled, root, seed_record, path_resource):
    """Use the existing geometry owner for explicit joint physical assets."""
    geometry = compiled.frontend_geometry
    rf_ip = geometry["role"] == "simion_rf_ip_geometry"
    rf_oa = geometry["role"] == "simion_rf_oa_geometry"
    ip_mr = geometry["role"] == "simion_ip_mr_complete_geometry"
    single_parent = rf_ip or rf_oa
    names = list(compiled.frontend_gems)
    count = 1 if single_parent else len(names) if ip_mr else 3
    if ip_mr and count not in (3, 4):
        raise ValueError("IP–MR geometry requires three or four complete local assets")
    if ip_mr:
        plan = geometry['composition_plan']
        projects = {name:plan['components'][name]['project_id'] for name in plan['scope']['instance_ids']}
        ips = [name for name,project in projects.items() if project == 'ion_processor']
        mrs = [name for name,project in projects.items() if project == 'multi_reflection_tof']
        rfs = [name for name,project in projects.items() if project == 'rf_multipole_ion_optics']
        if len(ips) != 1 or len(mrs) != 1 or len(rfs) != count-3 or len(projects) != count-1:
            raise ValueError('IP–MR geometry selected components differ')
        expected = {ips[0]:ips[0],mrs[0]+'_analyzer':mrs[0],mrs[0]+'_detector':mrs[0]}
        if rfs: expected[rfs[0]] = rfs[0]
        if geometry['asset_components'] != expected or set(names) != set(expected):
            raise ValueError('IP–MR geometry asset roles differ')
        poses = {row['instance_id']:row['transform'] for row in plan['recipe']['instances']}
        if geometry['asset_poses'] != {asset:poses[component] for asset,component in expected.items()}:
            raise ValueError('IP–MR geometry asset poses differ')
    if len(names) != count or (seed_record.get("bytes"), str(seed_record.get("sha256", "")).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError("joint geometry requires the exact asset count and reviewed structural seed")
    _absolute(Path(seed_record["path"]))
    if single_parent:
        from msplatform.adapters.simion.gem_domain import _numerical_box
        domain = geometry["parent_domain"]
        box, dimensions = _numerical_box(domain["pa_bounds_mm"], domain["cell_mm_xyz"])
        domains = {"parent": dict(dimensions=dimensions, cell_mm_xyz=domain["cell_mm_xyz"],
                   instance_origin_mm={a: box[a+"_min"] for a in "xyz"})}
        if names != ["parent"]:
            raise ValueError("RF–IP requires exactly its parent geometry asset")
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
            raise ValueError("RF–IP witnesses must cover all physical groups")
        zero = [row for row in rows if row.get("electrode_id") == 0]
        if (single_parent and (len(zero) != 1 or zero[0].get("metal") is not True or zero[0].get("label") != "declared_grounded_pa_face" or zero[0].get("gu") != [0, 0, 0])) or (not single_parent and zero):
            raise ValueError("numeric zero is reserved for the explicit RF–IP grounded PA face")
        grid = dict(domain["dimensions"], **{"d"+a+"_mm":domain["cell_mm_xyz"][a] for a in "xyz"})
        raw = root/"simion/geometry"/(name+".pa#")
        surface, witnesses = raw.with_suffix(".pa-surf"), root/"results"/(name+"_surface.csv")
        gem, audit = root/"inputs"/(name+".gem"), root/"inputs"/(name+"_build.lua")
        materializations[str(gem)] = compiled.frontend_gems[name]
        state = root/"results"/(name+"_surface_state.json") if ip_mr else None
        audit_fields=dict(schema_version=1, role="simion_frontend_raw_geometry", domain_id=name,
            gem=str(gem), output=str(raw), grid=grid, physical_samples=rows,
            fractional_surface=str(surface), surface_witnesses=str(witnesses))
        if state is not None: audit_fields['surface_state']=str(state)
        materializations[str(audit)] = "return "+lua_value(audit_fields)+"\n"
        operation=_operation("geometry_"+name, "prepare",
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
            placement = rigid_iob_placement(transform, origin_mm=[domain["instance_origin_mm"][a] for a in "xyz"])
        instance=dict(role=name, instance_index=index, priority_number=index, path=str(raw),
            fractional_surface=str(surface), surface_witnesses=str(witnesses), grid=grid,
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
        operations.append(_operation(mode,"prepare",["lua",str(native_resource_path("build_geometry_iob.lua")),
            str(spec),mode,str(path_resource)], [str(iob),str(iob.with_suffix(".fly2"))] if mode=="build_geometry" else [],
            marker+("_REOPEN" if mode=="verify_geometry" else "")+"=PASS"))
    outputs = tuple(dict.fromkeys(path for operation in operations for path in operation["outputs"]))
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)

def _plan_rf_geometry_build(compiled, root, seed_record, path_resource):
    """Use the same native owner and IOB transport for independent RF arrays."""
    geometry = compiled.frontend_geometry
    names = geometry['composition_plan']['scope']['instance_ids']
    count = len(names)
    if count not in STRUCTURAL_SEEDS or (seed_record.get('bytes'), str(seed_record.get('sha256', '')).lower()) != STRUCTURAL_SEEDS[count]:
        raise ValueError('RF geometry requires the registered matching structural seed')
    _absolute(Path(seed_record['path']))
    poses = {row['instance_id']: row['transform'] for row in geometry['composition_plan']['recipe']['instances']}
    materializations, operations, instances = {}, [], []
    for index, name in enumerate(names, 1):
        domain = geometry['numerical_domains'][name]
        grid = dict(domain['dimensions'], **{'d'+axis+'_mm': domain['cell_mm_xyz'][axis] for axis in 'xyz'})
        raw = root/'simion/geometry'/(name+'.pa#')
        surface, witnesses = raw.with_suffix('.pa-surf'), root/'results'/(name+'_surface.csv')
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
        operation = _operation('geometry_'+name,'prepare',
            ['lua',str(native_resource_path('build_frontend_geometry.lua')),str(audit)],
            [str(raw),str(witnesses),str(state)] if empty_surface else [str(raw),str(surface),str(witnesses)],'BUILD_GEOMETRY=PASS ROLE='+name)
        if empty_surface:
            operation['optional_surface'] = str(surface)
        operations.append(operation)
        transform = poses[name]
        rotation = transform['rotation']
        placement = rigid_iob_placement(transform, origin_mm=[domain['instance_origin_mm'][axis] for axis in 'xyz'])
        instances.append(dict(role=name, instance_index=index, priority_number=index, path=str(raw),
            fractional_surface=str(surface), surface_witnesses=str(witnesses),grid=grid,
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
        operations.append(_operation(mode,'prepare',['lua',str(native_resource_path('build_geometry_iob.lua')),
            str(spec),mode,str(path_resource)], [str(iob),str(iob.with_suffix('.fly2'))] if mode=='build_geometry' else [],
            ('INDEPENDENT_OA_GEOMETRY_IOB' if geometry['role']=='simion_independent_oa_geometry' else 'INDEPENDENT_RF_GEOMETRY_IOB')+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS'))
    outputs = tuple(dict.fromkeys(path for op in operations for path in op['outputs']))
    return model_types.NativeStagePlan(materializations,(dict(source_record=dict(seed_record),destination=str(seed)),),tuple(operations),outputs)


def plan_model_preparation(model, *, geometry_assets: Mapping[str, dict], run_directory: Path,
                           seed_record: Mapping[str, Any], native_path_resource: Path) -> model_types.NativeStagePlan:
    """Declare owned raw-geometry copies and two unsolved model operations.

    The existing geometry compiler's IOB projection is reused, not its GEM2PA
    operations. Input copies are declarations for the admitted payload owner;
    this pure function never copies a PA or opens a source workbench.
    """
    from .model import model_geometry, render_model_configuration

    compiled = model_geometry(model)
    root = _native_ascii(run_directory)
    joint_ip = compiled.frontend_geometry.get('role') in {'simion_rf_ip_geometry', 'simion_ip_mr_complete_geometry'}
    independent_component = compiled.frontend_geometry.get('role') in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry', 'simion_rf_ip_geometry', 'simion_oa_mr_complete_geometry', 'simion_ip_mr_complete_geometry'}
    multi_world = compiled.frontend_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry'
    static_world = compiled.frontend_geometry.get('role') == 'simion_neutral_world_collision_geometry'
    independent_component = independent_component or static_world or multi_world
    expected = (set(compiled.frontend_geometry['domain_order']) if multi_world else {'world'} if static_world else set(compiled.frontend_geometry['numerical_domains']) if independent_component else
                {'flight_tube', 'reflectron', 'detector', *compiled.frontend_geometry['numerical_domains']})
    if set(geometry_assets) != expected:
        raise ValueError('model geometry assets differ from complete selected scope')
    projection = plan_geometry_build(compiled, run_directory=root, seed_record=seed_record,
        native_path_resource=native_path_resource)
    copies = []
    for operation in projection.operations:
        if not operation['operation_id'].startswith('geometry_'):
            continue
        domain = operation.get('asset_id',operation['operation_id'].removeprefix('geometry_'))
        rows = geometry_assets[domain]
        expected_keys = ({'raw_record', 'surface_records', 'witness_record'} if independent_component else {'raw_record', 'surface_records'})
        stateful = 'state_record' in rows and (compiled.frontend_geometry.get('role') in {'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'} or (compiled.frontend_geometry.get('role') == 'simion_independent_oa_geometry' and compiled.frontend_geometry['numerical_domains'][domain].get('surface') == 'none'))
        if set(rows) != (expected_keys | {'state_record'} if stateful else expected_keys):
            raise ValueError('model geometry requires explicit raw and surface records')
        if stateful:
            if len(rows['surface_records']) > 1: raise ValueError('ambiguous fractional surface')
            records = [rows['raw_record'], rows['witness_record'], rows['state_record'], *rows['surface_records']]
            destinations = [*operation['outputs'], *([operation['optional_surface']] if rows['surface_records'] else [])]
        else:
            records = [rows['raw_record'], *rows['surface_records'], *([rows['witness_record']] if independent_component else [])]
            destinations = ([operation['outputs'][0], operation['optional_surface'], operation['outputs'][1]]
                            if 'optional_surface' in operation else operation['outputs'])
        if len(records) != len(destinations):
            raise ValueError('model geometry fractional surface closure differs')
        for record, destination in zip(records, destinations, strict=True):
            source = _absolute(Path(record['path']))
            suffix = '.csv' if destination.endswith('.csv') else '.json' if destination.endswith('.json') else '.pa#' if destination.endswith('.pa#') else '.pa-surf'
            if not str(source).lower().endswith(suffix) or type(record.get('bytes')) is not int or record['bytes'] <= 0:
                raise ValueError('model geometry must preserve positive raw/surface representation')
            _require_sha256(record.get('sha256'), 'model raw geometry')
            copies.append(dict(source_record=copy.deepcopy(record), destination=destination))
    configuration = root / 'inputs/model_drive_configuration.lua'
    spec_path = root / 'inputs/geometry_iob.lua'
    readback = root / 'results/model_drive_readback.txt'
    sources = root / 'inputs/native_sources'
    native = dict(configuration=str(configuration), report=str(readback),
        consumer=str(sources/'model_drive.lua'), rf_drive=str(sources/'rf_drive.lua'),
        pulse_hook=str(sources/'pulse_timing_hook.lua'), waveforms=str(sources/'voltage_waveforms.lua'))
    if joint_ip or any(row['kind'] == 'ip_schedule' for row in model.document['native_drive_rows']):
        native['native_drive'] = str(sources/'native_drive.lua')
    original = projection.materializations[str(spec_path)]
    if not original.startswith('return '):
        raise ValueError('canonical IOB specification representation differs')
    empty_control = root/'inputs/no_particles.fly2'
    legacy_state_overrides = ''
    if compiled.frontend_geometry.get('role') in {'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}:
        geometry_names = [op.get('asset_id',op['operation_id'].removeprefix('geometry_')) for op in projection.operations if op['operation_id'].startswith('geometry_')]
        legacy_state_overrides = ''.join('\nspec.instances['+str(index)+'].surface_state=nil' for index,name in enumerate(geometry_names,1) if 'state_record' not in geometry_assets[name])
    materializations = {str(empty_control): projection.materializations[str(empty_control)],
        str(configuration): render_model_configuration(model),
        str(spec_path): 'local spec=' + original.removeprefix('return ') + ('\nspec.role=\"neutral_world_model_iob_build\"' if static_world else '\nspec.role=\"neutral_multi_model_iob_build\"' if multi_world else '') + legacy_state_overrides + '\nspec.model=' + lua_value(native) + '\nreturn spec\n'}
    native_operations = tuple(_operation(mode, 'prepare', ['lua', str(native_resource_path('build_model_iob.lua')),
        str(spec_path), mode, str(_native_ascii(native_path_resource))],
        [str(root/'simion/geometry/geometry.iob'), str(root/'simion/geometry/geometry.fly2')] if mode == 'build_model' else [str(readback)],
        ('NEUTRAL_MULTI_MODEL_' if multi_world else 'NEUTRAL_WORLD_MODEL_' if static_world else 'IP_MR_MODEL_' if compiled.frontend_geometry.get('role') == 'simion_ip_mr_complete_geometry' else 'OA_MR_MODEL_' if compiled.frontend_geometry.get('role') == 'simion_oa_mr_complete_geometry' else 'RF_IP_MODEL_' if joint_ip else 'INDEPENDENT_OA_MODEL_' if compiled.frontend_geometry.get('role') == 'simion_independent_oa_geometry' else 'INDEPENDENT_RF_MODEL_' if independent_component else 'SINGLE_REFLECTION_MODEL_') + ('BUILD' if mode == 'build_model' else 'READBACK') + '=PASS')
        for mode in ('build_model', 'verify_model'))
    materialization = dict(operation_id='materialize_geometry', role='GATE', stage='prepare',
        action='explicit_geometry_payload_callback', outputs=[row['destination'] for row in copies])
    operations = (materialization, *native_operations)
    declared = tuple(dict.fromkeys(path for operation in operations for path in operation['outputs']))
    return model_types.NativeStagePlan(materializations, tuple([*projection.input_copies, *copies]), operations, declared)


def plan_solve_fields(model, components_resolved=None, *, drive=None, numerics: dict) -> dict:
    """Plan from the sole prepared-model drive; legacy callers are explicit adapters.

    The former geometry+resolved draft call delegates its original contract to
    plan_legacy_solve_fields. New models never accept a second drive authority.
    """
    from .artifacts import CompiledPreparedModel
    from .model import model_geometry, require_prepared_model

    if isinstance(model, model_types.CompiledSimionGeometry):
        return plan_legacy_solve_fields(model, components_resolved, drive=drive, numerics=numerics)
    if not isinstance(model, CompiledPreparedModel) or components_resolved is not None or drive is not None:
        raise ValueError('model field planning rejects a competing provider/drive')
    document = require_prepared_model(model)
    geometry = model_geometry(model)
    if geometry.frontend_geometry.get("role") == "simion_split_oa_tof_geometry":
        from .fields import prepare_split_field_design
        from .frontend import split_frontend_instances
        multipoles, _, _ = split_frontend_instances(geometry.frontend_geometry["composition_plan"])
        expected = {"frontend_domains", "rf_reference_voltage_v"} if multipoles else {"frontend_domains"}
        if set(numerics) != expected:
            raise ValueError("split model field numerics fields differ")
        design = prepare_split_field_design(document["components_resolved"], geometry.frontend_geometry,
            physics=document["physics"], frontend_domains=numerics["frontend_domains"],
            electrical_projection=document["electrical_projection"], pulse=document["drive"]["pulse"],
            rf_reference_voltage_v=numerics.get("rf_reference_voltage_v"))
        result = _field_plan(model_geometry(model, downstream_drive=True), design)
        result["model_identity_sha256"] = document["model_identity_sha256"]
        return result
    from .frontend import native_frontend_instances
    multipoles, tof = native_frontend_instances(geometry.frontend_geometry['composition_plan'])
    expected = {'frontend_domains', 'rf_reference_voltage_v'} if multipoles else {'frontend_domains'}
    if set(numerics) != expected:
        raise ValueError('model field numerics fields differ')
    components = document['components_resolved']
    physics = document['physics']
    design = prepare_field_design({name:components[name] for name in multipoles}, components[tof],
        geometry.frontend_geometry, variant_id=geometry.frontend_geometry['composition_plan']['components'][tof]['variant_id'],
        pulse_voltage_policy_id=physics['pulse_voltage_policy_id'], boundary_policy=physics['boundary_policy'],
        frontend_domains=numerics['frontend_domains'], rf_reference_voltage_v=numerics.get('rf_reference_voltage_v'),
        flight={'pulse':document['drive']['pulse']}, electrical_projection=document['electrical_projection'])
    result = _field_plan(model_geometry(model, downstream_drive=True), design)
    result['model_identity_sha256'] = document['model_identity_sha256']
    return result


def plan_legacy_solve_fields(compiled: model_types.CompiledSimionGeometry, components_resolved: Mapping[str, dict], *,
                      drive: dict, numerics: dict) -> dict:
    """Resolve actual voltage math/order; cache ownership remains with execution."""
    from .frontend import native_frontend_instances
    multipoles, tof = native_frontend_instances(compiled.frontend_geometry["composition_plan"])
    required_drive = {"pulse_voltage_policy_id", *({"rf_reference_voltage_v"} if multipoles else set())}
    if set(drive) != required_drive or set(numerics) != {"boundary_policy","frontend_domains"}:
        raise ValueError("field drive/numerics fields differ")
    design = prepare_field_design({name:components_resolved[name] for name in multipoles},components_resolved[tof],
        compiled.frontend_geometry,variant_id=compiled.frontend_geometry["composition_plan"]["components"][tof]["variant_id"],
        pulse_voltage_policy_id=drive["pulse_voltage_policy_id"],boundary_policy=numerics["boundary_policy"],
        frontend_domains=numerics["frontend_domains"],rf_reference_voltage_v=drive.get("rf_reference_voltage_v"))
    return _field_plan(compiled, design)


def _field_plan(compiled: model_types.CompiledSimionGeometry, design: dict) -> dict:
    from .field_validation import require_supported_split_interfaces
    require_supported_split_interfaces(compiled.frontend_geometry, design)
    members=[]
    for domain in design["domains"]:
        domain["gem_sha256"]=hashlib.sha256(compiled.frontend_gems[domain["domain_id"]].encode("utf-8")).hexdigest()
        for point in design["working_points"]:
            member=working_point_member_id(point)
            members.append(dict(domain_id=domain["domain_id"],member_id=member,
                requires_published_parent=(member if domain["domain_id"]=="entrance_refinement" else None)))
    return dict(field_design=design,ordered_members=members,downstream_specs=copy.deepcopy(compiled.downstream_specs))


def operating_member_identity(plan: dict, *, domain_id: str, member_id: str,
                              tool_identity: dict, published_parent: dict | None = None) -> dict:
    """Bind real tool and same-member parent identities before any cache key."""
    if set(tool_identity) != {"simion_identity","builder_identity"}:
        raise ValueError("actual SIMION and builder identities are required")
    native=tool_identity["simion_identity"]
    if (native.get("release") != "SIMION 2020" or type(native.get("executable_bytes")) is not int
            or native["executable_bytes"] <= 0):
        raise ValueError("invalid admitted SIMION identity")
    _require_sha256(native.get("executable_sha256"),"SIMION executable")
    if set(tool_identity["builder_identity"]) != {"operating_builder","exporter"}:
        raise ValueError("operating builder and exporter identities are required")
    for name,digest in tool_identity["builder_identity"].items():
        _require_sha256(digest,name)
    if domain_id=="entrance_refinement":
        if not published_parent or working_point_member_id(published_parent["record"]) != member_id:
            raise ValueError("fine domain requires its actual published same-member parent")
        parents={member_id:published_parent}
    else:
        if published_parent is not None:
            raise ValueError("parent solve cannot depend on another parent response")
        parents=None
    return dict(frontend_field_identity(plan["field_design"],domain_id,
        member_id=member_id,parent_fields=parents),**copy.deepcopy(tool_identity))


def plan_operating_member(plan: dict, *, domain_id: str, member_id: str,
                          tool_identity: dict, raw_geometry_record: dict | None,
                          working_directory: Path, payload_directory: Path,
                          resource_paths: Mapping[str, Path],
                          published_parent: dict | None = None,
                          raw_geometry_path: Path | None = None) -> tuple[model_types.NativeStagePlan, dict]:
    """Plan one real cache-miss member in the existing transaction's directories.

    Resource paths and admitted tool identities are explicit. This does not
    begin a cache transaction, infer a hit, publish a generation or reserve
    capacity. The caller binds those facts through the existing owner.
    """
    identity=operating_member_identity(plan,domain_id=domain_id,member_id=member_id,
        tool_identity=tool_identity,published_parent=published_parent)
    if set(resource_paths) != {"operating_builder","exporter","verifier"}:
        raise ValueError("the original operating builder, exporter and native verifier are required")
    resources={key:_native_ascii(value) for key,value in resource_paths.items()}
    if raw_geometry_record is None:
        if raw_geometry_path is None:
            raise ValueError("an actual raw record or explicit future raw path is required")
        raw = _native_ascii(raw_geometry_path)
        if not str(raw).lower().endswith(".pa#"):
            raise ValueError("future raw geometry requires its declared .pa# path")
    else:
        if raw_geometry_path is not None:
            raise ValueError("raw record and future geometry path are mutually exclusive")
        raw=_native_ascii(Path(raw_geometry_record["path"]))
        if not str(raw).lower().endswith(".pa#") or type(raw_geometry_record.get("bytes")) is not int or raw_geometry_record["bytes"]<=0:
            raise ValueError("actual raw geometry record is required")
        _require_sha256(raw_geometry_record.get("sha256"),"raw geometry")
    scratch,payload=_native_ascii(working_directory),_native_ascii(payload_directory)
    domain=next(row for row in plan["field_design"]["domains"] if row["domain_id"]==domain_id)
    point=next(row for row in plan["field_design"]["working_points"] if working_point_member_id(row)==member_id)
    volts=point["electrode_voltages_v"]
    labels=sorted(int(key) for key in volts)
    voltage_argument=",".join(format(volts.get(str(i),0.),".17g") for i in range(1,max(labels)+1))
    convergence=format(domain["refine_convergence_v"][point["kind"]],".17g")
    parent_origin=plan["field_design"]["domains"][0]["instance_origin_mm"]
    source=(str(_native_ascii(Path(published_parent["record"]["path"]))) if published_parent is not None else "zero_neumann")
    source_origin=",".join(format(parent_origin[a],".17g") for a in "xyz") if published_parent is not None else "0,0,0"
    patch_origin=",".join(format(domain["instance_origin_mm"][a],".17g") for a in "xyz") if published_parent is not None else "0,0,0"
    working=scratch/"working.pa0"
    stem="frontend" if domain_id=="parent" else "frontend_entrance_refinement"
    exported=payload/(stem+"."+member_id+".pa")
    audit_spec,audit_output=scratch/"audit.tsv",scratch/"audit.json"
    audit_plan=dict(domain_id=domain_id,boundary_policy=domain["boundary_policy"],
        grid=[domain["dimensions"]["n"+a] for a in "xyz"]+[domain["cell_mm_xyz"][a] for a in "xyz"],
        physical_electrode_ids=labels,physical_samples=domain["physical_samples"],
        working_points=[dict(point,path=str(exported),filename=exported.name,voltage_argument=voltage_argument)])
    operations=(
        _operation("refine_"+domain_id+"_"+member_id,"pa_refine",
            ["lua",str(resources["operating_builder"]),str(raw),str(working),source,
             source_origin,patch_origin,voltage_argument,convergence],[str(working)],"DIRICHLET_PATCH_OPERATING_PA=PASS"),
        _operation("export_"+domain_id+"_"+member_id,"prepare",
            ["lua",str(resources["exporter"]),str(working),str(exported)],[str(exported)],"DETACHED_STANDALONE_PA_EXPORT=PASS"),
        _operation("audit_"+domain_id+"_"+member_id,"prepare",
            ["lua",str(resources["verifier"]),str(audit_spec),str(audit_output)],[str(audit_output)],"FRONTEND_WORKING_FIELDS_AUDIT=PASS"),
    )
    return model_types.NativeStagePlan({str(audit_spec):render_audit_spec(audit_plan,raw,payload)},(),operations,
                           (str(working),str(exported),str(audit_output))),identity


def plan_downstream_solve(compiled: model_types.CompiledSimionGeometry, *, raw_geometry_assets: Mapping[str, dict],
                          working_directory: Path, convergence_v: Mapping[str, float],
                          exporter_resource: Path, verifier_resource: Path) -> model_types.NativeStagePlan:
    """Return the original native plan; its worker also consumes the same asset bindings."""
    return _plan_downstream_solve_with_assets(compiled, raw_geometry_assets=raw_geometry_assets,
        working_directory=working_directory, convergence_v=convergence_v,
        exporter_resource=exporter_resource, verifier_resource=verifier_resource)[0]


def _plan_downstream_solve_with_assets(compiled: model_types.CompiledSimionGeometry, *, raw_geometry_assets: Mapping[str, dict],
                          working_directory: Path, convergence_v: Mapping[str, float],
                          exporter_resource: Path, verifier_resource: Path) -> tuple[model_types.NativeStagePlan, tuple[dict, ...]]:
    """Solve fresh private downstream families; never rebuild or mutate geometry.

    Fractional tube/detector surfaces stay with their complete native families.
    Only the surface=none operating reflectron is exported to standalone.
    """
    from .artifacts import CompiledPreparedModel
    if isinstance(compiled, CompiledPreparedModel):
        from .model import model_geometry
        compiled = model_geometry(compiled, downstream_drive=True)
    roles={"flight_tube","reflectron","detector"}
    if set(raw_geometry_assets)!=roles or set(convergence_v)!=roles:
        raise ValueError("downstream geometry and explicit convergence require exactly three roles")
    for value in convergence_v.values():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
            raise ValueError("downstream Refine convergence must be finite and positive")
    root=_native_ascii(working_directory)
    exporter,verifier=_native_ascii(exporter_resource),_native_ascii(verifier_resource)
    contract=compiled.frontend_geometry["downstream_build_contract"]
    specs={row["role"]:row for row in compiled.downstream_specs}
    physical=dict(simion={role:specs[role]["template_variables"]["component"] for role in ("flight_tube","reflectron")})
    physical["simion"]["detector_marker"]=contract["simion_detector_marker"]
    physical["simion"]["detector_body"] = copy.deepcopy(specs["detector"]["physical_detector"])
    projection=root/"projection.lua"
    materializations={str(projection):"return "+lua_value(dict(contract,physical_geometry=physical))+"\n"}
    copies,operations,assets=[],[],[]
    for role in ("flight_tube","detector","reflectron"):
        entry=raw_geometry_assets[role]
        if set(entry)!={"raw_record","surface_records"}:
            raise ValueError("downstream geometry must contain raw and explicit surface records only")
        expected_surfaces=0 if role=="reflectron" else 1
        if len(entry["surface_records"])!=expected_surfaces:
            raise ValueError("fractional geometry surface companions must be preserved")
        raw=root/(role+".pa#")
        for index,record in enumerate([entry["raw_record"],*entry["surface_records"]]):
            _absolute(Path(record["path"]))
            suffix=".pa#" if index==0 else ".pa-surf"
            if not str(record["path"]).lower().endswith(suffix):
                raise ValueError("geometry copy must preserve raw/surface representation; family responses are forbidden")
            if type(record.get("bytes")) is not int or record["bytes"]<=0:
                raise ValueError("downstream source record must have its actual positive size")
            _require_sha256(record.get("sha256"),"downstream raw/surface")
            copies.append(dict(source_record=copy.deepcopy(record),destination=str(raw if index==0 else raw.with_suffix(".pa-surf"))))
        gem=root/(role+".gem")
        materializations[str(gem)]=specs[role]["template_text"]
        family=[str(raw),str(raw.with_suffix(".pa0"))]
        count=(len(specs[role]["template_variables"]["component"]["electrodes"]) if role=="reflectron" else 1)
        family.extend(str(raw.with_suffix(".pa"+str(i))) for i in range(1,count+1))
        if role!="reflectron":family.append(str(raw.with_suffix(".pa-surf")))
        operations.append(_operation("solve_"+role,"pa_refine",["lua",
            str(native_resource_path("build_"+role+"_variant.lua")),str(gem),str(raw),str(projection),
            "solve-only",format(convergence_v[role],".17g")],family,"BUILD: PASS"))
        instance=specs[role]["native_instance"]
        variables=specs[role]["template_variables"]
        cells=([variables["mmgu_xy"],variables["mmgu_xy"],variables["mmgu_z"]] if role=="detector"
               else [variables["mmgu_axial"],variables["mmgu_radial"],variables["mmgu_radial"]])
        asset=dict(role=role,carrier_path=str(raw.with_suffix(".pa0")),
            family_paths=family,symmetry="3dplanar" if role=="detector" else "2dcylindrical",
            grid={**{key:instance[key] for key in ("nx","ny","nz")},
                  **dict(zip(("dx_mm","dy_mm","dz_mm"),cells,strict=True))})
        if role=="reflectron":
            operating=root/"reflectron.pa"
            operations.append(_operation("export_reflectron","prepare",
                ["lua",str(exporter),str(raw.with_suffix(".pa0")),str(operating)],
                [str(operating)],"STANDALONE_PA_EXPORT=PASS"))
            response_paths = []
            for response_id, source_path in enumerate(family[2:], 1):
                target = root / ("reflectron_response_" + str(response_id) + ".pa")
                operations.append(_operation("export_reflectron_response_" + str(response_id), "prepare",
                    ["lua", str(exporter), source_path, str(target)],
                    [str(target)], "STANDALONE_PA_EXPORT=PASS"))
                response_paths.append(str(target))
            voltage_key = "electrodes_v" if compiled.frontend_geometry.get("role") == "simion_split_oa_tof_geometry" else "electrodes_V"
            g,v=contract["geometry_mm"],contract[voltage_key]
            asset.update(carrier_path=str(operating),family_paths=[],response_paths=response_paths,
                endpoint_samples=[dict(x=0,voltage=0),
                dict(x=round(g["L_stage1"]/cells[0]),voltage=v["midgrid"]),
                dict(x=math.ceil(g["L_reflectron"]/cells[0]),voltage=v["backplate"])])
        assets.append(asset)
    audit_spec,audit_output=root/"audit.lua",root/"audit.json"
    materializations[str(audit_spec)]="return "+lua_value(dict(assets=assets,output=str(audit_output)))+"\n"
    operations.append(_operation("audit_downstream","prepare",["lua",str(verifier),str(audit_spec)],
        [str(audit_output)],"DOWNSTREAM_NATIVE_AUDIT=PASS"))
    outputs=tuple(dict.fromkeys(p for op in operations for p in op["outputs"]))
    return model_types.NativeStagePlan(materializations,tuple(copies),tuple(operations),outputs), tuple(assets)


def plan_field_workbench(compiled: model_types.CompiledSimionGeometry, *, field_design: dict,
                         components_resolved: Mapping[str, dict], carriers: Mapping[str, dict],
                         response_fields: list[dict], run_directory: Path,
                         seed_record: Mapping[str, Any], native_path_resource: Path) -> model_types.NativeStagePlan:
    """Declare a zero-beam solved container and its independent full field audit.

    The admitted owner must verify/protect every carrier representation, including
    complete owned fractional families/surfaces. This pure projection neither
    reads PA payloads nor infers a family closure from the existence of PA0.
    """
    from .field_validation import (interface_field_probes, native_priority_occupancy_probes,
                                   require_supported_split_interfaces)
    from .frontend import native_frontend_instances

    geometry = compiled.frontend_geometry
    require_supported_split_interfaces(geometry, field_design)
    root = _native_ascii(run_directory)
    projection = plan_geometry_build(compiled, run_directory=root, seed_record=seed_record,
                                     native_path_resource=native_path_resource)
    roles = ['flight_tube', 'reflectron', 'accelerator', 'detector']
    if 'entrance_refinement' in geometry['numerical_domains']:
        roles.append('entrance_refinement')
    if set(carriers) != set(roles):
        raise ValueError('field workbench carriers must cover every declared slot')
    paths = {}
    for role in roles:
        record = carriers[role]
        if type(record.get('bytes')) is not int or record['bytes'] <= 0:
            raise ValueError('positive verified carrier record required')
        _require_sha256(record.get('sha256'), 'field carrier')
        paths[role] = str(_native_ascii(Path(record['path'])))
    expected = {(domain['domain_id'], working_point_member_id(point))
                for domain in field_design['domains'] for point in field_design['working_points']
                if point['kind'] != 'carrier_off'}
    actual = [(row['domain'], row['kind']) for row in response_fields]
    if len(actual) != len(set(actual)) or set(actual) != expected:
        raise ValueError('field response paths must cover exactly the solved working members')
    domains = {row['domain_id']: row for row in field_design['domains']}
    responses = copy.deepcopy(response_fields)
    for row in responses:
        domain = domains[row['domain']]
        grid = dict(domain['dimensions'], **{f'd{a}_mm': domain['cell_mm_xyz'][a] for a in 'xyz'})
        if row['grid'] != grid:
            raise ValueError('field response grid differs from solved design')
        row['path'] = str(_native_ascii(Path(row['path'])))
    if geometry.get('role') == 'simion_split_oa_tof_geometry':
        tof = geometry['tof_instance_id']
    else:
        _, tof = native_frontend_instances(geometry['composition_plan'])
    probes = native_priority_occupancy_probes(geometry, field_design)
    interfaces = interface_field_probes(geometry, components_resolved[tof])
    original_path = root/'inputs/geometry_iob.lua'
    original = projection.materializations[str(original_path)]
    spec_path = root/'inputs/field_iob.lua'
    output = root/'simion/fields/fields.iob'
    transport = dict(output_iob=str(output), response_fields=responses,
                     interface_field_probes=interfaces, native_priority_occupancy_probes=probes)
    source = ('local spec=' + original.removeprefix('return ') + '\nlocal paths=' + lua_value(paths)
              + '\nfor _,row in ipairs(spec.instances) do row.path=paths[row.role] end\n'
              + 'local fields=' + lua_value(transport)
              + '\nfor key,value in pairs(fields) do spec[key]=value end\nreturn spec\n')
    empty = root/'inputs/no_particles.fly2'
    materializations = {str(empty): projection.materializations[str(empty)], str(spec_path): source}
    operations = tuple(_operation(mode, 'prepare', ['lua', str(native_resource_path('build_field_iob.lua')),
        str(spec_path), mode, str(_native_ascii(native_path_resource))],
        [str(output), str(output.with_suffix('.fly2'))] if mode == 'build_fields' else [],
        'SINGLE_REFLECTION_FIELD_IOB' + ('_REOPEN' if mode == 'verify_fields' else '') + '=PASS')
        for mode in ('build_fields', 'verify_fields'))
    return model_types.NativeStagePlan(materializations, projection.input_copies, operations,
                           tuple(path for operation in operations for path in operation['outputs']))
