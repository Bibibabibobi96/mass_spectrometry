"""MR physical CAD grouping, pose and source/exchange comparison semantics."""
from __future__ import annotations
import copy
import json
import hashlib
import math
from pathlib import Path
from msplatform.components.multi_reflection_tof import cad_parts as mr_cad_parts

PROJECT_TRANSFORM=[0,1,0,0,0,1,1,0,0,0,0,0,1,0,0,0]

def original_stripe_instances(parts: list[dict],geometry: dict,curve_contract: dict,
    native_audit: dict,parent_audit: dict,child_pose: dict,frame: dict) -> list[dict]:
    """Compose recorded real poses and match exact native controls, never fit."""
    from msplatform.components.multi_reflection_tof.cad_pose import compose
    if native_audit.get('status')!='success' or parent_audit.get('status')!='success':
        raise ValueError('Original native/parent read evidence is incomplete')
    if frame['target_frame']!=geometry['frame_id']:raise ValueError('Original native target frame differs')
    f=frame['target_from_source'];rotation=f['rotation']
    frame_array=[rotation[column][row] for row in range(3) for column in range(3)]+[
        float(v)/1000 for v in f['translation_mm']]+[1.,0.,0.,0.]
    originals={int(d['name'].split('ion foil ')[1].split('.')[0]):d for d in native_audit['documents']}
    children=child_pose['components'];theory=curve_contract['dual_stripe'];result=copy.deepcopy(parts)
    instances={'s1_electrode_11':(11,1,'ion foil 1-3'),'s1_electrode_12':(12,1,'ion foil 1-4'),
        's2_electrode_13':(13,3,'ion foil 3-3'),'s2_electrode_14':(14,3,'ion foil 3-4'),
        'central_ion_foil_ground':(15,2,'ion foil 2-2')}
    for spec in result:
        if spec['name'] not in instances:continue
        eid,number,suffix=instances[spec['name']]
        # A ground voltage/id is shared by unrelated physical pieces. Original
        # geometry and pose belong only to these audited physical instances.
        if spec['electrode_namespace']!='analyzer' or spec['electrode_id']!=eid:
            raise ValueError('Original physical instance electrical identity differs')
        doc=originals[number]
        source=Path(doc['path'])
        if hashlib.sha256(source.read_bytes()).hexdigest()!=geometry['cad_body_topology_identity']['source_native_sha256'][f'ion_foil_{number}']:
            raise ValueError('Original native identity differs from frozen geometry')
        matches=[c for c in children if c['instance_name'].endswith(suffix)]
        if len(matches)!=1:raise ValueError('Original physical instance mapping is not unique')
        top=compose(matches[0]['solidworks_transform_array'],parent_audit['parent']['transform'])
        top_array=sum(top['rotation'],[])+top['translation_m']+[1.,0.,0.,0.]
        world=compose(top_array,frame_array)
        transform=sum(world['rotation'],[])+world['translation_m']+[1.,0.,0.,0.]
        definitions=[]
        if number in (1,3):
            edges=theory['theory_profile'][f'set_{1 if number==1 else 2}']
            sign=1 if spec['electrode_id'] in (11,13) else -1
            definitions=[(k,v,sign) for k,v in edges.items() if isinstance(v,dict) and v.get('basis')=='cubic_bspline']
        else:
            central=theory['central_ground_profile']
            definitions=[(side+'.'+k,v,1) for side in ('positive_x','negative_x','terminal_profile')
                for k,v in central[side].items() if isinstance(v,dict) and v.get('basis')=='cubic_bspline']
        evidence=[]
        for label,definition,sign in definitions:
            candidates=[];target=definition['control_points_yz_mm']
            for edge in doc['body_bspline_edges']:
                if edge['order']!=definition['order'] or len(edge['knots'])!=len(definition['knots']) or len(edge['control_points_local_m'])!=len(target):continue
                controls=[[sum(float(p[i])*transform[i*3+j] for i in range(3))*1000+transform[9+j]*1000
                    for j in range(3)] for p in edge['control_points_local_m']]
                for reverse in (False,True):
                    points=controls[::-1] if reverse else controls
                    knots=[edge['knots'][0]+edge['knots'][-1]-k for k in edge['knots'][::-1]] if reverse else edge['knots']
                    dk=max(abs(a-b) for a,b in zip(knots,definition['knots'],strict=True))
                    dp=max(abs(point[j+1]-expected[j]*(sign if j==1 else 1))
                        for point,expected in zip(points,target,strict=True) for j in range(2))
                    candidates.append((dp,dk,edge['edge_index'],reverse))
            if not candidates:raise ValueError('Original B-spline definition missing: '+label)
            dp,dk,index,reverse=min(candidates)
            if dp>1e-5 or dk>1e-12:raise ValueError('Original B-spline controls/knots differ: '+label)
            evidence.append(dict(definition=label,max_control_delta_mm=dp,max_knot_delta=dk,edge_index=index,reverse=reverse))
        spec.update(geometry_kind='original_native_solid',original_native=str(source),project_transform=transform,
            original_exact_local_box_mm=doc['exact_local_box_mm'],original_volume_mm3=doc['volume_mm3'],
            original_body_bspline_edges=doc['body_bspline_edges'],
            original_curve_matches=evidence,curve_representation='original_native_bspline_and_features__not_sample_fit',
            simulation_representation='frozen_sampled_polygon__non_beam_fastener_details_omitted')
    return result

