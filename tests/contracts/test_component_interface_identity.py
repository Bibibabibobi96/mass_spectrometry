"""Current Component identity is independent from provider and historical Run identity."""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path
import unittest
from msplatform import components
from msplatform.components.catalog import _from_provider
from msplatform.components.registry import provider_descriptor, component_descriptor
from msplatform.contracts.machine_contracts import ContractError, validate_schema
from msplatform.io.file_identity import canonical_json_sha256
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority

ROOT = Path(__file__).resolve().parents[2]
base = ROOT/'src/msplatform/components'
def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def current_requests():
    requests={}
    for filename in ('rf_split_oatof_native_small_v1','oa_split_tof_native_small_v1'):
     for request in load(ROOT/'src/msplatform/examples'/f'{filename}.json')['component_requests'].values():requests[request['provider_id']]=request
    for name in ('apertured_tube_electron_impact_ion_source','transverse_helical_filament_wehnelt_electron_gun','dual_cone_tandem_quadrupole'):
     requests[name]={'provider_id':name,'design':load(base/name/'config/baseline.json')}
    ip=load(base/'ion_processor/config/baseline.json');ip['physical_design_selection']={'native_grid_mm':.1,'native_aux_segments':60};requests['ion_processor']={'provider_id':'ion_processor','design':{'baseline':ip}}
    contract=load(base/'multi_reflection_tof/config/mr_physical_model_v2.json');a=geometry_authority(contract);requests['multi_reflection_tof']={'provider_id':'multi_reflection_tof','geometry_profile_id':a['geometry_profile_id'],'design':{key:value for key,value in dict(contract=contract,**a).items() if key in ('contract','accelerator_requirements','geometry_profile')}}
    return requests

# The RF resolved-design oracle projects only the analytic 45-degree rod and
# segment centers from the pre-change provider (a9df298f82, rod builder blob
# 71b86b2bfde298046113f2a8fbce555c9e9cb9eb), then hashes the complete design.
# The historical Windows trig digest was 3FF988B22758B58DC7EA80867A5E1699B0907FEB8D5F0B416CBBF1AF1DECF411.
GOLDEN = {'rf_multipole': ('rf_multipole_ion_optics', '3817D37CB2C9D5857297D1CBDB0720FF10C175F72CABF4CD65FD487C0D5CF495', 'FAE31DC47300D1302448D2A9AEECA826778160AE80DC19E6BB977D10F3B2C453'), 'orthogonal_accelerator': ('orthogonal_accelerator', '69771B0A2212C971FC0B035A30C7415359749702CBCABD31BE1A197D8B7B139A', 'B24BF13658F49A2C0DD2C9452DBE37AF76CA7739EC88885F0C2A949DA40BF81C'), 'single_reflection_tof': ('single_reflection_tof', '7AC95ADAF2A79EADB37BB7F80BE1F44EC946D72F68ADF6C35ED0B7D47EDD6E14', 'A48793E0ACA8C40727AD833B0CD5DA1CD6E4D55F43B030A70127A1351BD0FC2E'), 'apertured_tube_electron_impact_ion_source': ('apertured_tube_electron_impact_ion_source', '45287D99807CFF3E740DFAEF38C0D3F58AECCCDC6DDCCE1D375925667223EF0A', 'BC55D2B3FE62BBAF0AE0FEB45C71385F024C1F15848D3A13A53A086C59202B87'), 'transverse_helical_filament_wehnelt_electron_gun': ('transverse_helical_filament_wehnelt_electron_gun', '883CD4AD40243DD2F7FDC61C5F2B8AEB1F9E74081594BD5A9218649F9AB87C7F', '548516FB72D7F82024EEB163AD65BA1382B3FE05E8C048B4D989E976D814D911'), 'dual_cone_tandem_quadrupole': ('dual_cone_tandem_quadrupole', '96FBF8B34523C61E86A04F466BE97A6EF54615200986797A1FFD4672AB219EE7', '0CF07A2CC0BB554862D682037E6C807E0DFACF02CFD2CC36CFBD3839E0BDB5CF'), 'ion_processor': ('ion_processor', 'B8F212A8A446237A36CE9BAA87A10635736E3E49E7CA0A1A3793F3326ED8A360', '019F7D00CD6192943E8F0EF620F3C111B47E639BE90A1614D289662620254A6C'), 'multi_reflection_tof': ('multi_reflection_tof', 'BF8025BE3771D091A8E3159D2B3066D3A61B6B70705C73A4E393A621362E4371', 'FA109EA23E76B79707E00A75C34E4A46016ED9E0BAC19FD1DEB0E0F992C78367')}
HISTORICAL_SCHEMAS = {'component_geometry_interface.schema.json': 'a084ed43497d4ee44a62dc35aead9cf9dc38ad3600c2a74df13dcf7ca621d81e', 'component_geometry_interface_v2.schema.json': 'e5a1d2d5ad3c60b1694e3533c0c34cec6172149151085bee617564e1f6312169', 'component_geometry_interface_v3.schema.json': '09f875ff7ac9441a28530ff0a14b70f9a4b4cf59d9d1561adc9ffe0f68895447', 'component_geometry_interface_v4.schema.json': '2a891ebb76426897e6dacc212f11e5a5f0bfe52b57b6971d3386f56fe4146c0a'}


class ComponentInterfaceIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests=current_requests()
        cls.parts={name:components.resolve_component(request) for name,request in cls.requests.items()}

    def test_all_eight_keep_exact_physics_and_source_identity(self):
        self.assertEqual(len(self.parts),8)
        for name,part in self.parts.items():
            with self.subTest(provider=name):
                identity,interface_digest,design_digest=GOLDEN[name]
                interface=part.assembly_interface
                self.assertEqual(interface.pop('schema_version'),5)
                self.assertEqual(interface.pop('component_id'),identity)
                self.assertNotIn('project_id',interface)
                self.assertNotIn('provider_id',interface)
                self.assertEqual(canonical_json_sha256(interface),interface_digest)
                self.assertEqual(canonical_json_sha256(part.resolved_design),design_digest)
                self.assertEqual(provider_descriptor(name).component_id,identity)
                self.assertEqual(component_descriptor(identity).provider_id,name)
                self.assertEqual(part.source_design,self.requests[name]['design'])

    def test_old_interface_versions_and_changed_component_reject(self):
        for name,part in self.parts.items():
            for version in (1,2,3,4):
                with self.subTest(provider=name,version=version):
                    old=part.assembly_interface;old['schema_version']=version
                    old['project_id']=old.pop('component_id')
                    with self.assertRaises(ContractError):
                        _from_provider(name,part.resolved_design,old,source_design=part.source_design)
            wrong=part.assembly_interface;wrong['component_id']='wrong_component'
            with self.assertRaises(ContractError):
                _from_provider(name,part.resolved_design,wrong,source_design=part.source_design)
            wrong=part.assembly_interface;wrong['project_id']=wrong['component_id']
            with self.assertRaises(ContractError):
                _from_provider(name,part.resolved_design,wrong,source_design=part.source_design)

    def test_envelopes_remain_paired_and_no_old_registry_alias(self):
        from msplatform.components import registry
        self.assertFalse(hasattr(registry,'project_descriptor'))
        self.assertFalse(hasattr(provider_descriptor('rf_multipole'),'project_id'))
        for part in self.parts.values():
            interface=part.assembly_interface
            self.assertEqual('material_bounds_mm' in interface,'vacuum_domains' in interface)
            if 'material_bounds_mm' not in interface:continue
            for key in ('material_bounds_mm','vacuum_domains'):
                wrong=copy.deepcopy(interface);wrong.pop(key)
                with self.assertRaises(ContractError):
                    validate_schema(wrong,'component_geometry_interface_v5.schema.json')

    def test_historical_schema_bytes_are_unchanged(self):
        for name,digest in HISTORICAL_SCHEMAS.items():
            self.assertEqual(hashlib.sha256((ROOT/'src/msplatform/contracts/schemas'/name).read_bytes()).hexdigest(),digest)
