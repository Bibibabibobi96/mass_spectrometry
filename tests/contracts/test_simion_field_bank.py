"""One SIMION field-bank protocol and working-point identity."""
from importlib import import_module
import unittest
from msplatform.adapters.simion.field_bank import field_bank
from msplatform.adapters.simion.field_identity import working_point_member_id


class FieldBankProtocolTests(unittest.TestCase):
    def test_exact_identity_slots_and_historical_protocol(self):
        design = {'working_points': [{'kind':'off'}, {'kind':'pulse_delta'},
            {'kind':'rf_reference', 'working_point_id':'rf_a'},
            {'kind':'rf_reference', 'working_point_id':'rf_b'}], 'rf_reference_voltage_v': 50.0}
        bank = field_bank(design, ['parent', 'refinement'])
        self.assertEqual(bank, {'schema_version':2, 'role':'rf_oatof_simion_standalone_dynamic_field_bank',
            'runtime_representation':'standalone_operating_pa_explicit_dynamic_v1', 'dynamic_roles': [
                {'role':'coarse_frontend','instance_index':1,'carrier_pa_basename':'frontend.carrier_off.pa',
                 'pulse_delta_pa_basename':'frontend.pulse_delta.pa','rf_differential_pa_basenames':['frontend.rf_a.pa','frontend.rf_b.pa'], 'rf_reference_voltage_v':50.0},
                {'role':'entrance_refinement','instance_index':2,'carrier_pa_basename':'frontend_entrance_refinement.carrier_off.pa',
                 'pulse_delta_pa_basename':'frontend_entrance_refinement.pulse_delta.pa',
                 'rf_differential_pa_basenames':['frontend_entrance_refinement.rf_a.pa','frontend_entrance_refinement.rf_b.pa'], 'rf_reference_voltage_v':50.0}]})
        self.assertEqual(working_point_member_id({'kind':'off'}), 'off')
        with self.assertRaises(ValueError):
            working_point_member_id({'kind':'off','working_point_id':'different'})
        old_name = 'msplatform.backends.simion.field_bank'
        with self.assertRaises(ModuleNotFoundError) as unavailable:
            import_module(old_name)
        missing = unavailable.exception.name
        self.assertTrue(missing and (old_name == missing or old_name.startswith(missing + '.')))
        from msplatform.adapters.simion import tracing_program
        self.assertFalse(hasattr(tracing_program, 'STANDALONE_DYNAMIC_FIELD_BANK_ROLE'))