def expected_bounds_mm(spec: dict) -> list[float]:
    """Bounds of the frozen solids; declared internal cuts retain outer extrema."""
    boxes=[]
    for op in spec['solids']:
        if 'box_mm' in op:boxes.append(op['box_mm']);continue
        p=op['polygon_yz_mm']
        boxes.append([op['x'][0],min(v[0] for v in p),min(v[1] for v in p),
                      op['x'][1],max(v[0] for v in p),max(v[1] for v in p)])
    return [min(b[i] for b in boxes) for i in range(3)]+[max(b[i+3] for b in boxes) for i in range(3)]

def verify_assembly_leaves(inspected: dict,rows: list[dict],*,native: bool,engineering_step: bool=False) -> None:
    """Match every reopened leaf's world extrema/volume, not just a total."""
    if inspected['leaf_count']!=len(rows):raise RuntimeError('Reopened assembly leaf count differs')
    remaining=list(rows)
    for leaf in inspected['leaves']:
        if native:
            references=[r for r in remaining if Path(leaf['native_reference']).resolve()==Path(r['native']).resolve()]
            if len(references)!=1:raise RuntimeError('Saved native leaf world geometry reference differs')
            if max(abs(a-b) for a,b in zip(leaf['transform'],references[0].get('project_transform',PROJECT_TRANSFORM),strict=True))>1e-12:
                raise RuntimeError('Saved native leaf world pose differs')
        matches=[r for r in remaining if
            max(abs(a-b) for a,b in zip(leaf['world_box_mm'],r['project_box_mm'],strict=True))<=(0.005 if engineering_step and not native else 1e-5)
            and (engineering_step and not native or abs(leaf['volume_mm3']-r['volume_mm3'])<=max(1e-5,r['volume_mm3']*1e-9))
            and all(leaf.get(k)==r[k] for k in ('solid_count','sheet_count') if k in r)
            and (not native or Path(leaf['native_reference']).resolve()==Path(r['native']).resolve())]
        if not matches:
            nearest=min(remaining,key=lambda r:max(abs(a-b) for a,b in zip(leaf['world_box_mm'],r['project_box_mm'],strict=True)))
            detail=dict(actual_name=leaf['name'],actual_reference=leaf['native_reference'],
                actual_box_mm=leaf['world_box_mm'],actual_volume_mm3=leaf['volume_mm3'],
                nearest_name=Path(nearest['native']).stem,
                box_delta_mm=[a-b for a,b in zip(leaf['world_box_mm'],nearest['project_box_mm'],strict=True)],
                volume_delta_mm3=leaf['volume_mm3']-nearest['volume_mm3'])
            raise RuntimeError('Reopened leaf world geometry/volume does not match frozen part: '+json.dumps(detail))
        remaining.remove(matches[0])
        if engineering_step and not native:
            reference=matches[0]
            leaf['physical_component']=reference['name']
            leaf['volume_delta_mm3']=leaf['volume_mm3']-reference['volume_mm3']
            leaf['volume_delta_relative']=leaf['volume_delta_mm3']/reference['volume_mm3'] if reference['volume_mm3'] else None
            leaf['max_extrema_delta_mm']=max(abs(a-b) for a,b in zip(leaf['world_box_mm'],reference['project_box_mm'],strict=True))
            leaf['trimmed_edge_validation']=compare_trimmed_curve_samples(reference.get('trimmed_curve_sample_files',[]),leaf.get('trimmed_curve_sample_files',[]))

