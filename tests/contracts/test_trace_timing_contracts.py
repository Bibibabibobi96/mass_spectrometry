"""Physical clock/pulse validation shared with the actual SIMION model."""
from collections import UserDict
import copy
import unittest
from msplatform.contracts.clock import seconds_to_microseconds, validate_drive_clock
from msplatform.contracts.pulse import validate_pulse_timing
from msplatform.adapters.simion.prepared_model import validate_model_timing


class TraceTimingContractsTests(unittest.TestCase):
    def clock(self, phase=0.):
        return dict(clock_epoch_id='instrument',authority_sha256='A'*64,
                    phase_reference_instrument_time_us=phase)

    def test_clock_mapping_finite_and_default_error_signatures(self):
        validate_drive_clock(UserDict(self.clock()))
        validate_drive_clock(self.clock(-3.))
        for value in (True,False,float('nan'),float('inf'),-float('inf'),'0',None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError,'^phase reference must be finite$'):
                    validate_drive_clock(self.clock(value))
                with self.assertRaisesRegex(ValueError,'^phase reference must be finite$'):
                    validate_model_timing(dict(clock=self.clock(value)),requires_pulse=False)
        for value in (True,float('nan'),'0'):
            with self.subTest(default_clock=value),self.assertRaisesRegex(ValueError,'^clock time must be a finite number$'):
                seconds_to_microseconds(value)
        for value in ({},dict(self.clock(),extra=0),None):
            with self.subTest(clock=value),self.assertRaisesRegex(ValueError,'^model clock fields differ$'):
                validate_drive_clock(value)
        for key,value,message in [('clock_epoch_id','','clock epoch identity is missing'),
                                  ('authority_sha256','bad','clock authority SHA-256 is missing or invalid')]:
            invalid=self.clock();invalid[key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,message):validate_drive_clock(invalid)

    def test_dynamic_phase_remains_technical_and_static_accepts_nonzero(self):
        drive=dict(clock=self.clock(7.25),pulse={'mode':'held_on'})
        before=copy.deepcopy(drive)
        validate_drive_clock(drive['clock'])
        validate_model_timing(drive,static_only=True)
        with self.assertRaisesRegex(ValueError,'supports phase reference instrument time 0 only'):
            validate_model_timing(drive)
        self.assertEqual(drive,before)
        validate_model_timing(dict(clock=self.clock()),requires_pulse=False)

    def test_actual_model_and_public_pulse_keep_exact_shape_and_number_rules(self):
        valid=[{'mode':'held_off'},{'mode':'held_on'},
               {'mode':'timed','time_us':-2.,'width_us':.5},
               {'mode':'timed','time_us':0,'width_us':1}]
        for pulse in valid:
            with self.subTest(valid=pulse):
                before=copy.deepcopy(pulse)
                validate_pulse_timing(UserDict(pulse))
                validate_model_timing(dict(clock=self.clock(),pulse=UserDict(pulse)))
                self.assertEqual(pulse,before)
        invalid=[(None,'model pulse mode is unsupported'),
                 ({'mode':'other'},'model pulse mode is unsupported'),
                 ({'mode':'held_on','width_us':1},'model pulse fields differ'),
                 ({'mode':'timed','time_us':0},'model pulse fields differ')]
        for key in ('time_us','width_us'):
            for value in (True,float('nan'),float('inf'),'1'):
                row={'mode':'timed','time_us':0.,'width_us':1.};row[key]=value
                invalid.append((row,'pulse '+key+' must be finite'))
        invalid += [({'mode':'timed','time_us':0.,'width_us':width},'pulse width/end must be positive and finite')
                    for width in (0.,-1.)]
        invalid += [({'mode':'timed','time_us':start,'width_us':width},'pulse width/end must be positive and finite')
                    for start,width in ((1e308,1e308),(1e20,1e-10))]
        for pulse,message in invalid:
            for validate in (validate_pulse_timing,lambda p:validate_model_timing(dict(clock=self.clock(),pulse=p))):
                with self.subTest(pulse=pulse,reader=validate),self.assertRaisesRegex(ValueError,'^'+message+'$'):
                    validate(pulse)


class PrescribedVoltageTests(unittest.TestCase):
    def test_constant_mixed_and_timed_without_actual_change(self):
        from msplatform.contracts.pulse import pulse_voltage_waveform, voltage_drive_study

        fixed = {'kind': 'constant', 'voltage_v': 200}
        timing = {'mode': 'timed', 'time_us': 0.5, 'width_us': 10}
        pulse = pulse_voltage_waveform(timing, off_v=500, on_v=750)
        self.assertEqual(pulse, {'kind': 'pulse', 'off_v': 500, 'on_v': 750,
                                 'start_us': 0.5, 'width_us': 10, 'rise_us': 0, 'fall_us': 0})
        self.assertEqual(voltage_drive_study([fixed, pulse]), 'transient')
        unchanged = pulse_voltage_waveform(timing, off_v=500, on_v=500)
        self.assertEqual(voltage_drive_study([fixed, unchanged]), 'stationary')
        for mode, value in (('held_off', 500), ('held_on', 750)):
            self.assertEqual(pulse_voltage_waveform({'mode': mode}, off_v=500, on_v=750),
                             {'kind': 'constant', 'voltage_v': value})

    def test_edges_rf_and_tables_declare_prescribed_time_dependence(self):
        from msplatform.contracts.pulse import voltage_waveform_study

        ramp = {'kind': 'pulse', 'off_v': 500, 'on_v': -100,
                'start_us': 0.5, 'width_us': 10, 'rise_us': 1, 'fall_us': 2}
        sine = {'kind': 'sine', 'offset_v': 20, 'amplitude_v': 5, 'frequency_hz': 1e6, 'phase_rad': 0}
        table = {'kind': 'table', 'times_us': [0, 1, 3], 'voltages_v': [4, 8, 4], 'extrapolation': 'hold'}
        for row in (ramp, sine, table):
            with self.subTest(row=row):
                self.assertEqual(voltage_waveform_study(row), 'transient')
        self.assertEqual(voltage_waveform_study(dict(sine, amplitude_v=0)), 'stationary')
        for row in (dict(ramp, fall_us=10), dict(sine, frequency_hz=0), dict(table, times_us=[0, 1, 1]),
                    dict(table, extrapolation='assumed_periodic'), {'kind': 'constant', 'voltage_v': 10**400}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                voltage_waveform_study(row)

class AssemblyIdentityContractsTests(unittest.TestCase):
    def test_exact_order_repeats_and_rejected_sequences(self):
        from msplatform.assembly.identity import assembly_name
        self.assertEqual(assembly_name(['rf','oa','rf']),'rf__oa__rf')
        self.assertNotEqual(assembly_name(['rf','oa']),assembly_name(['oa','rf']))
        for value in (None,[],(),[''],['RF'],['a-b'],[True],[1]):
            with self.subTest(value=value),self.assertRaises(ValueError):assembly_name(value)

    def test_current_trace_consumers_keep_allowed_identity_edge(self):
        from pathlib import Path
        from tests.contracts.test_scientific_core_boundaries import core_boundary_errors
        root=Path(__file__).resolve().parents[2]
        for relative in ('inputs/native_trace_contract.py','inputs/reference_trace_contract.py','assembly/identity.py'):
            module='msplatform.'+relative.removesuffix('.py').replace('/','.')
            source=(root/'src/msplatform'/relative).read_text(encoding='utf-8')
            self.assertEqual(core_boundary_errors(source,module,dependencies={'numpy','jsonschema','scipy'}),[])
