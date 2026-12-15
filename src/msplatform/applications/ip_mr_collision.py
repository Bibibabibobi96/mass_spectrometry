"""Admit canonical IP-MR numerical priority evidence before native projection."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from typing import Any, Mapping, Sequence
from msplatform.assembly.factory import assembly_geometry_members
from msplatform.io.manifest_records import verify_record
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion import ip_mr_collision as _native
from msplatform.assembly.ip_mr_collision_priority import require_foreign_member_clearance, require_background_member_coverage

def _record_json(name: str, record: Mapping[str, Any]) -> dict:
    verify_record(name, dict(record))
    return json.loads(Path(record['path']).read_text(encoding='utf8'))

def compile_ip_mr_priority(geometry: CompiledSimionGeometry, *, instances: Sequence[Mapping[str, Any]],
        roles: Mapping[str, str], background_bounds_mm: Sequence[Sequence[float]], boxes_record: Mapping[str, Any],
        clearance_record: Mapping[str, Any], source_record: Mapping[str, Any]) -> dict[str, Any]:
    """Bind explicit instance slots and the source/box-specific clearance records.

    Lengths are millimetres. This does not validate PA payloads, scalar halo,
    native priority semantics, collision occupancy or scientific qualification.
    """
    if not isinstance(geometry,CompiledSimionGeometry) or geometry.frontend_geometry.get('role')!='simion_ip_mr_complete_geometry':
        raise ValueError('complete selected IP–MR geometry required')
    required={'background','rf','ip','analyzer','detector'}
    if not isinstance(roles,Mapping) or set(roles)!=required or len(set(roles.values()))!=5 or any(not isinstance(v,str) or not v for v in roles.values()):
        raise ValueError('five distinct explicit numerical instance roles required')
    boxes=_record_json('priority boxes',boxes_record);evidence=_record_json('priority clearance',clearance_record)
    source=_record_json('priority canonical source',source_record)
    if evidence.get('role')!='diagnostic_cad_numeric_box_foreign_metal' or evidence.get('qualification') is not False:
        raise ValueError('box clearance evidence required')
    if str(evidence.get('boxes_sha256','')).upper()!=str(boxes_record['sha256']).upper() or str(evidence.get('source_sha256','')).upper()!=str(source_record['sha256']).upper():
        raise ValueError('clearance source or numerical box identity differs')
    snapshot=source['assembly'];geo=geometry.frontend_geometry
    if snapshot['composition_plan']!=geo['composition_plan'] or snapshot['components_resolved']!=geometry.components_resolved:
        raise ValueError('clearance physical composition differs from compiled geometry')
    for name in geo['composition_plan']['scope']['instance_ids']:
        if canonical_json_sha256(snapshot['components_source'][name]).lower()!=geometry.provider_content_identities[name]['source_content_sha256']:
            raise ValueError('clearance component source identity differs')
    assets=geo['asset_components']; ip,rf=roles['ip'],roles['rf'];analyzer,detector=roles['analyzer'],roles['detector']
    if set(assets)!={ip,rf,analyzer,detector} or assets[ip]!=ip or assets[rf]!=rf or assets[analyzer]!=assets[detector]:
        raise ValueError('explicit instances differ from complete selected component assets')
    mr=assets[analyzer]
    if set(snapshot['composition_plan']['scope']['instance_ids'])!={ip,rf,mr}:
        raise ValueError('selected component scope differs')
    members=assembly_geometry_members(snapshot)
    require_foreign_member_clearance(members,ip=ip,rf=rf,mr=mr,detector=detector,boxes=boxes,evidence=evidence)
    by_role=_native.validate_priority_instances(geo,instances=instances,roles=roles,boxes=boxes,
        background_bounds_mm=background_bounds_mm)
    require_background_member_coverage(members,background_bounds_mm)
    return dict(role='ip_mr_collision_priority',roles=copy.deepcopy(dict(roles)),instances=copy.deepcopy(sorted(instances,key=lambda row:row['instance_index'])),analyzer_slot=by_role[analyzer]['instance_index'],
        ip_box=copy.deepcopy(boxes['assets'][ip]),background_bounds_mm=copy.deepcopy(list(background_bounds_mm)),
        evidence_records=[dict(record,retention_role='required_evidence')
                          for record in (boxes_record,clearance_record,source_record)],
        limitations=['no occupancy or aperture validation','no scalar support or collision qualification'])

def project_ip_mr_priority(model: Any, binding: Mapping[str, Any],
                           priority_evidence: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Validate explicit background/slot geometry without materializing an output."""
    from msplatform.adapters.simion.prepared_model import model_geometry
    from msplatform.adapters.simion.iob_placement import rigid_iob_placement
    if not isinstance(priority_evidence,Mapping) or set(priority_evidence)!={'boxes_record','clearance_record','source_record'}:
        raise ValueError('explicit numerical boxes and clearance/source evidence required')
    grid=binding['grid'];origin=grid['origin_mm'];pitch=grid['pitch_mm'];dims=grid['dimensions']
    if any(type(n) is not int or n<3 for n in dims):raise ValueError('background grid requires at least three nodes per axis')
    compiled=model_geometry(model);geo=compiled.frontend_geometry
    projects=geo['composition_plan']['components'];selected=geo['composition_plan']['scope']['instance_ids']
    def component(project: str) -> str:
        values=[name for name in selected if projects[name]['component_id']==project]
        if len(values)!=1:raise ValueError('one explicitly selected '+project+' required')
        return values[0]
    rf=component('rf_multipole_ion_optics');ip=component('ion_processor')
    mr=component('multi_reflection_tof');background_id='numerical_background'
    roles=dict(background=background_id,rf=rf,ip=ip,analyzer=mr+'_analyzer',detector=mr+'_detector')
    background_bounds=[[origin[i],origin[i]+(dims[i]-1)*pitch[i]] for i in range(3)]
    instances=[dict(role=background_id,instance_index=1,priority_number=1,
        grid={**dict(zip(('nx','ny','nz'),dims)),**dict(zip(('dx_mm','dy_mm','dz_mm'),pitch))},
        rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],
        az_deg=0,el_deg=0,rt_deg=0,scale=1))]
    for index,name in enumerate((rf,ip,mr+'_analyzer',mr+'_detector'),2):
        domain=geo['numerical_domains'][name];pose=geo['asset_poses'][name]
        instances.append(dict(role=name,instance_index=index,priority_number=index,
            grid={**domain['dimensions'],**{'d'+a+'_mm':domain['cell_mm_xyz'][a] for a in 'xyz'}},
            rotation=pose['rotation'],placement=rigid_iob_placement(pose,origin_mm=[domain['instance_origin_mm'][a] for a in 'xyz'])))
    verified=compile_ip_mr_priority(compiled,instances=instances,roles=roles,background_bounds_mm=background_bounds,**dict(priority_evidence))
    return dict(compiled=compiled,grid=copy.deepcopy(grid),roles=roles,instances=instances,
                background_bounds_mm=background_bounds,verified_priority=verified)



def project_ip_mr_collision_iob(geometry: CompiledSimionGeometry, *, instances: Sequence[Mapping[str, Any]],
        roles: Mapping[str, str], background_bounds_mm: Sequence[Sequence[float]], boxes_record: Mapping[str, Any],
        clearance_record: Mapping[str, Any], source_record: Mapping[str, Any],
        asset_records: Mapping[str, Mapping[str, Mapping[str, Any]]], seed_record: Mapping[str, Any],
        empty_control_record: Mapping[str, Any], output_iob: Path) -> dict[str, Any]:
    """Produce a source-free five-slot native spec from the verified policy and exact records.

    The caller freezes and protects every returned record for both native operations.
    Node witnesses and background readback are checked by the native writer; this
    projection does not prove full collision occupancy or native priority behavior.
    """
    policy=compile_ip_mr_priority(geometry,instances=instances,roles=roles,
        background_bounds_mm=background_bounds_mm,boxes_record=boxes_record,
        clearance_record=clearance_record,source_record=source_record)
    return _native.project_collision_iob(geometry,policy=policy,asset_records=asset_records,
        seed_record=seed_record,empty_control_record=empty_control_record,output_iob=output_iob)
