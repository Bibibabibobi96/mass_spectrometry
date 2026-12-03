"""Explicit MR CAD exchange member contract shared by export and publication."""
from pathlib import Path

def delivery_paths(result: dict,root: Path,*,original_curves: bool) -> list[Path]:
    """One explicit external-delivery whitelist for CAD export and publication."""
    include=[Path(p[k]) for p in result['parts'] for k in ('native','exchange')]
    for assembly in [result]+result['subassemblies']:
        include.extend(Path(assembly[k]) for k in ('assembly_native','assembly_exchange'))
    include +=[root/n for n in ('cad_validation.json','cad_api_state.json','cad_parts_plan.json','bom.csv','DELIVERY_README.txt')]
    include +=[root/'inputs'/n for n in ('resolved_geometry.json','frozen_input.json',
        'assembly_materialization.json','field_manifest.json','assembly_manifest.json')]
    prior=root/'inputs/reused_cad_manifest.json'
    if prior.is_file():include.append(prior)
    for name in ('original_machining_hole_inventory.json','machining_hole_audit_manifest.json'):
        if (root/'inputs'/name).is_file():include.append(root/'inputs'/name)
    if original_curves:
        include +=[root/'inputs'/n for n in ('original_stripe_manifest.json','stripe_pose_manifest.json',
            'stripe_curve_contract.json','stripe_native_audit.json','stripe_parent_pose.json','stripe_child_pose.json','stripe_frame.json')]
    return include
