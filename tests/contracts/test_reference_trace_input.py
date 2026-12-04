"""Tests for explicit author units, physical identity and reference capabilities."""
import copy
from decimal import Decimal
import tempfile
import unittest
from pathlib import Path

from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C, BOLTZMANN_CONSTANT_J_K
from msplatform.physics import CONSTANTS, GasEnvironment
from msplatform.assembly.identity import assembly_name
from msplatform.inputs.reference_trace_contract import validate_reference
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.tracing import trace_particles

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "research/reference_trace/inputs/uniform_e.toml"


class ReferenceTraceInputTests(unittest.TestCase):
    def test_pre_id_scientific_digest_and_author_bytes_are_unchanged(self):
        import hashlib
        from msplatform.io.file_identity import canonical_json_sha256
        before={
            'uniform_e':('74FEC9E486D457DE1693548EA12E842D3E6BAA7D9678F8F25A5B47E2CBA3F0BA','4F140E74A208AEF0AE379FD6D3D123BC3E1FC7C1A0243E17F04885EC14C4A565'),
            'uniform_b':('65F32AF252AA4705FD1D8105A6AEF65AF93391609A9544F047C84769042D4613','C9AC6FD66E16E7D6DBE7FEF8AC5FB17D795D537E7B9D03CEA6763FEFB7753F35'),
            'no_field':('F4AAE7C3D06B6A694E2967F62788E43F03F77A6D8D132375460F30CBBF19A522','4431B655CE380294DE3872494F48B455565BFF3745D8AE18FEA29464C6F10357'),
            'crossed_e_b':('167F1D25FC3F246CB6AC55D0C9673803DB9634ACDD73EC4CA1127EE41BC33568','5A045CEEAE3182EDB0CF71B2A5DF9138F040173EC822DE8393AD53835C7539AD')}
        for name,(author_sha,digest) in before.items():
            with self.subTest(name=name):
                path=SOURCE.parent/(name+'.toml')
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest().upper(),author_sha)
                inputs=read_trace_author(path).to_dict()
                self.assertEqual(inputs['input_id'],digest)
                self.assertEqual(canonical_json_sha256({k:v for k,v in inputs.items() if k not in {'label','input_id'}}),digest)
                self.assertNotIn('recipe_id',inputs)

    def test_legacy_normalized_identity_is_not_an_active_input_alias(self):
        from msplatform.compute.reference_trace import ReferenceTraceRequest
        from msplatform.tracing import preflight
        original=read_trace_author(SOURCE).to_dict()
        for mode in ('old_only','double','pipeline'):
            value=copy.deepcopy(original)
            if mode=='old_only':value['recipe_id']=value.pop('input_id')
            elif mode=='double':value['recipe_id']=value['input_id']
            else:value['pipeline_id']=value['input_id']
            for validate in (validate_reference,preflight,ReferenceTraceRequest):
                with self.subTest(mode=mode,reader=validate.__name__),self.assertRaises(ValueError):
                    validate(value)

    def test_declared_input_identity_refuses_stale_science_without_requiring_an_id(self):
        from msplatform.compute.reference_trace import ReferenceTraceRequest
        original=read_trace_author(SOURCE).to_dict()
        stale=copy.deepcopy(original)
        stale['field_source']['electric_field_v_m'][0]*=2
        with self.assertRaisesRegex(ValueError,'identity differs'):
            ReferenceTraceRequest(stale)
        label=copy.deepcopy(original);label['label']='another label'
        self.assertEqual(ReferenceTraceRequest(label).to_dict()['input_id'],original['input_id'])
        for key in ('input_id','assembly','label'):stale.pop(key)
        self.assertNotIn('input_id',ReferenceTraceRequest(stale).to_dict())
    def test_equivalent_signed_charge_declarations_normalize_across_boundaries(self):
        text = SOURCE.read_text(encoding="utf-8")
        for z in (1, -1, 3, -3):
            with self.subTest(charge_state=z):
                charge = Decimal(z) * Decimal('1.602176634e-19')
                derived_text = text.replace('charge_state = 1', f'charge_state = {z}')
                explicit_text = derived_text.replace(f'charge_state = {z}', f'charge_state = {z}\ncharge_c = {charge}')
                derived, explicit = self.load_text(derived_text), self.load_text(explicit_text)
                self.assertEqual(derived, explicit)
                canonical = z * ELEMENTARY_CHARGE_C
                self.assertEqual(explicit['initial_states'][0]['charge_c'], canonical)
                alternate = copy.deepcopy(derived)
                alternate['initial_states'][0]['charge_c'] = float(charge)
                self.assertEqual(validate_reference(alternate), derived)
                result = trace_particles(alternate)
                self.assertEqual(result.initial_states[0]['charge_c'], canonical)
                self.assertEqual(result.terminal_states, trace_particles(derived).terminal_states)
                with self.assertRaises(ValueError):
                    self.load_text(explicit_text.replace(f'charge_c = {charge}', 'charge_c = 1e-18'))

    def load_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recipe.toml"
            path.write_text(text, encoding="utf-8")
            return read_trace_author(path).to_dict()

    def test_units_and_label_are_canonical(self):
        text = SOURCE.read_text(encoding="utf-8")
        original = self.load_text(text.replace('position_mm = [0.0, 0.0, 0.0]', 'position_mm = [0.9, 0.0, 0.0]'))
        equivalent = self.load_text(text.replace('position_mm = [0.0, 0.0, 0.0]', 'position_m = [0.0009, 0.0, 0.0]').replace('Uniform electric field', 'Another label'))
        self.assertEqual(original['initial_states'][0]['position_m'][0], 0.0009)
        self.assertEqual(original['input_id'], equivalent['input_id'])
        self.assertEqual(original['assembly']['assembly_id'], equivalent['assembly']['assembly_id'])
        self.assertEqual(original['initial_states'][0]['mass_kg'], float(Decimal(100) * Decimal(str(AMU_KG))))
        self.assertEqual(original['initial_states'][0]['charge_c'], ELEMENTARY_CHARGE_C)
        self.assertEqual(original['clock'], {'basis': 'experiment_relative', 'unit': 's'})
        self.assertIsNone(original['initial_states'][0]['parent_particle_id'])
        self.assertEqual(original['initial_states'][0]['lineage_status'], 'unavailable_initial_snapshot')

    def test_packaged_reference_data_freezes_existing_constants_and_vacuum(self):
        self.assertEqual(CONSTANTS['atomic_mass_constant_kg'], AMU_KG)
        self.assertEqual(CONSTANTS['elementary_charge_c'], ELEMENTARY_CHARGE_C)
        self.assertEqual(CONSTANTS['boltzmann_constant_j_k'], BOLTZMANN_CONSTANT_J_K)
        self.assertEqual(GasEnvironment('vacuum').to_dict(), {
            'status': 'vacuum', 'pressure_pa': 0.0, 'collision_model': 'none',
            'data_version': 'repository_reference_physics_v1', 'collision_model_ref': 'none'})
        with self.assertRaises(ValueError):
            GasEnvironment('gas')

    def test_physical_change_and_assembly_identity(self):
        text = SOURCE.read_text(encoding="utf-8")
        original = self.load_text(text)
        field = self.load_text(text.replace('2000.0', '2001.0'))
        surface = self.load_text(text.replace('position_m = 0.01', 'position_m = 0.02'))
        self.assertNotEqual(original['input_id'], field['input_id'])
        self.assertEqual(original['assembly']['assembly_id'], field['assembly']['assembly_id'])
        self.assertNotEqual(original['assembly']['assembly_id'], surface['assembly']['assembly_id'])
        self.assertEqual(assembly_name(['ion_processor', 'multi_reflection_tof', 'multi_reflection_tof']), 'ion_processor__multi_reflection_tof__multi_reflection_tof')

    def test_capability_and_unknown_input_rejected(self):
        text = SOURCE.read_text(encoding="utf-8")
        changes = [text.replace('time_dependence = "static"', 'time_dependence = "dynamic"'),
                   text.replace('status = "vacuum"', 'status = "gas"'),
                   text.replace('particle_tracer = "scipy_dop853"', 'particle_tracer = "unknown"'),
                   text.replace('schema_version = 3', 'schema_version = 3\ntransport_mode = "segmented"'),
                   text.replace('mass_u = 100.0', 'mass_u = 100.0\nmass_kg = 1e-25')]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load_text(change)

    def test_resolved_input_cannot_bypass_validation(self):
        original = read_trace_author(SOURCE).to_dict()
        for mutate in ('charge', 'identity', 'unsupported', 'lineage'):
            value = copy.deepcopy(original)
            if mutate == 'charge':
                value['initial_states'][0]['charge_c'] = 0.0
            elif mutate == 'identity':
                value['assembly']['assembly_id'] = 'wrong'
            elif mutate == 'lineage':
                value['initial_states'][0]['parent_particle_id'] = 1
            else:
                value['field_source']['time_dependence'] = 'dynamic'
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                validate_reference(value)
        self.assertEqual(validate_reference(original), original)

    def test_all_reference_author_inputs_load(self):
        for name in ('no_field', 'uniform_e', 'uniform_b', 'crossed_e_b'):
            with self.subTest(name=name):
                self.assertEqual(read_trace_author(ROOT / 'research/reference_trace/inputs' / (name + '.toml')).to_dict()['gas_environment']['status'], 'vacuum')


if __name__ == '__main__':
    unittest.main()
