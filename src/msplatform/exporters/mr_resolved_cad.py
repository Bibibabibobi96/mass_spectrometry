"""MR CAD command and verified delivery publication glue; no COM execution."""
from __future__ import annotations
import argparse
import csv
import json
import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from msplatform.components.multi_reflection_tof import cad_parts as mr_cad_parts

from msplatform.components.multi_reflection_tof import cad_semantics
from msplatform.adapters.solidworks import resolved_geometry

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

def docx_document_text(path: Path) -> str:
    """Read real WordprocessingML paragraphs/table cells; layout QA is separate."""
    # Microsoft Learn, Structure of a WordprocessingML document (ISO 29500):
    # word/document.xml contains w:document/w:body, w:p/w:r/w:t text.
    if path.suffix.lower()!='.docx':raise ValueError('English overview must be a Word DOCX')
    namespace='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with zipfile.ZipFile(path) as document:
        required={'[Content_Types].xml','_rels/.rels','word/document.xml'}
        if not required.issubset(document.namelist()) or document.testzip() is not None:
            raise ValueError('English overview is not a complete Word package')
        types=ET.fromstring(document.read('[Content_Types].xml'))
        if not any(e.get('PartName')=='/word/document.xml' and
            e.get('ContentType')=='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml' for e in types):
            raise ValueError('English overview Word main content type is missing')
        main=ET.fromstring(document.read('word/document.xml'))
        body=main.find(namespace+'body')
        if main.tag!=namespace+'document' or body is None:raise ValueError('English overview Word body is missing')
        text='\n'.join(''.join(e.text or '' for e in p.iter(namespace+'t')) for p in body.iter(namespace+'p'))
    if not text.strip() or re.search('[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]',text):
        raise ValueError('English overview Word body must be nonempty and contain no CJK')
    return text

