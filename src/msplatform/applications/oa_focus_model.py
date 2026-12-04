"""Resolve OA scientific inputs and validate their exact current native model projection."""
from __future__ import annotations

from pathlib import Path
from importlib.resources import files
from typing import Any,Mapping

from msplatform import assembly,components
from msplatform.components.orthogonal_accelerator.focus_design import (
    prepare_focus_geometry,focus_observation_planes,authenticated_focus_model_facts,
    design_focus,validate_focus_request,validate_focus_release,FocusDesignError,
)
from msplatform.adapters.simion.oa_focus_plan import compile_focus_plan
from msplatform.adapters.simion.oa_focus_model_projection import project_focus_grid
from msplatform.adapters.simion.prepared_model import RF_PHYSICS
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.inputs.oa_focus import capture_focus_author,capture_focus_design_inputs,capture_focus_campaign


def prepare_focus_plan(campaign, *, geometry_profile,mesh_mm_per_gu,campaign_path=None):
    prepared=prepare_focus_geometry(campaign,geometry_profile=geometry_profile,mesh_mm_per_gu=mesh_mm_per_gu)
    return compile_focus_plan(prepared,campaign_path=campaign_path)


def build_focus_model(campaign: Mapping[str,Any], *, component_contract: Mapping[str,Any],
                      campaign_record: Mapping[str,Any],contract_record: Mapping[str,Any],
                      geometry_profile: Mapping[str,Any],mesh_mm_per_gu: list[float],clock: Mapping[str,Any]):
    """Select physical component/drive before the technical compiler sees the prepared model."""
    campaign=dict(campaign);record=dict(campaign_record);contract_record=dict(contract_record)
    if component_contract['geometry_profiles'].get(campaign['geometry_profile_id'])!=dict(geometry_profile):
        raise ValueError('focus geometry profile differs from the selected component authority')
    plan=prepare_focus_plan(campaign,campaign_path=Path(record['path']),geometry_profile=geometry_profile,mesh_mm_per_gu=mesh_mm_per_gu)
    domain=plan['numerical_domain']
    offset=campaign['operating_point']['focus_plane_offset_from_exit_mm']
    planes=focus_observation_planes(campaign,domain)
    profile_id=campaign['geometry_profile_id']
    request=dict(provider_id='orthogonal_accelerator',geometry_profile_id=profile_id,
                 design=dict(requirements=plan['requirements'],geometry_profile=dict(geometry_profile)))
    part=components.resolve_component(request)
    if part.resolved_design['side_entry'] is not None:
        raise ValueError('closed focus geometry must not acquire a side entry')
    frame=planes['frame_id']
    composition=dict(schema_version=5,role='assembly_composition',assembly_definition_id='instrument_assembly',
        assembly_frame_id=frame,position_tolerance_mm=1e-9,angular_tolerance_rad=1e-12,
        instances=[dict(instance_id='oa',component_id='orthogonal_accelerator',transform=dict(schema_version=1,
            role='rigid_transform',from_frame_id=frame,to_frame_id=frame,
            rotation=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]],
            translation_mm=[0.,float(campaign['operating_point']['instance_center_y_mm']),0.]))],connections=[],containments=[])
    instrument=assembly.assemble(composition,{'oa':part})
    from msplatform.applications.capability_planning import compile_admitted_simion_geometry

    grid,numerics=project_focus_grid(plan)
    compiled=compile_admitted_simion_geometry(instrument,numerics=numerics)
    groups=compiled.frontend_geometry['electrode_bindings']['oa']
    ordered=['grounded_shield','repeller','intermediate_grid_1','exit_grid',
             *(f'ring_{index:04d}' for index in range(1,plan['layout']['ring_count']+1))]
    voltages=campaign['operating_point']['electrode_voltages_v']
    if set(groups)!=set(ordered) or len(voltages)!=len(ordered):
        raise ValueError('focus electrode roles or voltage count differ')
    drive=dict(groups={'oa':{name:dict(kind='static',voltage_v=voltage)
                             for name,voltage in zip(ordered,voltages,strict=True)}},clock=dict(clock))
    from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model

    model=compile_admitted_prepared_model(compiled,instrument.components_resolved,drive=drive,physics=RF_PHYSICS)
    observations=dict(schema_version=1,role='oa_focus_plane_authority',frame_id=frame,component_id='oa',
        exit_z_mm=0.,focus_z_mm=float(offset),direction='negative_z',campaign=record,
        campaign_content_sha256=canonical_json_sha256(campaign),
        component_contract=contract_record,
        geometry_profile_sha256=canonical_json_sha256(dict(geometry_profile)),
        geometry_profile=dict(geometry_profile),mesh_mm_per_gu=list(mesh_mm_per_gu),clock=dict(clock),
        focus_native_grid=grid,
        model_sha256=canonical_json_sha256(model.document))
    return dict(model=model,focus_plan=plan,observations=observations,campaign=record,
                component_requests={'oa':request},composition=composition,geometry_numerics=numerics,
                drive=drive,physics=dict(RF_PHYSICS),release_spec=campaign['release_spec'],
                field_identity='mirrored_surface_none_focus_model_not_yet_verified_controller')