def verify_preserved_bspline_edges(observed: list[dict],expected: list[dict]) -> dict:
    """Match audited exact local controls/knots; edge indices may change."""
    remaining=list(observed);deltas=[]
    if len(remaining)!=len(expected):raise RuntimeError('Exact B-spline edge count changed')
    for reference in expected:
        candidates=[]
        for index,edge in enumerate(remaining):
            if edge['order']!=reference['order'] or len(edge['knots'])!=len(reference['knots']):continue
            if len(edge['control_points_local_m'])!=len(reference['control_points_local_m']):continue
            for reverse in (False,True):
                controls=edge['control_points_local_m'][::-1] if reverse else edge['control_points_local_m']
                knots=[edge['knots'][0]+edge['knots'][-1]-v for v in edge['knots'][::-1]] if reverse else edge['knots']
                dp=max(abs(a-b)*1000 for p,q in zip(controls,reference['control_points_local_m'],strict=True) for a,b in zip(p,q,strict=True))
                dk=max(abs(a-b) for a,b in zip(knots,reference['knots'],strict=True))
                candidates.append((dp,dk,index))
        if not candidates:raise RuntimeError('Audited exact B-spline edge missing')
        dp,dk,index=min(candidates)
        if dp>1e-5 or dk>1e-12:raise RuntimeError('Exact B-spline controls or knots changed')
        remaining.pop(index);deltas.append(dp)
    return dict(edge_count=len(expected),max_control_delta_mm=max(deltas),knots_preserved=True)

def compare_trimmed_curve_samples(reference_files: list[str],observed_files: list[str],*,straight_only: bool=False) -> dict:
    """Finite world-space edge comparison, not control encoding or a global bound."""
    import numpy as np
    from scipy.interpolate import CubicSpline
    if len(reference_files)!=len(observed_files):raise RuntimeError('STEP body count differs')
    references=[edge for path in reference_files for edge in json.loads(Path(path).read_text())['edges']]
    remaining=[edge for path in observed_files for edge in json.loads(Path(path).read_text())['edges']]
    if straight_only:
        references=[edge for edge in references if not edge['is_bspline']]
        remaining=[edge for edge in remaining if not edge['is_bspline']]
    if len(references)!=len(remaining):raise RuntimeError('STEP trim edge topology changed')
    results=[]
    for reference in references:
        p=np.asarray(reference['world_points_mm'],dtype=float)
        axis=int(np.argmax(np.ptp(p,axis=0)))
        ordered=np.argsort(p[:,axis]);p=p[ordered]
        if np.any(np.diff(p[:,axis])<=0):raise RuntimeError('Actual edge has no supported monotone coordinate')
        candidates=[]
        for i,edge in enumerate(remaining):
            if edge['is_bspline']!=reference['is_bspline']:continue
            q=np.asarray(edge['world_points_mm'],dtype=float)
            score=max(np.max(np.abs(p.min(axis=0)-q.min(axis=0))),np.max(np.abs(p.max(axis=0)-q.max(axis=0))))
            candidates.append((float(score),i))
        if not candidates:raise RuntimeError('STEP actual curve type changed')
        _,index=min(candidates);edge=remaining.pop(index)
        q=np.asarray(edge['world_points_mm'],dtype=float);q=q[np.argsort(q[:,axis])]
        if np.any(np.diff(q[:,axis])<=0):raise RuntimeError('STEP edge has no supported monotone coordinate')
        endpoint=max(float(np.linalg.norm(p[0]-q[0])),float(np.linalg.norm(p[-1]-q[-1])))
        spans=[];mask=np.ones(len(p),dtype=bool)
        if not reference['is_bspline']:
            spans=[endpoint]
        for stride in ((2,1) if reference['is_bspline'] else (1,)):
            if not reference['is_bspline']:break
            sampled=q[::stride]
            if not np.array_equal(sampled[-1],q[-1]):sampled=np.vstack((sampled,q[-1]))
            mask=(p[:,axis]>=sampled[0,axis])&(p[:,axis]<=sampled[-1,axis])
            if not np.any(mask):raise RuntimeError('STEP curve has no common spatial extent')
            predicted=CubicSpline(sampled[:,axis],sampled,axis=0)(p[mask,axis])
            spans.append(float(np.max(np.linalg.norm(predicted-p[mask],axis=1))))
        delta=max(endpoint,*spans)
        if delta>0.005:raise RuntimeError(f'STEP actual trim deviation {delta} mm exceeds approved 0.005 mm')
        results.append(dict(reference_edge=reference['edge_ordinal'],observed_edge=edge['edge_ordinal'],
            is_bspline=reference['is_bspline'],endpoint_delta_mm=endpoint,max_sampled_delta_mm=delta,
            support_levels_max_mm=spans,support_refinement_change_mm=abs(spans[-1]-spans[0]),
            common_reference_points=int(np.count_nonzero(mask))))
    return dict(status='PASS',edge_count=len(results),max_sampled_delta_mm=max((row['max_sampled_delta_mm'] for row in results),default=0),
        tolerance_mm=0.005,qualification='user_approved_finite_engineering_STEP_exchange__not_strict_global_bound',edges=results)

