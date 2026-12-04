"""Physical foreign-metal clearance and containment for the selected IP-MR assembly."""
from __future__ import annotations
import math
from msplatform.assembly.geometry_primitives import world_bounds

def require_foreign_member_clearance(members, *, ip, rf, mr, detector, boxes, evidence):
    mr_members=[m for m in members if m['instance_id']==mr]; rf_members=[m for m in members if m['instance_id']==rf]
    detector_members=[m for m in mr_members if m['electrode_group_id']=='detector']
    if len(detector_members)!=1: raise ValueError('one canonical detector physical member required')
    d_id=detector_members[0]['member_id']
    expected={('ip_box_vs_mr',m['instance_id'],m['member_id']) for m in mr_members}
    expected|={('detector_box_vs_analyzer',m['instance_id'],m['member_id']) for m in mr_members if m['member_id']!=d_id}
    expected|={('ip_box_vs_rf',m['instance_id'],m['member_id']) for m in rf_members}
    rows=evidence['rows'];actual=[(r['comparison'],r['instance_id'],r['member_id']) for r in rows]
    if len(actual)!=len(expected) or len(set(actual))!=len(actual) or set(actual)!=expected:
        raise ValueError('complete clearance member coverage required')
    profile=evidence['cad_profile'];tol=profile.get('length_error_bound_mm')
    if type(tol) not in (int,float) or not math.isfinite(tol) or tol<=0:
        raise ValueError('explicit positive CAD bound required')
    by_id={(m['instance_id'],m['member_id']):m for m in members}
    def box_world(box):
        bounds=box['bounds'];pose=box['pose'];center=[(b[0]+b[1])/2 for b in bounds];size=[b[1]-b[0] for b in bounds]
        if any(not math.isfinite(x) or x<=0 for x in size):raise ValueError('invalid numerical box')
        # Reuse canonical transformed conservative-bound owner for the numerical box.
        return world_bounds(dict(shape=dict(kind='box',center_mm=center,size_mm=size),transform=pose))
    world_boxes={name:box_world(boxes['assets'][name]) for name in (ip,detector)}
    for row in rows:
        member=by_id[(row['instance_id'],row['member_id'])]
        if row['source_refs']!=member['source_refs'] or row['electrode_group_id']!=member['electrode_group_id'] or row['classification']!='broadphase_clear':
            raise ValueError('clearance member evidence differs or is unresolved')
        lo,hi=world_bounds(member);a,b=world_boxes[detector if row['comparison']=='detector_box_vs_analyzer' else ip]
        lower=math.sqrt(sum(max(0.,lo[i]-b[i],a[i]-hi[i])**2 for i in range(3)))
        if not math.isfinite(lower) or lower<=2*tol:raise ValueError('foreign member numerical-box clearance is not established')

def require_background_member_coverage(members, background_bounds_mm):
    for member in members:
        lo,hi=world_bounds(member)
        if any(lo[i]<background_bounds_mm[i][0] or hi[i]>background_bounds_mm[i][1] for i in range(3)):
            raise ValueError('world background does not cover complete physical members')