def validate_focus_authority(authority: Mapping[str, Any], *, campaign: Mapping[str, Any],
                             component_contract: Mapping[str, Any], model_document: Mapping[str, Any]) -> dict[str, Any]:
    """Recompute the exact projection; caller holds and verifies both source records.

    A digest or a caller-authored authority alone is never authentication.
    """
    if not isinstance(authority,Mapping):
        raise ValueError('explicit focus authority is required')
    try:
        projected=build_focus_model(campaign,component_contract=component_contract,
            campaign_record=authority['campaign'],contract_record=authority['component_contract'],
            geometry_profile=authority['geometry_profile'],mesh_mm_per_gu=authority['mesh_mm_per_gu'],clock=authority['clock'])
    except (KeyError,TypeError) as error:
        raise ValueError('focus authority lacks its original projection inputs') from error
    if projected['observations']!=dict(authority) or projected['model'].document!=dict(model_document):
        raise ValueError('focus authority or actual compiled model differs from frozen author')
    return projected['observations']

def focus_model_facts(authority: Mapping[str, Any], *, campaign: Mapping[str, Any],
                      component_contract: Mapping[str, Any], model_document: Mapping[str, Any]) -> dict[str, Any]:
    """Project authenticated model/author facts without a PA receipt or new birth.

    The caller must hold the original author and component-contract file guards.
    The returned release spec is the original author, never a terminal state.
    """
    validate_focus_authority(authority,campaign=campaign,component_contract=component_contract,
                             model_document=model_document)
    projected=build_focus_model(campaign,component_contract=component_contract,
        campaign_record=authority['campaign'],contract_record=authority['component_contract'],
        geometry_profile=authority['geometry_profile'],mesh_mm_per_gu=authority['mesh_mm_per_gu'],
        clock=authority['clock'])
    return authenticated_focus_model_facts(campaign,authority['geometry_profile'],model_document,
        campaign_record=authority['campaign'],model_sha256=authority['model_sha256'],
        composition=projected['composition'],clock=authority['clock'])



def _component_contract_path():
    return Path(str(files('msplatform.components.orthogonal_accelerator').joinpath('component_contract.json'))).resolve(strict=True)


def prepare_focus_design(request_path: Path,release_path: Path):
    with capture_focus_design_inputs(request_path,release_path,_component_contract_path()) as captured:
        request=validate_focus_request(captured['request'])
        release=validate_focus_release(captured['release'])
        try:profile=captured['component_contract']['geometry_profiles'][request['geometry_profile_id']]
        except (KeyError,TypeError) as error:raise FocusDesignError('OA focus geometry profile is unavailable') from error
        result=design_focus(request,release,geometry_profile=profile)
        plan=prepare_focus_plan(result['campaign'],geometry_profile=profile,mesh_mm_per_gu=result['mesh_mm_per_gu'])
        return dict(result,request_sha256=captured['request_record']['sha256'].lower(),
            release_spec_sha256=captured['release_record']['sha256'].lower(),
            source_records=[captured['request_record'],captured['release_record'],captured['component_contract_record']],pa_plan=plan)


def derive_focus_pa(campaign_path: Path, *, geometry_profile,mesh_mm_per_gu):
    with capture_focus_campaign(campaign_path) as captured:
        return prepare_focus_plan(captured['campaign'],campaign_path=Path(captured['campaign_record']['path']),
            geometry_profile=geometry_profile,mesh_mm_per_gu=mesh_mm_per_gu)


def project_focus_model(campaign_path: Path, *, geometry_profile: Mapping[str,Any],mesh_mm_per_gu: list[float],clock: Mapping[str,Any]):
    with capture_focus_author(campaign_path,_component_contract_path()) as captured:
        return build_focus_model(captured['campaign'],component_contract=captured['component_contract'],
            campaign_record=captured['campaign_record'],contract_record=captured['component_contract_record'],
            geometry_profile=geometry_profile,mesh_mm_per_gu=mesh_mm_per_gu,clock=clock)
