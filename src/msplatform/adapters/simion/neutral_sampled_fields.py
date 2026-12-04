"""Lower admitted neutral scalar collision worlds to native SIMION slots and syntax."""
from __future__ import annotations
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.native_io import apply_native_io_mode

def single_world_instances(geo, grid, origin, bg, collision, task, target):
    placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.);rotation=[[1,0,0],[0,1,0],[0,0,1]]
    first=dict(role='background',instance_index=1,priority_number=1,path=bg['path'],grid=grid,rotation=rotation,placement=placement)
    second=dict(role='world',instance_index=2,priority_number=2,path=collision['path'],grid=grid,rotation=rotation,placement=placement,physical_samples=geo['physical_samples'],electrode_witness_ids=geo['electrode_witness_ids'],surface_witnesses=task['source_records']['surface_witnesses']['path'],fractional_surface=str(target.with_suffix('.pa-surf')))
    if 'surface_state' in task['source_records']:second['surface_state']=task['source_records']['surface_state']['path']
    return [first, second]

def multi_world_instances(geometry, grid, origin, bg, converted):
    rotation=[[1,0,0],[0,1,0],[0,0,1]]
    def placement(x):return dict(x_mm=x[0],y_mm=x[1],z_mm=x[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)
    instances=[dict(role='background',instance_index=1,priority_number=1,path=bg['path'],grid=grid,rotation=rotation,placement=placement(origin))];assets={};records={};guards=[]
    for index,(task,record,surface,target) in enumerate(converted,1):
        role=f'domain_{index:02d}';geo=geometry['domains'][task['role']];d=geo['dimensions'];p=geo['pitch_mm'];native_grid=dict(zip(('nx','ny','nz'),d,strict=True),dx_mm=p,dy_mm=p,dz_mm=p)
        row=dict(role=role,instance_index=index+1,priority_number=index+1,path=record['path'],grid=native_grid,rotation=rotation,placement=placement(geo['domain']['minimum_mm']),physical_samples=geo['physical_samples'],electrode_witness_ids=geo['electrode_witness_ids'],surface_witnesses=task['source_records']['surface_witnesses']['path'],fractional_surface=str(target.with_suffix('.pa-surf')))
        if 'surface_state' in task['source_records']:row['surface_state']=task['source_records']['surface_state']['path']
        instances.append(row);key=f'collision_{index:02d}';records[key]=record;assets[task['role']]=dict(collision=key)
        guards.append(record)
        if surface is not None:records[key+'_surface']=surface;assets[task['role']]['surface']=key+'_surface';guards.append(surface)
    return instances, assets, records, guards

def collision_iob_spec(instances, *, seed, iob, control, multi):
    count=len(instances)
    if multi:
        role='neutral_multi_sampled_collision_iob_build'
        roles=dict(background='background',domains=[r['role'] for r in instances[1:]])
    else:
        role='neutral_sampled_collision_iob_build'
        roles=dict(background='background',world='world')
    return dict(schema_version=1,role=role,collision_roles=roles,instances=instances,
        seed_iob=str(seed),output_iob=str(iob),empty_particle_control=str(control),
        bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,count+1)])

def render_iob_spec(spec):
    return 'return '+lua_value(spec)+'\n'

def native_argv(executable, args, *, allow_asynchronous_io):
    return apply_native_io_mode([str(executable),'--nogui','--noprompt',*args],
        allow_asynchronous_io=allow_asynchronous_io)
