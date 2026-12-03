"""Read explicit provider-specific GUI layout products; never select archived runs."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path, PurePosixPath

from msplatform.io.manifest_records import validate_file_record

RF_LAYOUT_KIND = 'rf_multipole_single_pa'
OA_LAYOUT_KIND = 'oa_tof_four_slot'
OA_SLOT_NAMES = ('flight_tube_ground.pa0', 'reflectron.pa0', 'accelerator.pa0', 'detector_ground.pa0')
RF_STRUCTURAL_CONTRACT = dict(instance_count=1, pa_basename='quad_monolithic.pa0',
    transform=dict(x=0, y=0, z=0, az=-90, el=0, rt=180, scale=1))
OA_STRUCTURAL_CONTRACT = dict(instance_count=4, pa_order=list(OA_SLOT_NAMES), inspection_scope='editable_slot_order_only')
RF_REPORT_TOKENS = ('STATUS=PASS', 'INSTANCE_COUNT=1',
    'INSTANCE_1_TRANSFORM=0,0,0,-90,0,180,1', 'PROGRAM_EXECUTED=false', 'PARTICLE_FLY_EXECUTED=false')
OA_REPORT_TOKENS = ('STATUS=PASS', 'INSTANCE_COUNT=4', 'TEMPLATE_STRUCTURE_ONLY=true',
    *(f'INSTANCE_{index}={name}' for index,name in enumerate(OA_SLOT_NAMES,1)))


def layout_bundle_names(layout_kind: str) -> dict[str, str]:
    """The two actual native containers have distinct, closed file contracts."""
    if layout_kind == RF_LAYOUT_KIND:
        return dict(iob='quad_monolithic.iob',con='quad_monolithic.con',placeholder_pa0='quad_monolithic.pa0')
    if layout_kind == OA_LAYOUT_KIND:
        return dict(iob='oa_layout.iob',con='oa_layout.con',
            **{name.removesuffix('.pa0')+'_pa0':name for name in OA_SLOT_NAMES})
    raise ValueError('unknown SIMION layout kind')


def _provider(layout_kind):
    if layout_kind == RF_LAYOUT_KIND:
        return 'rf_multipole_ion_optics','shared_multipole_single_pa_layout_template',RF_STRUCTURAL_CONTRACT
    if layout_kind == OA_LAYOUT_KIND:
        return 'single_reflection_oa_tof_mass_analyzer','oa_tof_four_slot_gui_layout_template',OA_STRUCTURAL_CONTRACT
    raise ValueError('unknown SIMION layout kind')


def validate_structure_report(path: Path, *, layout_kind: str) -> None:
    """Require exact native evidence without assigning unchecked OA transforms or Program facts."""
    _provider(layout_kind)
    rows = path.read_text(encoding='utf-8-sig').splitlines()
    expected = RF_REPORT_TOKENS if layout_kind == RF_LAYOUT_KIND else OA_REPORT_TOKENS[:3]
    if not set(expected) <= set(rows):
        raise ValueError('SIMION layout structure evidence is incomplete')
    if layout_kind == OA_LAYOUT_KIND:
        for index,name in enumerate(OA_SLOT_NAMES,1):
            prefix=f'INSTANCE_{index}='
            values=[row.removeprefix(prefix) for row in rows if row.startswith(prefix)]
            if len(values) != 1 or PurePosixPath(values[0].replace('\\','/')).parts != (name,):
                raise ValueError('SIMION layout structure evidence is incomplete or references a nonlocal slot')


def validate_layout_registration(product: dict, manifest_status: str) -> None:
    """Validate the exact current product contract independently of Run configuration."""
    metadata = product.get('metadata', {})
    if not isinstance(metadata, dict) or not isinstance(product.get('data'), dict):
        raise ValueError('SIMION layout registration metadata/data must be objects')
    if set(metadata) != {'layout_kind','provider_project_id','template_role','physical_model',
            'confirm_gui_created_and_reopened','structural_contract','source_records'}:
        raise ValueError('SIMION layout registration metadata fields differ')
    layout_kind = metadata['layout_kind']
    provider, role, structure = _provider(layout_kind)
    names = layout_bundle_names(layout_kind)
    if (type(product.get('schema_version')) is not int or product['schema_version'] != 1
            or product.get('kind') != 'simion_layout_template' or product.get('status') != 'complete'
            or manifest_status != 'success' or metadata['provider_project_id'] != provider
            or metadata['template_role'] != role or metadata['physical_model'] is not False
            or metadata['confirm_gui_created_and_reopened'] is not True
            or metadata['structural_contract'] != structure
            or not isinstance(metadata['source_records'], dict) or set(metadata['source_records']) != set(names)
            or set(product['data']) != {*names,'structure_report'}):
        raise ValueError('SIMION layout registration product identity differs')
    actual = metadata['structural_contract']
    if (type(actual['instance_count']) is not int or layout_kind == RF_LAYOUT_KIND
            and any(type(actual['transform'][key]) is not int for key in RF_STRUCTURAL_CONTRACT['transform'])):
        raise ValueError('SIMION layout structural contract types differ')
    for name, record in product['data'].items():
        validate_file_record(record, label='layout member ' + name)
    for name, record in metadata['source_records'].items():
        validate_file_record(record, label='layout source ' + name)
    for name, filename in names.items():
        if Path(product['data'][name]['path']).name != filename:
            raise ValueError('registered layout bundle basename differs')
        source = metadata['source_records'][name]
        if any(product['data'][name][key] != source[key] for key in ('bytes','sha256')):
            raise ValueError('registered layout differs from the original GUI source')


def registration_metadata(source_records: dict, *, layout_kind: str) -> dict:
    """Describe only the verified GUI container, without physical qualification."""
    provider, role, structure = _provider(layout_kind)
    return dict(layout_kind=layout_kind,provider_project_id=provider,template_role=role,physical_model=False,
        confirm_gui_created_and_reopened=True,structural_contract=deepcopy(structure),source_records=deepcopy(source_records))


def read_layout_registration(reference, *, expected_layout_kind: str):
    """Open a published product of the explicitly requested provider layout."""
    from msplatform.results.artifacts import open_artifact
    _provider(expected_layout_kind)
    product = open_artifact(reference, expected_kind='simion_layout_template')
    if product.metadata['layout_kind'] != expected_layout_kind:
        raise ValueError('registered SIMION layout kind differs from requested provider')
    validate_structure_report(product.data_path('structure_report'),layout_kind=expected_layout_kind)
    return product