def frozen_mirror_pose_transforms(source_geometry: dict, target_geometry: dict,
                                 source_authority: dict, target_authority: dict) -> dict[str,list[float]]:
    """Validate the declared rigid mirror change and return world row-vector poses.

    The sealed parallel bodies remain the shape authority. Only the fourteen
    mirror bodies may move; non-mirror geometry and component voltages remain
    unchanged. Analyzer potentials come from the new complete authority.
    """
    if source_geometry.get('mirror_convergence_transform'):
        raise ValueError('Frozen mirror pose source must be parallel')
    tilt=target_geometry.get('mirror_convergence_transform') or {}
    if (set(tilt)!={'angle_deg','pivot_positive_project_mm','negative_side','solid_representation'}
        or tilt['negative_side']!='exact_z_reflection' or tilt['solid_representation']!='extruded_yz_polygon'):
        raise ValueError('Explicit frozen mirror convergence transform required')
    angle=float(tilt['angle_deg']);pivot=list(map(float,tilt['pivot_positive_project_mm']))
    if not math.isfinite(angle) or not 0<angle<90 or len(pivot)!=3 or pivot[0]!=0 or not all(map(math.isfinite,pivot)):
        raise ValueError('Invalid frozen mirror pivot or angle')
    changed={'mirror_electrodes','mirror_ground_shields','mirror_e_closures',
             'mirror_convergence_transform','two_prism_low_field_reference_section','metadata'}
    if {k:v for k,v in source_geometry.items() if k not in changed}!={k:v for k,v in target_geometry.items() if k not in changed}:
        raise ValueError('Non-mirror frozen geometry differs')
    if {k:v for k,v in source_authority.items() if k!='analyzer_electrode_voltages_v'}!={k:v for k,v in target_authority.items() if k!='analyzer_electrode_voltages_v'}:
        raise ValueError('Non-analyzer frozen authority differs')
    old={p['name']:p for p in mr_cad_parts.compile_parts(source_geometry,source_authority)}
    new={p['name']:p for p in mr_cad_parts.compile_parts(target_geometry,target_authority)}
    if set(old)!=set(new):raise ValueError('Frozen physical component names differ')
    cosine,sine=math.cos(math.radians(angle)),math.sin(math.radians(angle));poses={}
    for name,part in new.items():
        reference=old[name]
        if not name.startswith('mirror_'):
            if part['solids']!=reference['solids'] or part['cuts']!=reference['cuts']:
                raise ValueError('Non-mirror solid or aperture differs: '+name)
            continue
        negative=reference['solids'][0]['polygon_yz_mm'][0][1]<0
        signed_sine=-sine if negative else sine
        world_pivot=[pivot[0],pivot[1],-pivot[2] if negative else pivot[2]]
        rotation=[[1,0,0],[0,cosine,-signed_sine],[0,signed_sine,cosine]]
        translation=[(world_pivot[j]-sum(world_pivot[i]*rotation[i][j] for i in range(3)))/1000 for j in range(3)]
        pose=sum(rotation,[])+translation+[1,0,0,0]
        for role in ('solids','cuts'):
            if len(part[role])!=len(reference[role]):raise ValueError('Mirror body/aperture count differs: '+name)
            for current,prior in zip(part[role],reference[role],strict=True):
                if role=='cuts':
                    # The parallel shield cutter crosses both mirrors; the
                    # tilted compiler uses one oversized cutter per side.
                    # Compare the actual removed rectangle inside this solid,
                    # not irrelevant cutter extent outside the metal.
                    local=[[sum((([0,y,z][i]-translation[i]*1000)*rotation[j][i]) for i in range(3))
                            for j in (1,2)] for y,z in current['polygon_yz_mm']]
                    limits=lambda points: [min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]
                    actual_box=limits(local);prior_box=limits(prior['polygon_yz_mm'])
                    solid_box=limits(reference['solids'][0]['polygon_yz_mm'])
                    corners=sorted([[actual_box[0],actual_box[1]],[actual_box[2],actual_box[1]],[actual_box[2],actual_box[3]],[actual_box[0],actual_box[3]]])
                    distance=lambda p,q:max(abs(a-b) for a,b in zip(p,q,strict=True))
                    rectangle_delta=max(max(min(distance(p,q) for q in corners) for p in local),
                                        max(min(distance(p,q) for p in local) for q in corners))
                    if len(local)!=4 or rectangle_delta>1e-8:
                        raise ValueError('Mirror aperture is not a rigid rectangle: '+name)
                    clipped=lambda box: [max(box[i],solid_box[i]) for i in range(2)]+[min(box[i],solid_box[i]) for i in (2,3)]
                    if current['x']!=prior['x'] or max(abs(a-b) for a,b in zip(clipped(actual_box),clipped(prior_box),strict=True))>1e-8:
                        raise ValueError('Mirror aperture differs inside the conductor: '+name)
                    continue
                points=[[sum([0,y,z][i]*rotation[i][j] for i in range(3))+translation[j]*1000 for j in (1,2)]
                        for y,z in prior['polygon_yz_mm']]
                actual=sorted(current['polygon_yz_mm']);expected=sorted(points)
                if current['x']!=prior['x'] or len(actual)!=len(expected) or max(abs(a-b) for p,q in zip(actual,expected,strict=True) for a,b in zip(p,q,strict=True))>1e-8:
                    raise ValueError('Mirror shape is not the declared rigid pose: '+name)
        poses[name]=pose
    if len(poses)!=14:raise ValueError('Frozen mirror pose requires all fourteen mirror components')
    return poses

