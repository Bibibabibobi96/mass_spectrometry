"""Validate and publish sealed MR CAD delivery bytes without a CAD application.

The delivery whitelist and recorded exchange qualification belong to this product;
geometry generation and commercial cold-read remain with their existing owners.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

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
