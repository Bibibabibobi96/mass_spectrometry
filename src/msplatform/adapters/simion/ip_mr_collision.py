"""SIMION five-slot numerical-instance checks, collision IOB lowering and Lua formatting."""
from __future__ import annotations
import copy
import math
from pathlib import Path
from typing import Any, Mapping
from msplatform.io.manifest_records import verify_record
from msplatform.adapters.simion.iob_placement import rigid_iob_placement

def validate_priority_instances(geo, *, instances, roles, boxes, background_bounds_mm):
    ordered=[roles[k] for k in ('background','rf','ip','analyzer','detector')]
    if len(instances)!=5 or {x.get('role') for x in instances}!=set(ordered):
        raise ValueError('five explicit background/RF/IP/analyzer/detector instances required')
    by_role={x['role']:x for x in instances};indices=[by_role[k].get('instance_index') for k in ordered];priorities=[by_role[k].get('priority_number') for k in ordered]
    if indices!=list(range(1,6)) or priorities!=indices or any(type(x) is not int for x in indices+priorities):
        raise ValueError('actual workbench indices and priorities must follow background/RF/IP/analyzer/detector order')
    for role in ordered[1:]:
        domain=geo['numerical_domains'][role];proposed=boxes['assets'][role];bounds=domain['bounds_mm']
        if proposed['bounds']!=[[bounds[a+'_min'],bounds[a+'_max']] for a in 'xyz'] or proposed['pitch']!=[domain['cell_mm_xyz'][a] for a in 'xyz'] or proposed['pose']!=geo['asset_poses'][role]:
            raise ValueError('certified numerical box, pitch or pose differs')
        row=by_role[role];grid=domain['dimensions'];expected_grid={**grid,**{'d'+a+'_mm':domain['cell_mm_xyz'][a] for a in 'xyz'}}
        expected_place=rigid_iob_placement(proposed['pose'],origin_mm=[domain['instance_origin_mm'][a] for a in 'xyz'])
        if row.get('grid')!=expected_grid or row.get('rotation')!=proposed['pose']['rotation'] or row.get('placement')!=expected_place:
            raise ValueError('actual physical PA instance grid or pose differs')
    if (len(background_bounds_mm)!=3 or any(len(x)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in x) or x[0]>=x[1] for x in background_bounds_mm)):
        raise ValueError('explicit finite world background bounds required')
    background=by_role[roles['background']];grid=background.get('grid',{});placement=background.get('placement',{})
    if (background.get('rotation')!=[[1,0,0],[0,1,0],[0,0,1]] or any(placement.get(k)!=v for k,v in {'az_deg':0,'el_deg':0,'rt_deg':0,'scale':1}.items())):
        raise ValueError('background requires actual axis-aligned unit-scale placement')
    for axis,b in zip('xyz',background_bounds_mm,strict=True):
        n=grid.get('n'+axis);pitch=grid.get('d'+axis+'_mm');start=placement.get(axis+'_mm')
        if (type(n) is not int or n<2 or type(pitch) not in (int,float) or not math.isfinite(pitch) or pitch<=0 or type(start) not in (int,float) or not math.isfinite(start) or [start,start+(n-1)*pitch]!=list(b)):
            raise ValueError('background actual grid and bounds differ')
    return by_role

def render_ip_mr_instance_adjust(policy: Mapping[str, Any]) -> str:
    """Render a helper for the caller-owned SIMION instance_adjust hook."""
    if policy.get('role')!='ip_mr_collision_priority' or type(policy.get('analyzer_slot')) is not int or policy['analyzer_slot']<1:
        raise ValueError('verified IP–MR priority policy required')
    box=policy['ip_box'];pose=box['pose'];rot=pose['rotation'];origin=pose['translation_mm'];bounds=box['bounds']
    def num(x: float) -> str:
        if type(x) not in (int,float) or not math.isfinite(x):raise ValueError('finite transform required')
        return format(x,'.17g')
    terms=[' + '.join(f'({num(rot[i][j])})*(ion_p{"xyz"[i]}_mm-({num(origin[i])}))' for i in range(3)) for j in range(3)]
    lines=['local function ip_mr_priority_adjust()',f'  if ion_instance ~= {policy["analyzer_slot"]} then return end']
    lines.extend(f'  local q{i+1} = {term}' for i,term in enumerate(terms))
    lines.append('  if '+ ' and '.join(f'q{i+1} >= ({num(b[0])}) and q{i+1} <= ({num(b[1])})' for i,b in enumerate(bounds))+' then ion_instance = 0 end')
    return '\n'.join([*lines,'end',''])

def project_collision_iob(geometry, *, policy, asset_records, seed_record, empty_control_record, output_iob):
    """Lower an admitted policy while rechecking exact PA, witness and evidence records."""
    for record in policy['evidence_records']:
        verify_record('collision priority evidence',dict(record))
    if set(asset_records)!=set(policy['roles'].values()):
        raise ValueError('collision records must cover exactly the five validated roles')
    records=[dict(seed_record),dict(empty_control_record),*copy.deepcopy(policy['evidence_records'])]
    from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
    verify_record('collision seed',dict(seed_record));verify_record('zero particle control',dict(empty_control_record))
    if (seed_record['bytes'],str(seed_record['sha256']).lower())!=STRUCTURAL_SEEDS[5]:
        raise ValueError('authenticated five-slot structural seed required')
    rows=[];paths=set()
    for row in policy['instances']:
        name=row['role']; supplied=asset_records[name]
        keys={'pa'} if name==policy['roles']['background'] else {'pa','fractional_surface','surface_witnesses'}
        if name!=policy['roles']['background'] and 'surface_state' in supplied:
            keys={'pa','surface_witnesses','surface_state'} | ({'fractional_surface'} if 'fractional_surface' in supplied else set())
        if set(supplied)!=keys:raise ValueError('collision PA and witness record closure differs')
        row=copy.deepcopy(row)
        for key in sorted(keys):
            record=dict(supplied[key]);verify_record(name+' '+key,record)
            path=Path(record['path']).resolve(strict=True)
            if path in paths:raise ValueError('collision input records must have distinct paths')
            paths.add(path);records.append(record)
            row['path' if key=='pa' else key]=str(path)
        if Path(row['path']).suffix.lower()!='.pa':raise ValueError('collision input requires an ordinary .pa')
        if name!=policy['roles']['background']:
            if 'fractional_surface' not in row and 'surface_state' in row:
                row['fractional_surface']=str(Path(row['path']).with_suffix('.pa-surf'))
            if Path(row['fractional_surface'])!=Path(row['path']).with_suffix('.pa-surf'):
                raise ValueError('collision fractional companion must match the PA stem')
            row['physical_samples']=copy.deepcopy(geometry.frontend_geometry['raw_physical_samples'][name])
            if not row['physical_samples']:raise ValueError('canonical physical witnesses required')
        rows.append(row)
    output=Path(output_iob).absolute()
    if output.suffix.lower()!='.iob' or output.exists() or output.resolve() in paths:
        raise ValueError('fresh IOB output path required')
    seed=Path(seed_record['path']).resolve(strict=True)
    spec=dict(schema_version=1,role='ip_mr_collision_iob_build',collision_roles=copy.deepcopy(policy['roles']),
        instances=rows,seed_iob=str(seed),output_iob=str(output),empty_particle_control=str(Path(empty_control_record['path']).resolve(strict=True)),
        bootstrap_paths=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,6)])
    return dict(policy=policy,spec=spec,immutable_records=records)