def electrical_step_groups(source: Path, frozen_inputs: dict[str,Path], *, frozen_mirror_pose: bool=False) -> list[dict]:
    """Reuse sealed native bodies/poses; separate C0 from actual conductors."""
    manifest=json.loads((source/'run_manifest.json').read_text(encoding='utf-8-sig'))
    if manifest['status']!='success' or manifest['project']!='multi_reflection_tof':
        raise ValueError('Electrical STEP requires a successful project CAD source')
    records={Path(r['path']).resolve():r for r in manifest['outputs']}
    records.update({Path(r['path']).resolve():r for r in manifest.get('inputs',{}).values() if isinstance(r,dict) and r.get('path')})
    def sealed(path):
        row=records.get(path.resolve())
        if row is None or path.stat().st_size!=row['bytes'] or hashlib.sha256(path.read_bytes()).hexdigest().lower()!=row['sha256'].lower():
            raise ValueError('Sealed electrical CAD source differs: '+str(path))
    source_inputs={}
    for key,path in frozen_inputs.items():
        prior=source/'inputs'/({'geometry':'resolved_geometry.json','authority':'frozen_input.json',
            'materialization':'assembly_materialization.json'}[key])
        if frozen_mirror_pose:sealed(prior)
        elif path.read_bytes()!=prior.read_bytes():raise ValueError('Electrical CAD frozen input differs: '+key)
        source_inputs[key]=prior
    poses={};target_parts={}
    if frozen_mirror_pose:
        source_g=json.loads(source_inputs['geometry'].read_text());target_g=json.loads(frozen_inputs['geometry'].read_text())
        source_a=json.loads(source_inputs['authority'].read_text());target_a=json.loads(frozen_inputs['authority'].read_text())
        poses=frozen_mirror_pose_transforms(source_g,target_g,source_a,target_a)
        target_parts={p['name']:p for p in mr_cad_parts.compile_parts(target_g,target_a)}
    for name in ('cad_validation.json','cad_parts_plan.json'):sealed(source/name)
    validation=json.loads((source/'cad_validation.json').read_text())
    specs=json.loads((source/'cad_parts_plan.json').read_text())
    if validation['status']!='PASS' or not validation.get('mounting_holes_omitted'):
        raise ValueError('Electrical STEP requires the accepted no-hole CAD variant')
    by_name={row['name']:row for row in validation['parts']};groups={}
    for original_spec in specs:
        spec=copy.deepcopy(original_spec)
        row=copy.deepcopy(by_name[spec['name']]);native=Path(row['native']).resolve()
        if not native.is_relative_to(source.resolve()):raise ValueError('Native CAD is outside its sealed source')
        sealed(native)
        if frozen_mirror_pose:
            spec['voltage_v']=target_parts[spec['name']]['voltage_v']
            if spec['name'] in poses:
                from msplatform.components.multi_reflection_tof.cad_pose import compose
                row['source_project_transform']=row['project_transform']
                world=compose(row['project_transform'],poses[spec['name']])
                row['project_transform']=sum(world['rotation'],[])+world['translation_m']+[1,0,0,0]
                row['project_box_mm']=expected_bounds_mm(target_parts[spec['name']])
                row['regenerate_trimmed_curve_samples']=True
                row['frozen_mirror_world_transform']=poses[spec['name']]
        c0=spec['electrode_namespace']=='boundary'
        key=('c0',0) if c0 else ('voltage',float(spec['voltage_v']))
        if key not in groups:
            stem='c0_boundary_reference' if c0 else ('grounded_conductors' if key[1]==0 else 'potential_'+spec['name'])
            groups[key]=dict(name=stem,voltage_v=key[1],optional_boundary_reference=c0,parts=[],rows=[])
        groups[key]['parts'].append({k:spec[k] for k in ('name','electrode_namespace','electrode_id','voltage_v','geometry_kind')})
        groups[key]['rows'].append(row)
    return list(groups.values())

