"""SolidWorks creation/reopen and exact exchange outputs for admitted MR CAD facts."""
from __future__ import annotations
import csv
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile


def export_delivery(facts: dict, output: Path) -> dict:
    """Consume admitted members; this codec owns no source or Store selection."""
    from msplatform.adapters.solidworks import resolved_geometry
    from msplatform.contracts.mr_cad_delivery import delivery_paths

    args=SimpleNamespace(**facts['options'],output=output)
    g,a=facts['geometry'],facts['authority']
    groups,parts=facts['groups'],facts['parts']
    machining_inventory=facts['machining_inventory']
    if groups is not None:
        result=resolved_geometry.export_parts([],args.output,electrical_groups=groups,reuse_native_samples=args.individual_step_delivery_run is not None)
        if args.individual_step_delivery_run:
            result['component_count']=sum(len(group['parts']) for group in groups if not group.get('overview_only'))
            result['overview_component_count']=sum(1 for group in groups if not group.get('overview_only') and not group['optional_boundary_reference'])
        if args.connected_step_contacts:result['mirror_geometry']='frozen_converging_rigid_mirror_pose' if args.frozen_mirror_pose else 'frozen_parallel_axis_aligned__zero_tilt'
        if args.frozen_mirror_pose:
            result['mirror_convergence_transform']=g['mirror_convergence_transform']
            result['analyzer_electrode_voltages_v']=a['analyzer_electrode_voltages_v']
        (args.output.parent/'cad_validation.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        (args.output.parent/'electrode_groups.json').write_text(json.dumps(result['electrical_groups'],indent=2)+'\n',encoding='utf-8')
        with (args.output.parent/'electrode_groups.csv').open('w',newline='',encoding='utf-8') as file:
            writer=csv.writer(file);writer.writerow(['step_file','voltage_v','optional_c0','physical_component','namespace','electrode_id'])
            for group in result['electrical_groups']:
                if group.get('overview_only'):continue
                for part in group['parts']:writer.writerow([group['name']+'.step',group['voltage_v'],group['optional_boundary_reference'],part['name'],part['electrode_namespace'],part['electrode_id']])
        if not args.smoke:
            description=(
                '# MR-TOF STEP Electrode Delivery\n\n'
                'All STEP files use the same global assembly origin and axes: x transverse, y slow drift, z fast reflection. Units are millimetres. Import without translation or rotation; do not centre individual files.\n\n'
                'Electrode files use the voltages listed in electrode_groups.csv. Geometry and voltages are unchanged from the previously supplied CAD package and English overview; this package only changes the exchange format. Mirror E closure plates retain the mirror E voltage.\n\n'
                'Stripe and central-foil geometry is exported from the original continuous B-spline bodies, not polyline approximations. All circular mounting holes are omitted in this simulation variant. The 4 mm beam slot is retained. No proprietary CAD files are required.\n\n'
                '## Exchange accuracy\n\n'
                'This simulation STEP package uses an approved 0.005 mm (5 micrometre) engineering exchange tolerance. Each imported physical component is checked in the global frame for body counts, exact extrema and actual trimmed edge geometry; curved edges use 2001 samples and a 1001-point support comparison. Sampled maxima are not rigorous whole-surface error bounds. Native reference CAD is unchanged. Mass-property volume deviations are reported separately in step_geometry_validation.csv and are not forced to zero. This is exchange geometry qualification, not a field or trajectory accuracy certificate.\n\n'
                'The two OA ideal grid sheets are zero-thickness electrostatic boundaries; particles are modelled as crossing them transparently. They are included with the matching grid-support voltage, and are not C0. Do not thicken them or turn them into opaque particle walls without specifying a different physical model.\n\n'
                '## C0 and open-space BEM\n\n'
                'The optional reference/c0_boundary_reference.step contains six zero-thickness surfaces at x = +/-162.5 mm, y = -242/558 mm and z = +/-425 mm. In our finite-domain model these prescribe a 0 V enclosure boundary. They are reference surfaces, not confirmed chamber CAD, extra electrode components or a manufactured shell with thickness and ports. The complete exported geometry is bilateral; x=0 is not a grounded wall.\n\n'
                'For an initial open-space BEM calculation, omit only the C0 reference sheets and retain all actual grounded conductors and shields in grounded_conductors.step. This defines an open-boundary comparison model. We have not established that omitting the enclosure has negligible influence on the ion trajectories. Keep the optional reference separate so its influence can be studied if needed.\n\n'
                'The previously supplied English overview remains applicable: two linear acceleration regions, exit focus at z=0, source settings, K, mirror symmetry and nominal incidence are unchanged. Import the STEP files instead of the proprietary files mentioned there. This is simulation geometry, not manufacturing drawings or a numerical-accuracy certificate.\n')
            if args.individual_step_delivery_run:
                description += ('\n## Individual parts and assembly overview\n\nEach of the 47 physical components has its own STEP file, including separately named grounded shields, mirror partners and closure plates. The six optional C0 reference faces are also separate files. All files share the same global origin, so simultaneous import retains alignment without assembly mates.\n\nOpen assembly/mrtof_electrode_assembly.step to view all 47 physical components at once, without C0 obscuring the apparatus. This overview contains different voltages: use the individual files and CSV for solver potential assignments. STEP products are not a SolidWorks parametric mating model; an importer may choose an assembly or a multi-body representation.\n')
                description=description.replace('reference/c0_boundary_reference.step contains six','six optional reference/c0_reference_*.step files contain six').replace('grounded_conductors.step','the separately named grounded electrode files')
            if args.connected_step_contacts:
                description=description.replace('Each of the 47 physical components has its own STEP file, including separately named grounded shields, mirror partners and closure plates.',
                    'The 47 physical components are mapped to 40 connected-electrode STEP files. Only six contacting, same-potential local mirror/OA groups are combined; spatially disconnected conductors and positive/negative mirrors remain separate.')
                description=description.replace('view all 47 physical components at once','view all 40 connected electrode components at once')
                description += ('\n## Same-potential contact repair\n\nParallel-mirror geometry is unchanged; the mirrors are not tilted. The original separate closed solids duplicated their common internal contact faces. The corrected mirror/OA groups use exact native solid unions with unchanged external geometry, coordinates and voltages; no artificial clearance or metal displacement was introduced. See component_step_mapping.csv for every old component name and its new electrode file.\n\nThe OA grid membranes remain zero-thickness transparent sheets attached at the aperture edges of their own same-potential support. These mixed-dimensional electrodes contain a solid support and an ideal sheet, not a filled solid aperture. Your BEM importer must support this ideal-sheet boundary and stitch its matching edge to the support; if it does not, please discuss the grid modelling convention rather than silently thickening or deleting the sheet.\n')
            if args.frozen_mirror_pose:
                description=description.replace('Geometry and voltages are unchanged from the previously supplied CAD package and English overview; this package only changes the exchange format.',
                    'This package uses the current frozen converging-mirror geometry and actual electrode voltages. The old parallel-mirror overview and voltage table are not its authority; use this package index and the accompanying updated overview.')
                description=description.replace('The previously supplied English overview remains applicable: two linear acceleration regions, exit focus at z=0, source settings, K, mirror symmetry and nominal incidence are unchanged.',
                    'Two linear acceleration regions and the source geometry are retained; mirror placement and analyzer voltages are updated.')
                description=description.replace('Parallel-mirror geometry is unchanged; the mirrors are not tilted.',
                    'Both mirrors converge symmetrically about z=0. All mirror electrodes, inner shields and outer closure plates receive the same rigid placement on their own side.')
                description=description.replace('unchanged external geometry, coordinates and voltages','preserved local solid shapes, frozen current world coordinates and current voltages')
                tilt=g['mirror_convergence_transform']
                description+=f"\nSingle-mirror convergence angle: {tilt['angle_deg']:.17g} degrees; included pair angle: {2*tilt['angle_deg']:.17g} degrees. Positive pivot: {tilt['pivot_positive_project_mm']} mm; the negative side is its exact z reflection. Linear-width Stripe electrodes remain present at 0 V. The quintic Stripe pair uses the voltage in electrode_groups.csv.\n"
            root=args.output.parent;(root/'README.md').write_text(description,encoding='utf-8')
            with (root/'step_geometry_validation.csv').open('w',newline='',encoding='utf-8') as file:
                writer=csv.writer(file);writer.writerow(['step_file','physical_component','solid_count','sheet_count','max_extrema_delta_mm','max_sampled_edge_delta_mm','volume_delta_mm3','volume_delta_relative'])
                for group in result['electrical_groups']:
                    for leaf in group['exchange_reopen']['leaves']:
                        if group.get('overview_only'):continue
                        writer.writerow([group['name']+'.step',leaf['physical_component'],leaf['solid_count'],leaf['sheet_count'],leaf['max_extrema_delta_mm'],leaf['trimmed_edge_validation']['max_sampled_delta_mm'],leaf['volume_delta_mm3'],leaf['volume_delta_relative']])
            with zipfile.ZipFile(root/'mrtof_step_delivery.zip','w',zipfile.ZIP_DEFLATED) as archive:
                for group in result['electrical_groups']:
                    folder='assembly' if group.get('overview_only') else ('reference' if group['optional_boundary_reference'] else 'electrodes')
                    archive.write(group['assembly_exchange'],folder+'/'+group['name']+'.step')
                for name in ('README.md','electrode_groups.csv','step_geometry_validation.csv'):archive.write(root/name,name)
                if args.connected_step_contacts:
                    mapping=root/'component_step_mapping.csv'
                    with mapping.open('w',newline='',encoding='utf-8') as file:
                        writer=csv.writer(file);writer.writerow(['old_step_file','new_step_file','voltage_v','component','reason'])
                        for group in result['electrical_groups']:
                            if group.get('overview_only'):continue
                            for part in group['parts']:
                                reason='contacting_same_potential_union__ideal_sheets_retained' if group.get('connected_contact_repair') else 'unchanged_independent_component'
                                writer.writerow([part['name']+'.step',group['name']+'.step',group['voltage_v'],part['name'],reason])
                    archive.write(mapping,mapping.name)
            with zipfile.ZipFile(root/'mrtof_step_delivery.zip') as archive:
                if archive.testzip() is not None:raise RuntimeError('STEP delivery ZIP integrity failed')
        return result
    result=resolved_geometry.export_parts(parts,args.output,smoke=args.smoke,reuse=args.reuse_saved_parts,exchange_format=args.exchange_format,
                        inspect_machining_holes=args.inspect_machining_holes,omit_holes=args.omit_mounting_holes,
                        machining_inventory=machining_inventory)
    if args.inspect_machining_holes:
        (args.output.parent/'machining_hole_inventory.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        return result
    (args.output.parent/'cad_validation.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (args.output.parent/'cad_parts_plan.json').write_text(json.dumps(parts,indent=2)+'\n',encoding='utf-8')
    with (args.output.parent/'bom.csv').open('w',newline='',encoding='utf-8') as f:
        fields=['name','group','electrode_namespace','electrode_id','voltage_v','geometry_kind'];writer=csv.DictWriter(f,fieldnames=fields)
        writer.writeheader();writer.writerows({k:p[k] for k in fields} for p in (parts[:1] if args.smoke else parts))
    description=(
        'MR-TOF frozen resolved engineering CAD delivery\n'
        'Units: project millimetres; assembly frame x=transverse, y=drift, z=reflection.\n'
        'Original Stripe part axes remain source-native; other parts use (project y,project z,project x). Exact per-part transforms are in cad_parts_plan.json/cad_validation.json.\n'
        'Individual neutral files use those declared local axes; use assembly exchange files for world placement.\n'
        'Parasolid assembly exchange is flattened world geometry; editable hierarchy/references remain in SLDASM and the electrical grouping is retained in BOM.\n'
        'Stripe curves: exact original native B-splines, not refitted or polyline CAD. Circular mounting-hole omission is explicitly recorded per part; rectangular beam slots and other features are retained. Modified no-hole volumes use their own cold-verified references, not original perforated-part volumes.\n'
        'CAD parts are physical/electrical groups, not a complete manufacturing design.\n'
        'C0 reference faces and OA ideal transparent sheets are zero thickness.\n'
        'Detector is the simulation-declared envelope, not a detailed MCP construction.\n'
        'No invented materials, tolerances, fasteners, insulators, supports, C0 thickness or ports.\n'
        'Frozen source geometry, authority and actual assembly materialization are in inputs/.\n'
        'BOM retains voltage namespaces; no different-potential conductors are merged.\n'
        'Native and neutral reopen results, dimensions, volumes, topology, interference and original preferences: cad_validation.json/cad_api_state.json.\n'
        'Native part/assembly reopens are read-only validation; editable custom-property repair is not a manufacturing qualification.\n'
        'No simulation numerical or manufacturing Formal qualification is granted.\n')
    if args.smoke:description+='SMOKE ONLY: one named component; not the complete assembly delivery.\n'
    (args.output.parent/'DELIVERY_README.txt').write_text(description,encoding='utf-8')
    if not args.smoke:
        with zipfile.ZipFile(args.output.parent/'mrtof_cad_delivery.zip','w',zipfile.ZIP_DEFLATED) as archive:
            # Only the verified deliverables and declared reference metadata;
            # vendor error logs, internal launchers and temporary files stay in run.
            include=delivery_paths(result,args.output.parent,original_curves=bool(args.original_stripe_run))
            for f in include:
                if not f.is_file():raise RuntimeError('Validated delivery dependency missing: '+str(f))
                archive.write(f,f.relative_to(args.output.parent).as_posix())
    return result
