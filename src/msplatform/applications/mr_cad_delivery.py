"""Admit actual MR field/assembly sources and deliver their SolidWorks CAD."""

from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
from typing import Any, Mapping, TYPE_CHECKING

from msplatform.execution import stage_sources
from msplatform.execution.stage_sources import (
    guard_source_file,
    declare_stage_payload,
    guard_terminal_source,
    guard_source_output,
    guard_source_output_path,
)
from msplatform.execution.context import ExecutionContext
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.execution.inputs import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests, store_manifest_asset
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

if TYPE_CHECKING:
    from msplatform.inputs.mr_operations import ManagedMrCadRequest


def _cad_commitment(arguments: Mapping[str, Any]) -> int:
    if not arguments.get("PublishCadRunPath"):
        return 536870912
    publish = Path(arguments["PublishCadRunPath"]).resolve(strict=True)
    zip_path = publish / (
        "mrtof_step_delivery.zip" if (publish / "mrtof_step_delivery.zip").is_file() else "mrtof_cad_delivery.zip"
    )
    return 2 * zip_path.resolve(strict=True).stat().st_size + 16777216


def _guard_cad_sources(stack: ExitStack, arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = []
    successful = (
        "FieldRunPath",
        "AssemblyRunPath",
        "OriginalStripeRunPath",
        "StripePoseRunPath",
        "MachiningHoleAuditRunPath",
        "PublishCadRunPath",
        "ElectricalStepCadRunPath",
        "IndividualStepDeliveryRunPath",
    )
    for name in successful:
        if not arguments.get(name):
            continue
        manifest = Path(arguments[name]) / "run_manifest.json"
        guard_terminal_source(stack, manifest)
        records.append(file_record(manifest, "required_evidence"))
    if arguments.get("ReuseCadRunPath"):
        manifest = Path(arguments["ReuseCadRunPath"]) / "run_manifest.json"
        guard_terminal_source(stack, manifest, allowed_statuses=("success", "failed"))
        records.append(file_record(manifest, "required_evidence"))
    field = Path(arguments["FieldRunPath"]) / "run_manifest.json"
    assembly = Path(arguments["AssemblyRunPath"]) / "run_manifest.json"
    records.append(guard_source_output(stack, field, "inputs/resolved_geometry.json"))
    records.append(guard_source_output(stack, field, "inputs/frozen_input.json"))
    records.append(guard_source_output(stack, assembly, "results/two_prism_trial_materialization.json"))
    if arguments.get("OriginalStripeRunPath"):
        original = Path(arguments["OriginalStripeRunPath"]) / "run_manifest.json"
        pose = Path(arguments["StripePoseRunPath"]) / "run_manifest.json"
        for manifest, relative in (
            (original, "inputs/curve_contract.json"),
            (original, "results/native_geometry.json"),
            (pose, "results/native_geometry.json"),
            (pose, "inputs/child_pose.json"),
            (pose, "inputs/current_frame.json"),
        ):
            records.append(guard_source_output(stack, manifest, relative))
    if arguments.get("MachiningHoleAuditRunPath"):
        audit = Path(arguments["MachiningHoleAuditRunPath"]) / "run_manifest.json"
        records.append(guard_source_output(stack, audit, "machining_hole_inventory.json"))
        records.append(guard_source_output(stack, audit, "inputs/resolved_geometry.json"))
    if arguments.get("PublishCadRunPath"):
        publish = Path(arguments["PublishCadRunPath"])
        manifest = publish / "run_manifest.json"
        records.append(guard_source_output(stack, manifest, "cad_validation.json"))
        zip_path = publish / (
            "mrtof_step_delivery.zip" if (publish / "mrtof_step_delivery.zip").is_file() else "mrtof_cad_delivery.zip"
        )
        records.append(guard_source_output_path(stack, manifest, zip_path))
    if arguments.get("ElectricalStepCadRunPath"):
        electrical = Path(arguments["ElectricalStepCadRunPath"]) / "run_manifest.json"
        records.append(guard_source_output(stack, electrical, "cad_parts_plan.json"))
    for name in ("EnglishOverviewPath", "OverviewManifestPath"):
        if arguments.get(name):
            records.append(guard_source_file(stack, Path(arguments[name])))
    return records


def _check_cad(context, *, artifact_store, run_id, arguments):
    physical=_native_physical_inputs(arguments)
    facts=_admit_native_members(arguments,physical)
    print(json.dumps(dict(status='PASS',part_count=len(facts['parts'] or facts['groups']))))
    print('MRTOF_CAD_CHECK_ONLY=PASS')
    return dict(status='success',role='mr_cad_check_only',run_id=run_id,
        store_run_created=False,marker='MRTOF_CAD_CHECK_ONLY=PASS')


def deliver_mr_cad(
    request: ManagedMrCadRequest,
    *,
    context: ExecutionContext,
    artifact_store: ArtifactStore,
    run_id: str | None = None,
    committed_new_bytes: int | None = None,
) -> dict[str, Any]:
    if not run_id:
        raise ValueError("Managed MR CAD requires an explicit run_id")
    if not request.check_only and not request.approved:
        raise ValueError("Actual CAD export or publication requires approved=True")
    if request.exchange_format not in {"step", "parasolid"}:
        raise ValueError("CAD exchange_format must be step or parasolid")
    arguments = dict(
        FieldRunPath=str(Path(request.field_run).resolve(strict=True)),
        AssemblyRunPath=str(Path(request.assembly_run).resolve(strict=True)),
        ExchangeFormat=request.exchange_format,
    )
    for native, attribute in (
        ("CheckOnly", "check_only"),
        ("Smoke", "smoke"),
        ("Approved", "approved"),
        ("InspectMachiningHoles", "inspect_machining_holes"),
        ("OmitMountingHoles", "omit_mounting_holes"),
        ("ConnectedStepContacts", "connected_step_contacts"),
        ("FrozenMirrorPose", "frozen_mirror_pose"),
    ):
        value = getattr(request, attribute)
        if type(value) is not bool:
            raise ValueError(attribute + " must be boolean")
        arguments[native] = value
    for native, attribute in (
        ("SmokePart", "smoke_part"),
        ("ReuseCadRunPath", "reuse_cad_run"),
        ("OriginalStripeRunPath", "original_stripe_run"),
        ("StripePoseRunPath", "stripe_pose_run"),
        ("EnglishOverviewPath", "english_overview"),
        ("OverviewManifestPath", "overview_manifest"),
        ("MachiningHoleAuditRunPath", "machining_hole_audit_run"),
        ("ElectricalStepCadRunPath", "electrical_step_cad_run"),
        ("IndividualStepDeliveryRunPath", "individual_step_delivery_run"),
    ):
        value = getattr(request, attribute)
        arguments[native] = (
            (str(value) if attribute == "smoke_part" else str(Path(value).resolve(strict=True)))
            if value is not None
            else ""
        )
    if request.publish_cad_run is not None:
        arguments["PublishCadRunPath"] = str(Path(request.publish_cad_run).resolve(strict=True))
    with ExitStack() as guards:
        records = _guard_cad_sources(guards, arguments)
        if request.publish_cad_run is not None:
            return _deliver_existing_cad(request, context=context, artifact_store=artifact_store, run_id=run_id,
                arguments=arguments, records=records, guards=guards, committed_new_bytes=committed_new_bytes)
        if request.check_only:
            return _check_cad(context, artifact_store=artifact_store, run_id=run_id, arguments=arguments)
        committed = _cad_commitment(arguments)
        if committed_new_bytes is not None and committed_new_bytes != committed:
            raise ValueError("CAD reservation is derived from its export/publication scope")
        return _deliver_native_cad(context,artifact_store=artifact_store,run_id=run_id,
            arguments=arguments,records=records,guards=guards,committed=committed)



def _publication_inputs(arguments):
    """Select the same frozen physical facts and existing two delivery formats."""
    from msplatform.assembly.models.mr_cad import require_mr_cad_physical_inputs

    incompatible=("Smoke","SmokePart","ReuseCadRunPath","OriginalStripeRunPath","StripePoseRunPath",
        "InspectMachiningHoles","OmitMountingHoles","MachiningHoleAuditRunPath","ElectricalStepCadRunPath",
        "IndividualStepDeliveryRunPath","ConnectedStepContacts","FrozenMirrorPose")
    if any(arguments.get(name) for name in incompatible):
        raise ValueError("Publication cannot create or revalidate CAD")
    field,assembly=Path(arguments["FieldRunPath"]),Path(arguments["AssemblyRunPath"])
    for root in (field,assembly):
        manifest=json.loads((root/"run_manifest.json").read_text(encoding="utf-8-sig"))
        if manifest.get("status")!="success" or manifest.get("project")!="multi_reflection_tof":
            raise ValueError("CAD requires sealed successful project sources.")
    physical=dict(geometry=field/"inputs/resolved_geometry.json",authority=field/"inputs/frozen_input.json",
                  materialization=assembly/"results/two_prism_trial_materialization.json")
    require_mr_cad_physical_inputs(*(json.loads(physical[key].read_text(encoding="utf-8-sig"))
        for key in ("geometry","authority","materialization")))
    source=Path(arguments["PublishCadRunPath"])
    step=(source/"mrtof_step_delivery.zip").is_file()
    overview=arguments.get("EnglishOverviewPath");overview_manifest=arguments.get("OverviewManifestPath")
    if step:
        if overview or overview_manifest:
            raise ValueError("STEP-only publication does not consume a Word overview")
    elif not overview or not overview_manifest:
        raise ValueError("Publication requires an accepted Word overview and its source manifest")
    return source,physical,step


def _hold_publication_payloads(guards, source, step):
    """Hold only files the existing result reader actually consumes, with original hashes."""
    validation_path=source/"cad_validation.json"
    records=[guard_source_output_path(guards,source/"run_manifest.json",validation_path)]
    validation=json.loads(validation_path.read_text(encoding="utf-8-sig"))
    archive=source/("mrtof_step_delivery.zip" if step else "mrtof_cad_delivery.zip")
    paths=[archive]
    if step:
        paths += [source/"cad_api_state.json",*(Path(group["assembly_exchange"]) for group in validation.get("electrical_groups",[]))]
        paths += [source/name for name in ("README.md","electrode_groups.csv","step_geometry_validation.csv","component_step_mapping.csv")]
        # Original capacity-finalization failure summaries are deliberately read as their actual bytes,
        # not relabelled with an earlier success-summary hash.
        records.append(guard_source_file(guards,source/"summary.json"))
    for path in dict.fromkeys(paths):
        records.append(guard_source_output_path(guards,source/"run_manifest.json",path))
    return records


def _copy_cad_input(session, name, source, relative):
    target=session.declare_file(session.artifact_run_dir/relative,"required_evidence")
    target.parent.mkdir(parents=True,exist_ok=True)
    freeze_file(Path(source),target,retention_role="required_evidence")
    session.add_input(name,file_record(target,"required_evidence"))
    return target


def _publish_existing_cad(session, *, arguments, guards):
    from msplatform.results.mr_cad_delivery import publish_validated_step_delivery, publish_validated_delivery

    source,physical,step=_publication_inputs(arguments)
    _hold_publication_payloads(guards,source,step)
    frozen={key:_copy_cad_input(session,key,path,"inputs/"+filename) for key,path,filename in (
        ("geometry",physical["geometry"],"resolved_geometry.json"),
        ("authority",physical["authority"],"frozen_input.json"),
        ("materialization",physical["materialization"],"assembly_materialization.json"))}
    for key,path,filename in (
        ("field_manifest",Path(arguments["FieldRunPath"])/"run_manifest.json","field_manifest.json"),
        ("assembly_manifest",Path(arguments["AssemblyRunPath"])/"run_manifest.json","assembly_manifest.json"),
        ("published_cad_manifest",source/"run_manifest.json","published_cad_manifest.json")):
        _copy_cad_input(session,key,path,"inputs/"+filename)
    if step:
        receipt=publish_validated_step_delivery(source,session.artifact_run_dir,frozen)
    else:
        overview=Path(arguments["EnglishOverviewPath"])
        session.add_input("english_overview",file_record(overview,"required_evidence"))
        document=_copy_cad_input(session,"overview_source_manifest",Path(arguments["OverviewManifestPath"]),"inputs/overview_source_manifest.json")
        receipt=publish_validated_delivery(source,overview,session.artifact_run_dir,frozen,document)
    summary=dict(status="success",part_count=receipt["part_count"],assembly_count=receipt["assembly_count"],
        qualification=receipt["qualification"],commercial_cad_performed=False,source_run_id=receipt["source_run_id"],
        zip_member_count=receipt["zip_member_count"],delivery_publication="delivery_publication.json")
    summary_path=session.declare_file(session.artifact_run_dir/"summary.json","required_evidence")
    write_json_atomic(summary_path,summary)
    config=json.loads(session.run_config.read_text(encoding="utf-8-sig"))
    config["parameters"]=dict(cad_scope="documented_validated_delivery_publication",publication_only=True,
        published_cad_run=str(source),project_units="mm",manufacturing_qualified=False,
        committed_new_bytes=_cad_commitment(arguments),exchange_format="step" if step else
        json.loads((source/"cad_validation.json").read_text(encoding="utf-8-sig"))["exchange_format"])
    write_json_atomic(session.run_config,config)
    return dict(status="success",summary=summary,output_paths=declare_stage_payload(session),required_output_paths=[summary_path],
        retention_preserve_paths=[],manifest_extra_fields={})


def _deliver_existing_cad(request, *, context, artifact_store, run_id, arguments, records, guards, committed_new_bytes):
    from msplatform.assembly.models import mr_cad as physical_contract
    from msplatform.results import mr_cad_delivery as product
    from msplatform.contracts import mr_cad_delivery as member_contract

    store_sources=[record for record in records if Path(record["path"]).name=="run_manifest.json"
                   and store_manifest_asset(artifact_store,Path(record["path"])) is not None]
    if store_sources:
        guards.enter_context(guard_store_manifests(artifact_store,store_sources))
    code_records=[guard_source_file(guards,Path(module.__file__)) for module in (physical_contract,product,member_contract,stage_sources)]
    owner_record=guard_source_file(guards,Path(__file__))
    if request.check_only:
        source,physical,step=_publication_inputs(arguments)
        _hold_publication_payloads(guards,source,step)
        if step:product.publish_validated_step_delivery(source,Path(arguments["FieldRunPath"]),physical,check_only=True)
        else:product.publish_validated_delivery(source,Path(arguments["EnglishOverviewPath"]),Path(arguments["FieldRunPath"]),
            physical,Path(arguments["OverviewManifestPath"]),check_only=True)
        print("MRTOF_CAD_CHECK_ONLY=PASS")
        return dict(status="success",role="mr_cad_check_only",run_id=run_id,store_run_created=False,marker="MRTOF_CAD_CHECK_ONLY=PASS")
    stage,policy=read_stage_policy(context,"mr_resolved_cad_export")
    committed=_cad_commitment(arguments)
    if committed_new_bytes is not None and committed_new_bytes!=committed:
        raise ValueError("CAD reservation is derived from its export/publication scope")
    if committed>stage["limits"]["transient_run_directory_bytes"]:
        raise ValueError("MR calculation reservation exceeds its selected stage budget")
    return run_managed_stage(context,artifact_store=artifact_store,
        descriptor=dict(project="multi_reflection_tof",mode="validated_engineering_cad_publication",software=["Python 3.11"]),
        run_id=run_id,payload=dict(parameters=dict(arguments)),committed_new_bytes=committed,
        commitment_inputs=[policy,owner_record,*code_records,*records],retention=stage["artifact_retention"],
        expected_operation_ids=(),operation_dependencies={},action=partial(_publish_existing_cad,arguments=arguments,guards=guards),
        action_record=owner_record,completion_api=no_particle_batch_completion_api,use_short_execution_path=True)


def _admit_native_members(arguments, physical):
    """Select physical CAD members with the existing MR science, before native launch."""
    from types import SimpleNamespace
    from msplatform.components.multi_reflection_tof import cad_parts as mr_cad_parts, cad_semantics

    mapping=dict(smoke='Smoke',smoke_part='SmokePart',reuse_saved_parts='ReuseCadRunPath',
        original_stripe_run='OriginalStripeRunPath',stripe_pose_run='StripePoseRunPath',
        exchange_format='ExchangeFormat',english_overview='EnglishOverviewPath',overview_manifest='OverviewManifestPath',
        inspect_machining_holes='InspectMachiningHoles',omit_mounting_holes='OmitMountingHoles',
        machining_hole_audit_run='MachiningHoleAuditRunPath',electrical_step_cad_run='ElectricalStepCadRunPath',
        individual_step_delivery_run='IndividualStepDeliveryRunPath',connected_step_contacts='ConnectedStepContacts',
        frozen_mirror_pose='FrozenMirrorPose',check_only='CheckOnly')
    options={name:arguments.get(key) for name,key in mapping.items()}
    options['reuse_saved_parts']=bool(options['reuse_saved_parts'])
    args=SimpleNamespace(**options)
    for name in ('original_stripe_run','stripe_pose_run','english_overview','overview_manifest','machining_hole_audit_run',
                 'electrical_step_cad_run','individual_step_delivery_run'):
        value=getattr(args,name)
        setattr(args,name,Path(value) if value else None)
        options[name]=str(value) if value else None
    g,a,m=(json.loads(physical[key].read_text(encoding='utf-8-sig')) for key in ('geometry','authority','materialization'))
    if args.connected_step_contacts and not args.electrical_step_cad_run:
        raise ValueError('Connected STEP contact repair is an electrical STEP export option')
    if args.frozen_mirror_pose and (not args.electrical_step_cad_run or not args.individual_step_delivery_run or not args.connected_step_contacts):
        raise ValueError('Frozen mirror pose requires sealed individual CAD and connected contact scope')
    from msplatform.assembly.models.mr_cad import require_mr_cad_physical_inputs
    require_mr_cad_physical_inputs(g,a,m)
    if args.electrical_step_cad_run:
        if args.reuse_saved_parts or args.original_stripe_run or args.omit_mounting_holes:
            raise ValueError('Electrical STEP consumes sealed CAD without rebuilding parts')
        frozen=dict(physical)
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
        if bool(args.english_overview)!=bool(args.overview_manifest):raise ValueError('Optional existing overview and manifest must be paired')
        if args.english_overview:
            from msplatform.results.mr_cad_delivery import publish_validated_delivery
            publish_validated_delivery(args.electrical_step_cad_run,args.english_overview,Path('.'),physical,
                args.overview_manifest,check_only=True)
        return dict(geometry=g,authority=a,parts=None,groups=groups,machining_inventory=None,options=options)
    if args.english_overview or args.overview_manifest:
        raise ValueError('Word overview inputs require electrical STEP scope')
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
    return dict(geometry=g,authority=a,parts=parts,groups=None,machining_inventory=machining_inventory,options=options)


_CURVE_NAMES=('s1_electrode_11','s1_electrode_12','s2_electrode_13','s2_electrode_14','central_ion_foil_ground')


def _native_physical_inputs(arguments):
    """Keep the former field/assembly and saved-CAD joins at application admission."""
    from msplatform.io.file_identity import file_sha256
    field,assembly=Path(arguments['FieldRunPath']),Path(arguments['AssemblyRunPath'])
    for run in (field,assembly):
        manifest=json.loads((run/'run_manifest.json').read_text(encoding='utf-8-sig'))
        if manifest.get('status')!='success' or manifest.get('project')!='multi_reflection_tof':
            raise ValueError('CAD requires sealed successful project sources.')
    physical=dict(geometry=field/'inputs/resolved_geometry.json',authority=field/'inputs/frozen_input.json',
        materialization=assembly/'results/two_prism_trial_materialization.json')
    def same(run):
        for key,name in (('geometry','resolved_geometry.json'),('authority','frozen_input.json'),
                         ('materialization','assembly_materialization.json')):
            if file_sha256(run/'inputs'/name)!=file_sha256(physical[key]):
                raise ValueError('Saved CAD frozen physical inputs differ.')
    original=arguments.get('OriginalStripeRunPath');pose=arguments.get('StripePoseRunPath')
    reuse=arguments.get('ReuseCadRunPath');electrical=arguments.get('ElectricalStepCadRunPath')
    individual=arguments.get('IndividualStepDeliveryRunPath');audit=arguments.get('MachiningHoleAuditRunPath')
    if bool(original)!=bool(pose):raise ValueError('Original native and pose runs must be paired.')
    for source,label in ((original,'Original CAD'),(pose,'Original CAD'),(audit,'Original-hole reference'),(reuse,'Reuse')):
        if not source:continue
        manifest=json.loads((Path(source)/'run_manifest.json').read_text(encoding='utf-8-sig'))
        statuses=('success','failed') if label=='Reuse' else ('success',)
        if manifest.get('project')!='multi_reflection_tof' or manifest.get('status') not in statuses:
            raise ValueError(label+' requires a terminal governed MR CAD source.')
    if original:
        if file_sha256(Path(original)/'inputs/resolved_geometry.json')!=file_sha256(physical['geometry']):
            raise ValueError('Original native audit physical geometry differs.')
        if not reuse:raise ValueError('Original Stripe route must reuse the other saved current components.')
    if audit:
        if not arguments['OmitMountingHoles']:raise ValueError('Machining audit reference requires no-hole variant.')
        if file_sha256(Path(audit)/'inputs/resolved_geometry.json')!=file_sha256(physical['geometry']):
            raise ValueError('Original-hole audit frozen geometry differs.')
    if individual:
        if not electrical or arguments['Smoke'] and not arguments['ConnectedStepContacts']:
            raise ValueError('Individual STEP requires a sealed electrical source and complete scope.')
        if not arguments['FrozenMirrorPose']:same(Path(individual))
    if arguments['ConnectedStepContacts'] and not individual:
        raise ValueError('Connected STEP contact repair requires the sealed individual delivery source.')
    if arguments['FrozenMirrorPose'] and not (arguments['ConnectedStepContacts'] and electrical and individual):
        raise ValueError('FrozenMirrorPose requires sealed individual CAD with connected contact scope.')
    if electrical:
        if reuse or original or arguments['InspectMachiningHoles'] or arguments['OmitMountingHoles']:
            raise ValueError('Electrical STEP only consumes sealed CAD.')
        arguments['ExchangeFormat']='step'
    if reuse:
        if arguments['Smoke'] and (not original or arguments['SmokePart'] not in _CURVE_NAMES):
            raise ValueError('Saved-parts smoke is limited to one declared original Stripe part.')
        same(Path(reuse))
        native=list((Path(reuse)/'cad').glob('*.SLDPRT'))
        if not native:raise ValueError('No saved native parts to revalidate.')
        if arguments['ExchangeFormat']=='step' and any(not part.with_suffix('.step').is_file() for part in native):
            raise ValueError('Saved part STEP is missing.')
    if bool(arguments.get('EnglishOverviewPath'))!=bool(arguments.get('OverviewManifestPath')):
        raise ValueError('English overview and its manifest must be paired.')
    return physical


def _copy_native_reuse(session, arguments, guards):
    """Copy only the existing declared native reuse members into this owned run."""
    from msplatform.io.manifest_records import verify_record
    copied_paths=[]
    def copied(source,name):
        source=Path(source);record=guard_source_file(guards,source)
        target=session.declare_file(session.artifact_run_dir/'cad'/name,'solver_native_binary')
        target.parent.mkdir(parents=True,exist_ok=True)
        freeze_file(source,target,retention_role='solver_native_binary')
        session.add_input('reused_'+name,record)
        copied_paths.append(str(target))
    reuse=arguments.get('ReuseCadRunPath');original=arguments.get('OriginalStripeRunPath')
    if reuse:
        for part in sorted((Path(reuse)/'cad').glob('*.SLDPRT')):
            if arguments['Smoke'] or arguments['InspectMachiningHoles'] or original and part.stem in _CURVE_NAMES:continue
            for suffix in (('.SLDPRT','.step') if arguments['ExchangeFormat']=='step' else ('.SLDPRT',)):
                source=part.with_suffix(suffix)
                guard_source_output_path(guards,Path(reuse)/'run_manifest.json',source)
                copied(source,source.name)
    if original:
        audit=json.loads((Path(original)/'results/native_geometry.json').read_text(encoding='utf-8-sig'))
        reused=json.loads((Path(reuse)/'run_config.json').read_text(encoding='utf-8-sig')) if reuse else None
        for number,name in zip((1,1,3,3,2),_CURVE_NAMES,strict=True):
            if arguments['Smoke'] and name!=arguments['SmokePart']:continue
            docs=[doc for doc in audit['documents'] if Path(doc['name']).name.endswith('ion foil '+str(number)+'.SLDPRT')]
            if len(docs)!=1:raise ValueError('Original native source mapping is not unique.')
            source=Path(docs[0]['path'])
            if arguments.get('MachiningHoleAuditRunPath') and reused and reused['parameters'].get('omit_circular_mounting_holes'):
                source=Path(reuse)/'cad'/(name+'.SLDPRT')
                guard_source_output_path(guards,Path(reuse)/'run_manifest.json',source)
            else:
                identity=json.loads((Path(arguments['FieldRunPath'])/'inputs/resolved_geometry.json').read_text())['cad_body_topology_identity']['source_native_sha256']['ion_foil_'+str(number)]
                verify_record('original native CAD',dict(file_record(source,'solver_native_binary'),sha256=identity))
            copied(source,name+'.SLDPRT')
    return copied_paths


def _native_code_paths():
    from msplatform.adapters.solidworks import mr_delivery, resolved_geometry
    from msplatform.applications import mr_cad_worker
    from msplatform.components.multi_reflection_tof import cad_parts
    from msplatform.assembly.models import mr_cad
    from msplatform.results import mr_cad_delivery
    from msplatform.contracts import mr_cad_delivery as member_contract
    return dict(application=Path(__file__),worker=Path(mr_cad_worker.__file__),
        broker=Path(mr_cad_worker.__file__).parent/'resources/mr_cad_worker.ps1',delivery=Path(mr_delivery.__file__),
        source_guard=Path(stage_sources.__file__),
        physical=Path(mr_cad.__file__),product=Path(mr_cad_delivery.__file__),parts=Path(cad_parts.__file__),
        members=Path(member_contract.__file__),
        **resolved_geometry.source_paths())


def _execute_native_cad(session, *, arguments, records, guards, limits):
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    from msplatform.io.manifest_records import verify_record
    physical=_native_physical_inputs(arguments)
    facts=_admit_native_members(arguments,physical)
    for key,name in (('geometry','resolved_geometry.json'),('authority','frozen_input.json'),('materialization','assembly_materialization.json')):
        _copy_cad_input(session,key,physical[key],'inputs/'+name)
    for name,value in arguments.items():
        if name.endswith('RunPath') and value:
            _copy_cad_input(session,name,Path(value)/'run_manifest.json','inputs/'+name+'.json')
    reused_paths=_copy_native_reuse(session,arguments,guards)
    code=[]
    for name,path in _native_code_paths().items():
        record=guard_source_file(guards,path)
        snapshot=_copy_cad_input(session,'code_'+name,path,'inputs/code/'+name+path.suffix)
        code.append(dict(name=name,source=record,snapshot=file_record(snapshot,'required_evidence')))
    request=session.declare_file(session.artifact_run_dir/'inputs/cad_native_request.json','required_evidence')
    scope=current_native_artifact_scope()
    document=dict(schema_version=1,role='mr_cad_native_request',run_id=session.run_id,
        run_directory=str(session.artifact_run_dir),store_root=str(session.artifact_root),store_run_id=scope['run_id'],
        operation_id='resolved_cad_export',facts=facts,code=code)
    write_json_atomic(request,document)
    session.add_input('cad_native_request',file_record(request,'required_evidence'))
    native_inputs=[*records,file_record(request,'required_evidence'),*[row['source'] for row in code],
                   *[row['snapshot'] for row in code]]
    config=json.loads(session.run_config.read_text(encoding='utf-8-sig'))
    config['parameters']=dict(cad_scope='global_coordinate_electrical_step' if facts['groups'] is not None else
        'read_only_original_machining_feature_inventory' if arguments['InspectMachiningHoles'] else
        'single_named_part_smoke' if arguments['Smoke'] else 'complete_physical_assembly',
        project_units='mm',manufacturing_qualified=False,committed_new_bytes=536870912,
        smoke_part=arguments['SmokePart'],omit_circular_mounting_holes=arguments['OmitMountingHoles'],
        machining_hole_audit_run=arguments['MachiningHoleAuditRunPath'],revalidate_saved_parts=bool(arguments['ReuseCadRunPath']),
        reused_part_copy_paths=reused_paths,original_stripe_native_reuse=bool(arguments['OriginalStripeRunPath']),
        electrical_step_cad_run=arguments['ElectricalStepCadRunPath'],individual_step_delivery_run=arguments['IndividualStepDeliveryRunPath'],
        connected_step_contacts=arguments['ConnectedStepContacts'],frozen_mirror_pose=arguments['FrozenMirrorPose'],
        step_exchange_tolerance_mm=0.005 if facts['groups'] is not None else None,
        step_exchange_user_approved_date='2026-10-13' if facts['groups'] is not None else None,
        step_volume_deviations_reported_separately=facts['groups'] is not None,
        original_stripe_run=arguments['OriginalStripeRunPath'],stripe_pose_run=arguments['StripePoseRunPath'],
        exchange_format=arguments['ExchangeFormat'],curve_representation='published_original_native_bspline_and_features'
            if facts['groups'] is not None else 'original_native_bspline_and_features' if arguments['OriginalStripeRunPath']
            else 'frozen_resolved_polyline',cad_implementation_sources=code)
    config['parameters']['cad_native_request']=file_record(request,'required_evidence')
    write_json_atomic(session.run_config,config)
    native_inputs.append(file_record(session.run_config,'required_evidence'))
    failure=None
    try:
        session.run_process('resolved_cad_export',executable=session.context.powershell_executable,
            arguments=['-NoProfile','-NonInteractive','-File',str(_native_code_paths()['broker']),'-RequestPath',str(request)],
            role='GATE',stage='cad_export',limits=limits,immutable_input_records=native_inputs)
    except BaseException as error:
        failure=error
        for stream in ('stdout','stderr'):
            log=session.artifact_run_dir/('logs/operation_0001.'+stream+'.log')
            if log.is_file():error.add_note('CAD worker '+stream+': '+log.read_text(encoding='utf-8',errors='replace')[-4000:])
        try:error.failure_output_paths=declare_stage_payload(session)
        except BaseException as secondary:error.add_note('CAD failure evidence: '+str(secondary))
        raise
    finally:
        try:
            for row in code:
                verify_record('selected CAD implementation after execution',row['source'])
                verify_record('frozen CAD implementation after execution',row['snapshot'])
        except BaseException as secondary:
            if failure is None:raise
            failure.add_note('CAD source audit: '+str(secondary))
    summary=json.loads((session.artifact_run_dir/'summary.json').read_text(encoding='utf-8-sig'))
    return dict(status='success',summary=summary,output_paths=declare_stage_payload(session),
        required_output_paths=[session.artifact_run_dir/'summary.json'],retention_preserve_paths=[],manifest_extra_fields={})


def _deliver_native_cad(context, *, artifact_store, run_id, arguments, records, guards, committed):
    stage,policy=read_stage_policy(context,'mr_resolved_cad_export')
    if type(committed) is not int or committed<=0 or committed>stage['limits']['transient_run_directory_bytes']:
        raise ValueError('MR calculation reservation exceeds its selected stage budget')
    store_sources=[record for record in records if Path(record['path']).name=='run_manifest.json'
        and store_manifest_asset(artifact_store,Path(record['path'])) is not None]
    if store_sources:guards.enter_context(guard_store_manifests(artifact_store,store_sources))
    codes=[guard_source_file(guards,path) for path in _native_code_paths().values()]
    owner_record=guard_source_file(guards,Path(__file__))
    return run_managed_stage(context,artifact_store=artifact_store,
        descriptor=dict(project='multi_reflection_tof',mode='original_stripe_machining_feature_inventory' if
            arguments['InspectMachiningHoles'] else 'resolved_engineering_cad_export',software=['SolidWorks 2022']),
        run_id=run_id,payload=dict(parameters=dict(arguments)),committed_new_bytes=committed,
        commitment_inputs=[policy,*codes,*records],retention=stage['artifact_retention'],
        expected_operation_ids=('resolved_cad_export',),operation_dependencies={},
        action=partial(_execute_native_cad,arguments=arguments,records=records,guards=guards,limits=stage['limits']),
        action_record=owner_record,completion_api=no_particle_batch_completion_api,use_short_execution_path=True)