def individual_step_groups(groups: list[dict],prior: Path) -> list[dict]:
    """Reuse sealed native samples; independently export every physical body."""
    manifest=json.loads((prior/'run_manifest.json').read_text())
    if manifest['status']!='success':raise ValueError('Individual STEP requires a successful electrical source')
    records={Path(row['path']).resolve():row for row in manifest['outputs']}
    inherited = manifest.get('inputs',{}).get('individual_step_source_manifest')
    if inherited:
        source_manifest = Path(inherited['path'])
        if source_manifest.stat().st_size != inherited['bytes'] or hashlib.sha256(source_manifest.read_bytes()).hexdigest().lower() != inherited['sha256'].lower():
            raise ValueError('Inherited native curve evidence manifest differs')
        source_records = json.loads(source_manifest.read_text())
        if source_records['status'] != 'success':
            raise ValueError('Inherited native curve evidence is not successful')
        for row in source_records['outputs']:
            records.setdefault(Path(row['path']).resolve(),row)
    checked=set()
    def sealed(path):
        path=path.resolve()
        if path in checked:return
        record=records.get(path)
        if record is None or path.stat().st_size!=record['bytes'] or hashlib.sha256(path.read_bytes()).hexdigest().lower()!=record['sha256'].lower():
            raise ValueError('Prior STEP evidence identity differs: '+str(path))
        checked.add(path)
    state=prior/'cad_api_state.json';sealed(state)
    previous=json.loads(state.read_text())['electrical_step_reopen']
    expected={row['name']:row for bundle in previous.values() for row in bundle['expected']}
    output=[];view_rows=[];view_parts=[]
    suffix={'x_0':'x_negative','x_1':'x_positive','y_0':'y_lower','y_1':'y_upper','z_0':'z_negative','z_1':'z_positive'}
    for group in groups:
        for row,part in zip(group['rows'],group['parts'],strict=True):
            if row['solid_count']+row['sheet_count']!=1:raise ValueError('Disconnected bodies require explicit further splitting: '+row['name'])
            old=expected[row['name']]
            pose_changed=bool(row.get('regenerate_trimmed_curve_samples'))
            if old['project_transform']!=row.get('source_project_transform',row['project_transform']) or (not pose_changed and old['project_box_mm']!=row['project_box_mm']):
                raise ValueError('Prior native sample world pose differs')
            if not pose_changed:
                row['trimmed_curve_sample_files']=old['trimmed_curve_sample_files']
                for path in row['trimmed_curve_sample_files']:sealed(Path(path))
            name=row['name']
            if group['optional_boundary_reference']:name='c0_reference_'+suffix[name.removeprefix('c0_reference_')]
            output.append(dict(name=name,voltage_v=part['voltage_v'],optional_boundary_reference=group['optional_boundary_reference'],parts=[part],rows=[row]))
            if not group['optional_boundary_reference']:view_rows.append(copy.deepcopy(row));view_parts.append(part)
    output.append(dict(name='mrtof_electrode_assembly',voltage_v=None,optional_boundary_reference=False,
        overview_only=True,parts=view_parts,rows=view_rows))
    return output

