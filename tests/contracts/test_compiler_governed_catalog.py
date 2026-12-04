"""Current compiler-governed catalogs reject v1 without changing physical bounds."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from msplatform.contracts.machine_contracts import validate_schema, ContractError
from msplatform.components.single_reflection_oa_tof.midgrid_variation import validate_midgrid_axes
from msplatform.inputs.rf_design import resolve_design_profile

ROOT=Path(__file__).resolve().parents[2]
OA=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'
RF=ROOT/'src/msplatform/components/rf_multipole'

class CompilerGovernedCatalogTests(unittest.TestCase):
    def test_current_catalogs_and_old_version_or_status_refusal(self):
        paths=[OA/'design_variables.json',*RF.glob('variants/*/config/design_variables*.json')]
        self.assertEqual(len(paths),7)
        for path in paths:
            with self.subTest(path=path):
                document=json.loads(path.read_bytes());validate_schema(document,'design_variable_catalog.schema.json')
                self.assertEqual(document['schema_version'],2)
                self.assertEqual({r['compile_status'] for r in document['variables']},{'compiler_governed'})
                for version,status in [(1,'compiler_governed'),(2,'candidate_contract'),(1,'candidate_contract')]:
                    old=copy.deepcopy(document);old['schema_version']=version;old['variables'][0]['compile_status']=status
                    with self.assertRaises(ContractError):validate_schema(old,'design_variable_catalog.schema.json')

    def test_actual_oa_midgrid_admission_and_original_envelope(self):
        catalog=json.loads((OA/'design_variables.json').read_bytes())
        envelope=json.loads((OA/'optimization_envelope.json').read_bytes())
        authorities=dict(design_variable_catalog=catalog,optimization_envelope=envelope)
        axis=dict(axis_id='midgrid_voltage',variable_id='reflectron_midgrid_voltage',unit='V')
        document=dict(allowed_variation_axes=[axis]);result=validate_midgrid_axes(document,authorities)
        self.assertEqual((result['midgrid_voltage']['envelope']['minimum'],result['midgrid_voltage']['envelope']['maximum']), (1600.,1650.))
        before=copy.deepcopy(authorities)
        for mode in ('v1','status','unit','range'):
            changed=copy.deepcopy(authorities)
            if mode=='v1':changed['design_variable_catalog']['schema_version']=1
            elif mode=='status':next(x for x in changed['design_variable_catalog']['variables'] if x['variable_id']=='reflectron_midgrid_voltage')['compile_status']='declared'
            elif mode=='unit':axis['unit']='mm'
            else:next(x for x in changed['optimization_envelope']['design_variable_limits'] if x['variable_id']=='reflectron_midgrid_voltage')['minimum']=1700.
            with self.subTest(mode=mode),self.assertRaises((ValueError,ContractError)):validate_midgrid_axes(document,changed)
            axis['unit']='V'
        self.assertEqual(authorities,before)

    def test_real_rf_profiles_and_frozen_historical_identity(self):
        registry=json.loads((RF/'config/design_profiles.json').read_bytes())
        for profile in registry['profiles']:
            with self.subTest(profile=profile['design_profile_id']):
                result=resolve_design_profile(ROOT,'rf_multipole_ion_optics',profile['design_profile_id'])
                self.assertEqual(result['profile']['design_profile_id'],profile['design_profile_id'])
        frozen=ROOT/'tests/components/rf_multipole_ion_optics/fixtures/rf_convergence_old_resolved_design_official.json'
        self.assertEqual(hashlib.sha256(frozen.read_bytes()).hexdigest().upper(),'72CC273D2D47084114C1098B5B976D87A5E8F75FD2A3618AC79AC3EB7841D6FA')
        self.assertEqual(json.loads(frozen.read_bytes())['governance']['design_variables_sha256'],'A483EDDD661AB49DD5A9F2267FF5DC2A366EF28FD89C2DD327AF8F10785C4A4C')
