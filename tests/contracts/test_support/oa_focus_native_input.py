"""Direct native trace inputs from one actual OA campaign; software fixtures only."""
import hashlib
import json
from pathlib import Path

from msplatform.applications.oa_focus_model import project_focus_model

ROOT=Path(__file__).resolve().parents[3]
COMPONENT=ROOT/'src/msplatform/components/orthogonal_accelerator'


def make_focus_native_input(root: Path):
    root.mkdir(parents=True,exist_ok=True)
    source=COMPONENT/'config/two_zone_component_focus_campaign.json'
    payload=source.read_bytes();campaign_path=root/'focus_campaign.json';campaign_path.write_bytes(payload)
    campaign=json.loads(payload);contract=json.loads((COMPONENT/'component_contract.json').read_text(encoding='utf8'))
    profile=contract['geometry_profiles'][campaign['geometry_profile_id']]
    clock=dict(clock_epoch_id='instrument_clock_epoch_v1',
        authority_sha256='6A035131B2BDBA6F7F20CBF6B6FD20EDAA5DCB3D7EC8EB7349F74F7AC35238A0',
        phase_reference_instrument_time_us=0.)
    projection=project_focus_model(campaign_path,geometry_profile=profile,mesh_mm_per_gu=[.25,.25,.1],clock=clock)
    drive=dict(projection['drive'],clock={'phase_reference_instrument_time_us':0.},
               clock_authority={'example_resource':'instrument_clock_authority_v1.json'})
    inputs=dict(schema_version=4,label='OA focus software fixture',
        constants_version='repository_particle_physics_v1',particle_tracer='simion',
        field_assembly_strategy='native_domain_composition',particle_field_coupling='external_given_field',
                component_requests=projection['component_requests'],composition=projection['composition'],drive=drive,
        physics=projection['physics'],release=dict(schema_version=1,role='oa_focus_campaign_birth_request',
            clock={key:clock[key] for key in ('clock_epoch_id','authority_sha256')},instrument_origin_us=0.,
            species_id='oa_focus_100amu_z1',source_component_id='oa',relative_weights=None),
        numerics=dict(geometry=projection['geometry_numerics'],fields={'refine_policy':'vendor_default'},
            tracing=dict(end_policy={'maximum_particle_age_us':50.},simion={'maximum_step_us':.0005,'trajectory_quality':8})),
        model_input_sources={'oa_focus_campaign':{'path':campaign_path.name,'sha256':hashlib.sha256(payload).hexdigest()}},
        field_source=dict(kind='simion_native'),recording=dict(mode='observation_times',observation_times_us=[.1]),
        gas_environment=dict(status='vacuum'))
    author=root/'native_trace.json'
    author.write_text(json.dumps(inputs,indent=2)+'\n',encoding='utf8')
    return author,inputs,projection


def make_signed_focus_native_input(root: Path, *, species_kind: str):
    """Derive an explicit software author for signed birth, without native claims."""
    from msplatform.contracts.particle_physics import ELECTRON_CONSTANTS
    author,inputs,projection=make_focus_native_input(root)
    if species_kind not in {'negative_ion','electron'}:
        raise ValueError('explicit negative_ion or electron is required')
    campaign_path=root/'focus_campaign.json'
    campaign=json.loads(campaign_path.read_bytes())
    campaign['release_spec']['species']=dict(species_kind='ion' if species_kind=='negative_ion' else 'electron',
        mass_amu=100. if species_kind=='negative_ion' else ELECTRON_CONSTANTS['mass_u'],charge_state=-1)
    payload=(json.dumps(campaign,indent=2)+'\n').encode();campaign_path.write_bytes(payload)
    inputs['model_input_sources']['oa_focus_campaign']['sha256']=hashlib.sha256(payload).hexdigest()
    inputs['release']['species_id']=species_kind
    author.write_text(json.dumps(inputs,indent=2)+'\n',encoding='utf8')
    previous=projection['observations']
    projection=project_focus_model(campaign_path,geometry_profile=previous['geometry_profile'],
        mesh_mm_per_gu=previous['mesh_mm_per_gu'],clock=previous['clock'])
    return author,inputs,projection