def connected_step_groups(groups: list[dict], prior: Path) -> list[dict]:
    """Resolve the reported same-potential contact components, not voltage groups.

    Only the explicitly named connected mirror/OA pieces are combined. The
    official solid-body union must subsequently prove connectivity. Ideal OA
    sheets stay zero-thickness; no geometry clearance is invented here.
    """
    connections = {
        'mirror_positive_a_ground_shield': ('mirror_positive_e01', 'mirror_ground_shield_1'),
        'mirror_negative_a_ground_shield': ('mirror_negative_e06', 'mirror_ground_shield_2'),
        'mirror_positive_e_outer_closure': ('mirror_positive_e05', 'mirror_outer_closure_1'),
        'mirror_negative_e_outer_closure': ('mirror_negative_e10', 'mirror_outer_closure_2'),
        'oa_grounded_enclosure_exit_grid': ('oa_enclosure', 'oa_grid_frame_2', 'oa_ideal_grid_sheet_2'),
        'oa_first_grid_electrode': ('oa_grid_frame_1', 'oa_ideal_grid_sheet_1'),
    }
    individual = {group['name']: group for group in groups if not group.get('overview_only')}
    missing = set(sum(connections.values(), ())) - set(individual)
    if missing:
        raise ValueError('Connected STEP source components missing: ' + ', '.join(sorted(missing)))
    manifest = json.loads((prior/'run_manifest.json').read_text())
    if manifest['status'] != 'success':
        raise ValueError('Connected STEP requires the successful individual source')
    records = {Path(row['path']).resolve(): row for row in manifest['outputs']}
    validation_path = prior/'cad_validation.json'
    sealed = records.get(validation_path.resolve())
    if sealed is None or sealed['sha256'].lower() != hashlib.sha256(validation_path.read_bytes()).hexdigest():
        raise ValueError('Individual STEP validation identity differs')
    previous = {row['name']: row for row in json.loads(validation_path.read_text())['electrical_groups']}
    output = []
    consumed = set()
    for name, members in connections.items():
        selected = [individual[member] for member in members]
        voltages = {group['voltage_v'] for group in selected}
        if len(voltages) != 1 or any(group['optional_boundary_reference'] for group in selected):
            raise ValueError('Different-potential or C0 components cannot be united: ' + name)
        output.append(dict(name=name, voltage_v=selected[0]['voltage_v'], optional_boundary_reference=False,
            connected_contact_repair=True, parts=[part for group in selected for part in group['parts']],
            rows=[row for group in selected for row in group['rows']]))
        consumed.update(members)
    for name, group in individual.items():
        if name in consumed:
            continue
        if any(row.get('regenerate_trimmed_curve_samples') for row in group['rows']):
            output.append(copy.deepcopy(group))
            continue
        old = previous[name]
        exchange = Path(old['assembly_exchange']).resolve()
        record = records.get(exchange)
        if record is None or exchange.stat().st_size != record['bytes'] or hashlib.sha256(exchange.read_bytes()).hexdigest().lower() != record['sha256'].lower():
            raise ValueError('Unchanged STEP exchange identity differs: ' + name)
        output.append(copy.deepcopy(group) | dict(reuse_sealed_exchange=copy.deepcopy(old)))
    output.append(dict(name='mrtof_electrode_assembly', voltage_v=None, optional_boundary_reference=False,
        overview_only=True, connected_overview=True, parts=[part for group in output if not group['optional_boundary_reference'] for part in group['parts']],
        rows=[]))
    return output