def publish_validated_step_delivery(source_run: Path, output: Path,
    physical_inputs: dict[str,Path], *, check_only: bool=False) -> dict:
    """Republish already cold-read electrical STEP bytes, without invoking CAD."""
    source_run=source_run.resolve()
    manifest=json.loads((source_run/'run_manifest.json').read_text(encoding='utf-8-sig'))
    if manifest.get('status')!='success' or manifest.get('project')!='multi_reflection_tof':
        raise ValueError('STEP publication requires the verified completed CAD manifest')
    records={Path(r['path']).resolve():r for r in [manifest['run_config'],*manifest['inputs'].values(),*manifest['outputs']]
             if isinstance(r,dict) and r.get('path')}
    def sealed_bytes(path):
        payload=path.read_bytes();record=records.get(path.resolve())
        if not record or len(payload)!=record['bytes'] or hashlib.sha256(payload).hexdigest().upper()!=record['sha256'].upper():
            raise ValueError('Published STEP source identity differs: '+str(path))
        return payload
    validation=json.loads(sealed_bytes(source_run/'cad_validation.json'))
    api=json.loads(sealed_bytes(source_run/'cad_api_state.json'))
    summary=json.loads((source_run/'summary.json').read_text(encoding='utf-8-sig'))
    publication_failure=(summary.get('status')=='failed' and summary.get('role')=='mrtof_cad_export_summary'
        and str(summary.get('reason','')).startswith('Verified success run manifest was published, but capacity ledger finalization failed;'))
    if summary.get('status')!='success' and not publication_failure:
        raise ValueError('STEP source has a genuine CAD failure, not capacity publication failure')
    if not all(api.get(k) is True for k in ('preferences_restored','restored_preferences_equal_original','owned_process_exited')) or api.get('remaining_documents_retained')!=[]:
        raise ValueError('STEP source CAD shutdown/settings restoration is incomplete')
    groups=validation.get('electrical_groups',[])
    physical=[g for g in groups if not g.get('overview_only') and not g.get('optional_boundary_reference')]
    references=[g for g in groups if g.get('optional_boundary_reference')]
    overviews=[g for g in groups if g.get('overview_only')]
    if (validation.get('status')!='PASS' or validation.get('exchange_format')!='step'
        or not validation.get('mounting_holes_omitted') or len(physical)!=40 or len(references)!=6 or len(overviews)!=1):
        raise ValueError('STEP publication requires complete 40-electrode, six-reference and overview validation')
    for group in groups:
        if not group.get('native_cold_reopen') or group.get('interferences')!=[]:
            raise ValueError('STEP cold read or electrical contact validation failed')
        if not group.get('overview_only') and any(p['voltage_v']!=group['voltage_v'] for p in group['parts']):
            raise ValueError('STEP group contains different electrode voltages')
        for leaf in group['exchange_reopen']['leaves']:
            if leaf['trimmed_edge_validation']['status']!='PASS':raise ValueError('STEP trimmed edge validation failed')
    for name in ('oa_first_grid_electrode','oa_grounded_enclosure_exit_grid'):
        selected=[g for g in physical if g['name']==name]
        if len(selected)!=1 or sum(p['sheet_count'] for p in selected[0]['exchange_reopen']['leaves'])!=1:
            raise ValueError('STEP ideal OA sheet boundary changed')
    for key,path in physical_inputs.items():
        if hashlib.sha256(path.read_bytes()).hexdigest().upper()!=manifest['inputs'][key]['sha256'].upper():
            raise ValueError('Publication frozen physical inputs differ: '+key)
    authority=json.loads(physical_inputs['authority'].read_text(encoding='utf-8-sig'))
    geometry=json.loads(physical_inputs['geometry'].read_text(encoding='utf-8-sig'))
    if validation.get('analyzer_electrode_voltages_v')!=authority['analyzer_electrode_voltages_v']:
        raise ValueError('STEP validation electrode voltages differ from frozen authority')
    if validation.get('mirror_convergence_transform')!=geometry.get('mirror_convergence_transform'):
        raise ValueError('STEP validation mirror pose differs from frozen geometry')
    if len({g['name'] for g in groups})!=len(groups):raise ValueError('STEP group names are duplicated')
    expected={}
    for group in groups:
        folder='assembly' if group.get('overview_only') else ('reference' if group['optional_boundary_reference'] else 'electrodes')
        expected[folder+'/'+group['name']+'.step']=Path(group['assembly_exchange'])
    for name in ('README.md','electrode_groups.csv','step_geometry_validation.csv','component_step_mapping.csv'):
        expected[name]=source_run/name
    source_zip=source_run/'mrtof_step_delivery.zip';zip_payload=sealed_bytes(source_zip)
    with zipfile.ZipFile(source_zip) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)) or set(names)!=set(expected) or archive.testzip() is not None:
            raise ValueError('STEP ZIP whitelist or integrity differs')
        for name,path in expected.items():
            if not name.isascii() or archive.read(name)!=sealed_bytes(path):raise ValueError('STEP ZIP member identity differs: '+name)
    receipt=dict(status='PASS',source_run_id=manifest['run_id'],source_run=str(source_run),
        source_manifest_status=manifest['status'],source_summary_status=summary['status'],
        source_publication_failure=publication_failure,commercial_cad_performed=False,
        validation_scope='byte-identical_republication_of_completed_STEP__not_new_commercial_cold_read',
        part_count=40,assembly_count=1,reference_count=6,zip_member_count=len(expected),
        qualification=validation['qualification'],zip_bytes=len(zip_payload),
        source_zip_sha256=hashlib.sha256(zip_payload).hexdigest().upper())
    if check_only:return receipt
    output.mkdir(parents=True,exist_ok=True)
    target=output/'mrtof_step_delivery.zip'
    if target.exists():raise FileExistsError('Publication output already exists')
    target.write_bytes(zip_payload)
    for name in ('README.md','electrode_groups.csv','step_geometry_validation.csv','component_step_mapping.csv'):
        (output/name).write_bytes(sealed_bytes(source_run/name))
    receipt['zip_path']=str(target)
    (output/'delivery_publication.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    return receipt

def publish_validated_delivery(source_run: Path,overview: Path,output: Path,
    physical_inputs: dict[str,Path],overview_manifest: Path,*,check_only: bool=False) -> dict:
    """Publish an English guide plus immutable validated ZIP bytes; never call CAD."""
    source_run=source_run.resolve()
    manifest=json.loads((source_run/'run_manifest.json').read_text(encoding='utf-8-sig'))
    if manifest.get('status')!='success' or manifest.get('project')!='multi_reflection_tof':
        raise ValueError('Publication requires a sealed successful CAD source')
    records={Path(r['path']).resolve():r for r in [manifest['run_config'],*manifest['inputs'].values(),*manifest['outputs']]
             if isinstance(r,dict) and r.get('path')}
    def sealed_bytes(path):
        payload=path.read_bytes();record=records.get(path.resolve())
        if not record or len(payload)!=record['bytes'] or hashlib.sha256(payload).hexdigest().upper()!=record['sha256'].upper():
            raise ValueError('Published CAD source identity differs: '+str(path))
        return payload
    validation=json.loads(sealed_bytes(source_run/'cad_validation.json'))
    parts=validation['parts'];assemblies=[validation]+validation['subassemblies']
    if (validation.get('status')!='PASS' or validation.get('component_count')!=53 or len(parts)!=53 or len(assemblies)!=7
        or sum(p['solid_count'] for p in parts)!=45 or sum(p['sheet_count'] for p in parts)!=8
        or sum(bool(p.get('original_native_source')) for p in parts)!=5):
        raise ValueError('Publication requires complete exact-curve CAD validation')
    if (not validation.get('mounting_holes_omitted') or
        sum(bool(p.get('machining_hole_variant')) for p in parts)!=5):
        raise ValueError('Current simulation delivery requires five validated no-hole native instances')
    for key,path in physical_inputs.items():
        if hashlib.sha256(path.read_bytes()).hexdigest().upper()!=manifest['inputs'][key]['sha256'].upper():
            raise ValueError('Publication frozen physical inputs differ: '+key)
    names=[p['name'] for p in parts]+[a['name'] for a in assemblies]
    if not all(name.isascii() for name in names):raise ValueError('Delivery names must be ASCII English')
    overview_payload=overview.read_bytes()
    doc_manifest=json.loads(overview_manifest.read_text(encoding='utf-8-sig'))
    if doc_manifest.get('status')!='success':raise ValueError('Word overview requires a sealed successful document source')
    doc_records=[r for r in doc_manifest['outputs'] if Path(r['path']).resolve()==overview.resolve()]
    if (len(doc_records)!=1 or len(overview_payload)!=doc_records[0]['bytes'] or
        hashlib.sha256(overview_payload).hexdigest().upper()!=doc_records[0]['sha256'].upper()):
        raise ValueError('Word overview differs from its sealed document source')
    text=docx_document_text(overview)
    for name in names:
        if not re.search(r'(?<![A-Za-z0-9_])'+re.escape(name)+r'(?![A-Za-z0-9_])',text):
            raise ValueError('English CAD overview is missing a delivered name: '+name)
    paths=delivery_paths(validation,source_run,original_curves=True)
    expected={p.relative_to(source_run).as_posix():records.get(p.resolve()) for p in paths}
    if len(expected)!=len(paths) or any(r is None for r in expected.values()):raise ValueError('Delivery whitelist is not sealed')
    source_zip=source_run/'mrtof_cad_delivery.zip';sealed_bytes(source_zip)
    receipt=dict(status='PASS',source_run_id=manifest['run_id'],source_run=str(source_run),
        source_zip_sha256=records[source_zip.resolve()]['sha256'],part_count=53,assembly_count=7,
        solid_count=45,sheet_count=8,commercial_cad_performed=False,
        validation_scope='byte-identical_republication_of_sealed_cad__not_new_commercial_cold_read',
        qualification=validation['qualification'],english_overview_sha256=hashlib.sha256(overview_payload).hexdigest(),
        overview_source_run_id=doc_manifest['run_id'],overview_manifest_sha256=hashlib.sha256(overview_manifest.read_bytes()).hexdigest(),
        zip_member_count=len(expected)+1)
    with zipfile.ZipFile(source_zip) as original:
        infos=original.infolist();members=[info.filename for info in infos]
        if len(set(members))!=len(members) or set(members)!=set(expected) or not all(n.isascii() for n in members):
            raise ValueError('Sealed delivery ZIP whitelist/names differ')
        payloads={}
        for info in infos:
            payload=original.read(info);record=expected[info.filename]
            if len(payload)!=record['bytes'] or hashlib.sha256(payload).hexdigest().upper()!=record['sha256'].upper():
                raise ValueError('Sealed delivery ZIP member differs: '+info.filename)
            payloads[info.filename]=payload
        if check_only:return receipt
        output.mkdir(parents=True,exist_ok=True);target=output/'mrtof_cad_delivery.zip'
        if target.exists():raise FileExistsError('Publication output already exists')
        temporary=output/'.mrtof_cad_delivery.zip.part'
        with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as published:
            for info in infos:published.writestr(info,payloads[info.filename])
            published.writestr('CAD_OVERVIEW.docx',overview_payload)
        with zipfile.ZipFile(temporary) as published:
            if published.testzip() is not None or set(published.namelist())!=set(expected)|{'CAD_OVERVIEW.docx'}:
                raise RuntimeError('Published ZIP integrity failed')
            for name,payload in payloads.items():
                if published.read(name)!=payload:raise RuntimeError('Published CAD member bytes changed: '+name)
        temporary.replace(target)
    receipt.update(zip_path=str(target),zip_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),zip_bytes=target.stat().st_size)
    (output/'CAD_OVERVIEW.docx').write_bytes(overview_payload)
    (output/'delivery_publication.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    return receipt

def main() -> int:
    """Consume the frozen current field and actual assembly, never live config."""
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('geometry','authority','materialization','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--check-only',action='store_true');parser.add_argument('--smoke',action='store_true')
    parser.add_argument('--smoke-part',help='Existing frozen part name; requires --smoke')
    parser.add_argument('--reuse-saved-parts',action='store_true',help='Revalidate governed copied CAD parts; do not reconstruct')
    parser.add_argument('--original-stripe-run',type=Path)
    parser.add_argument('--stripe-pose-run',type=Path)
    parser.add_argument('--exchange-format',choices=('step','parasolid'),default='step')
    parser.add_argument('--publish-cad-run',type=Path)
    parser.add_argument('--english-overview',type=Path)
    parser.add_argument('--overview-manifest',type=Path)
    parser.add_argument('--inspect-machining-holes',action='store_true')
    parser.add_argument('--omit-mounting-holes',action='store_true')
    parser.add_argument('--machining-hole-audit-run',type=Path)
    parser.add_argument('--electrical-step-cad-run',type=Path,help='Export sealed native CAD by voltage in the global frame')
    parser.add_argument('--individual-step-delivery-run',type=Path,help='Split all physical bodies and add a 47-product overview; reuse sealed native sample evidence')
    parser.add_argument('--connected-step-contacts',action='store_true',help='Unite only the reported contacting same-potential mirror/OA parts; retain ideal sheets')
    parser.add_argument('--frozen-mirror-pose',action='store_true',help='Apply the frozen convergence pose to sealed parallel mirror bodies; retain other exact geometry')
    args=parser.parse_args();g=json.loads(args.geometry.read_text(encoding='utf-8-sig'))
    if args.connected_step_contacts and not args.electrical_step_cad_run:
        raise ValueError('Connected STEP contact repair is an electrical STEP export option')
    if args.frozen_mirror_pose and (not args.electrical_step_cad_run or not args.individual_step_delivery_run or not args.connected_step_contacts):
        raise ValueError('Frozen mirror pose requires sealed individual CAD and connected contact scope')
    a=json.loads(args.authority.read_text(encoding='utf-8-sig'));m=json.loads(args.materialization.read_text(encoding='utf-8-sig'))
    if m['analyzer_electrode_voltages_v']!=a['analyzer_electrode_voltages_v']:raise ValueError('Actual full20 authority differs')
    if m['detector_box_mm']!=g['detector']['box']:raise ValueError('Actual detector pose differs')
    for key in ('mirror_electrodes','mirror_ground_shields','mirror_e_closures','mirror_slot','mirror_inner_shield_slot',
                'stripe_electrodes','stripe_slot','central_ground_electrodes','central_ground_slots',
                'prism_electrodes','prism_ground_shields'):
        if m['collision_geometry'][key]!=g[key]:raise ValueError('Actual assembly geometry differs: '+key)
    if args.electrical_step_cad_run:
        if args.publish_cad_run or args.reuse_saved_parts or args.original_stripe_run or args.omit_mounting_holes:
            raise ValueError('Electrical STEP consumes sealed CAD without rebuilding parts')
        frozen=dict(geometry=args.geometry,authority=args.authority,materialization=args.materialization)
        groups=(cad_semantics.electrical_step_groups(args.electrical_step_cad_run,frozen,frozen_mirror_pose=True)
                if args.frozen_mirror_pose else cad_semantics.electrical_step_groups(args.electrical_step_cad_run,frozen))
        if args.individual_step_delivery_run:groups=cad_semantics.individual_step_groups(groups,args.individual_step_delivery_run)
        if args.connected_step_contacts:
            if not args.individual_step_delivery_run:
                raise ValueError('Connected contact repair requires the sealed individual STEP source')
            if not args.frozen_mirror_pose and any('polygon_yz_mm' in item for item in g['mirror_electrodes']):
                raise ValueError('This contact repair must retain the supplied parallel-mirror geometry')
            groups=cad_semantics.connected_step_groups(groups,args.individual_step_delivery_run)
        if args.smoke:
            groups=[group for group in groups if group['name']==args.smoke_part]
            if len(groups)!=1:raise ValueError('Electrical STEP smoke requires one declared group name')
        if args.check_only:
            plan=dict(status='PASS',groups=[{k:v for k,v in x.items() if k not in ('rows','reuse_sealed_exchange')} for x in groups])
            if args.connected_step_contacts:plan['mirror_geometry']='frozen_converging_rigid_mirror_pose' if args.frozen_mirror_pose else 'frozen_parallel_axis_aligned__zero_tilt'
            if args.frozen_mirror_pose:plan['mirror_convergence_transform']=g['mirror_convergence_transform']
            print(json.dumps(plan));return 0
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
            if bool(args.english_overview)!=bool(args.overview_manifest):raise ValueError('Optional existing overview and manifest must be paired')
            if args.english_overview:
                publish_validated_delivery(args.electrical_step_cad_run,args.english_overview,args.output.parent,
                    dict(geometry=args.geometry,authority=args.authority,materialization=args.materialization),args.overview_manifest,check_only=True)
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
        print(json.dumps({k:v for k,v in result.items() if k!='electrical_groups'}));return 0
    step_publication=bool(args.publish_cad_run and (args.publish_cad_run/'mrtof_step_delivery.zip').is_file())
    if not step_publication and (bool(args.publish_cad_run)!=bool(args.english_overview) or bool(args.publish_cad_run)!=bool(args.overview_manifest)):
        raise ValueError('Publication source, Word overview and document manifest must be supplied together')
    if args.publish_cad_run:
        if step_publication:
            if args.english_overview or args.overview_manifest:raise ValueError('STEP-only publication does not consume a Word overview')
            result=publish_validated_step_delivery(args.publish_cad_run,args.output.parent,
                dict(geometry=args.geometry,authority=args.authority,materialization=args.materialization),check_only=args.check_only)
            print(json.dumps(result));return 0
        if args.smoke or args.reuse_saved_parts or args.original_stripe_run or args.stripe_pose_run:
            raise ValueError('Publication cannot create or revalidate CAD')
        result=publish_validated_delivery(args.publish_cad_run,args.english_overview,args.output.parent,
            dict(geometry=args.geometry,authority=args.authority,materialization=args.materialization),
            args.overview_manifest,check_only=args.check_only)
        print(json.dumps(result));return 0
    parts=mr_cad_parts.compile_parts(g,a)
    if bool(args.original_stripe_run)!=bool(args.stripe_pose_run):raise ValueError('Original native and pose evidence must be paired')
    if not args.smoke and not args.original_stripe_run:raise ValueError('Current complete delivery requires original native Stripe curves')
    if args.original_stripe_run:
        nr=args.original_stripe_run;pr=args.stripe_pose_run
        parts=cad_semantics.original_stripe_instances(parts,g,json.loads((nr/'inputs/curve_contract.json').read_text()),
            json.loads((nr/'results/native_geometry.json').read_text()),json.loads((pr/'results/native_geometry.json').read_text()),
            json.loads((pr/'inputs/child_pose.json').read_text(encoding='utf8')),json.loads((pr/'inputs/current_frame.json').read_text()))
    if args.smoke_part:
        if not args.smoke:raise ValueError('Named part validation requires smoke scope')
        parts=[p for p in parts if p['name']==args.smoke_part]
        if len(parts)!=1:raise ValueError('Smoke part must name one frozen physical/reference component')
    if args.inspect_machining_holes:
        if args.smoke or not args.original_stripe_run or not args.reuse_saved_parts and not args.check_only:
            raise ValueError('Machining inventory requires the five original owned native copies')
        parts=[p for p in parts if p['geometry_kind']=='original_native_solid']
        if len(parts)!=5:raise ValueError('Machining inventory requires exactly five audited physical instances')
    if args.omit_mounting_holes and (args.inspect_machining_holes or not args.original_stripe_run):
        raise ValueError('No-hole simulation variant requires original native evidence and modification scope')
    if args.omit_mounting_holes:
        for part in parts:
            if part['geometry_kind']=='original_native_solid':part['cad_variant']='simulation__circular_mounting_holes_omitted'
    machining_inventory=None
    if args.machining_hole_audit_run:
        if not args.omit_mounting_holes:raise ValueError('Machining audit reference requires no-hole variant')
        audit=json.loads((args.machining_hole_audit_run/'machining_hole_inventory.json').read_text())
        if audit.get('status')!='PASS' or audit.get('component_count')!=5:raise ValueError('Five original-hole reference instances required')
        machining_inventory={p['name']:p for p in audit['parts']}
    if args.check_only:
        print(json.dumps(dict(status='PASS',part_count=len(parts),names=[p['name'] for p in parts])));return 0
    result=resolved_geometry.export_parts(parts,args.output,smoke=args.smoke,reuse=args.reuse_saved_parts,exchange_format=args.exchange_format,
                        inspect_machining_holes=args.inspect_machining_holes,omit_holes=args.omit_mounting_holes,
                        machining_inventory=machining_inventory)
    if args.inspect_machining_holes:
        (args.output.parent/'machining_hole_inventory.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        print(json.dumps({k:v for k,v in result.items() if k!='parts'}));return 0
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
    print(json.dumps({k:v for k,v in result.items() if k!='parts'}));return 0

if __name__=='__main__':raise SystemExit(main())
