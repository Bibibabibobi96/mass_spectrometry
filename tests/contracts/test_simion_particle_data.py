"""SIMION event conversion preserves frozen mixed-species identities."""
from pathlib import Path
from tempfile import TemporaryDirectory
import copy
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from msplatform.adapters.simion.particle_data import native_result_rows
from msplatform.adapters.simion.tracing_collection import read_native_events
from msplatform.applications.simion_tracing_execution import build_simion_trace_result
from tests.contracts.test_support.species import fixture_ion_species, fixture_ion_species_from_amu
from msplatform.results.particle_data import read_particle_data, write_particle_data, summarize_particle_data
from msplatform.physics import CONSTANTS


def source_line(ion, pid, velocity):
    return (f'TRACE: source_release ion={ion} particle_id={pid} instrument_time_us=0 '
            f'x_mm=0 y_mm=0 z_mm=0 vx_mm_per_us={velocity} vy_mm_per_us=0 vz_mm_per_us=0\n')


class SimionParticleDataTests(unittest.TestCase):
    def test_split_publisher_uses_fixture_evidence_and_cold_reads(self):
        # Synthetic native logs: this exercises publication, not a SIMION Fly.
        from msplatform.analysis.native_detector_peak import analyze_native_detector_peak
        from msplatform.analysis.peak_metrics import AnalysisSettings
        from msplatform.applications.simion_tracing_execution import _publish_split_particle_data
        from msplatform.io.manifest_records import file_record
        source, collection, _ = self.collected_fixture()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            executable = root / 'fixture.exe'
            executable.write_bytes(b'fixture')
            record = file_record(executable, 'solver_native_binary')
            identity = {key: record[key] for key in ('bytes', 'sha256')}
            session = SimpleNamespace(result_dir=root, context=SimpleNamespace(tools={'simion': str(executable)}),
                declare_file=lambda path, role: path, canonical_path=lambda path: path)
            plan = dict(expected_operation_ids=['tracing_fly'], rows=list(source.values()), species=fixture_ion_species_from_amu(source.values()),
                flight=dict(detector_instance=4), observations=dict(
                observation_times_us=[1.5], plane_observations=[dict(observation_id='d',
                source_instance_id='tof', surface_id='detector')]))
            records = {}
            with patch('msplatform.applications.simion_tracing_execution.windows_binary_version', return_value='fixture-version'):
                result, version = _publish_split_particle_data(session, plan, collection, dict(native_frame_id='world'),
                    dict(drive=dict(clock=dict(clock_epoch_id='epoch', authority_sha256='a'*64,
                                               phase_reference_instrument_time_us=12.))), identity, records)
                with self.assertRaisesRegex(ValueError, 'does not match the traced native binary'):
                    _publish_split_particle_data(session, plan, collection, dict(native_frame_id='world'),
                        dict(drive=dict(clock=dict(clock_epoch_id='epoch', authority_sha256='a'*64,
                                                   phase_reference_instrument_time_us=12.))),
                        dict(identity, bytes=identity['bytes']+1), {})
            self.assertEqual(version, 'fixture-version')
            self.assertEqual(result.data_integrity['status'], 'complete')
            self.assertEqual(len(records), 5)
            data = read_particle_data(root / 'particle_data')
            self.assertEqual(data['events'][0]['surface_id'], 'detector')
            peak = analyze_native_detector_peak(data, species_id='s91', surface_id='detector',
                nominal_mass_da=100., settings=AnalysisSettings(), declared_surface_ids=('detector',))
            self.assertEqual(peak['reason'], 'fewer_than_three_detector_events')
            self.assertEqual(peak['summary']['detector_observed_count'], 1)
            self.assertEqual([row['particle_id'] for row in data['initial_states']], [91, 7, 103])
            self.assertEqual(len(data['terminal_states']), 3)
            self.assertEqual(data['trajectories']['particle_id'].tolist(), [91, 7, 103])
            self.assertEqual(data['metadata']['clock'], dict(basis='experiment_relative', unit='s',
                clock_epoch_id='epoch', authority_sha256='a'*64))

    @staticmethod
    def collected_fixture():
        source, terminals, taxonomy, raw, samples = {}, [], [], [], []
        for pid, mass, charge, weight in ((91, 100., 1, 2.), (7, 100., 2, 3.), (103, 200., 1, 1.)):
            source[pid] = dict(particle_id=pid, species_id='s' + str(pid), parent_particle_id=None,
                generation=0, mass_amu=mass, charge_state=charge, particle_weight=weight,
                instrument_time_us=1., position_x_mm=0., position_y_mm=0., position_z_mm=0.,
                velocity_x_m_s=1000., velocity_y_m_s=0., velocity_z_m_s=0.)
            start = dict(event='initialize', instrument_time_us=1., x_mm=0., y_mm=0., z_mm=0.,
                         vx_mm_per_us=1., vy_mm_per_us=0., vz_mm_per_us=0., instance=3, splat=0)
            end = dict(event='terminate', instrument_time_us=2., x_mm=1., y_mm=0., z_mm=0.,
                       vx_mm_per_us=1., vy_mm_per_us=0., vz_mm_per_us=0., instance=4, splat=1)
            terminals.append(dict(particle_id=pid, **{k: v for k, v in end.items() if k not in {'event','splat'}}))
            taxonomy.append(dict(particle_id=pid, category='detector_crossing' if pid == 91 else 'programmatic_age_stop'))
            raw.append(dict(particle_id=pid, raw=dict(status='recorded_v1', records=[start, end])))
            samples.append(dict(particle_id=pid, instrument_time_us=1.5, x_mm=.5, y_mm=0., z_mm=0.,
                                vx_mm_per_us=1., vy_mm_per_us=0., vz_mm_per_us=0.))
        plane = dict(particle_id=91, observation_id='d', direction='outward', method='accepted_step_linear_interpolation',
                     instrument_time_us=1.75, x_mm=.75, y_mm=0., z_mm=0., vx_mm_per_us=1., vy_mm_per_us=0., vz_mm_per_us=0.)
        collection = dict(native_complete=True, native_terminals=terminals,
            census=dict(terminal_taxonomy=dict(particle_outcomes=taxonomy)),
            terminal_evidence=dict(status='recorded_v1', particle_evidence=raw),
            canonical_events=[dict(particle_id=91, event='detector_crossing', instrument_time_us=1.75,
                                   x_mm=.75, y_mm=0., z_mm=0.)],
            native_shared_states=samples, plane_observations=dict(status='complete', rows=[plane]))
        bindings = dict(d=dict(component_id='tof', surface_id='detector', electrode_id=None, kind='detector'))
        return source, collection, bindings

    def test_mr_turn_round_trips_as_event_without_changing_detector_or_terminal(self):
        source, collection, bindings = self.collected_fixture()
        plane = dict(collection['plane_observations']['rows'][0], observation_id='p2_exit', instrument_time_us=1.25)
        collection['plane_observations']['rows'].append(plane)
        collection['mr_phase_origin'] = dict(plane, instrument_time_us=1.5, z_mm=12., localization='linear_bracket')
        bindings['p2_exit'] = dict(component_id='mr', surface_id='p2_exit', electrode_id=None, kind='observation')
        result = build_simion_trace_result(source, collection, backend_version='fixture-version',
            observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)
        with TemporaryDirectory() as directory:
            write_particle_data(Path(directory), result, metadata=dict(
                schema_version=2, initial_state_basis='native_birth_verified', frame_id='mr',
                clock=dict(basis='experiment_relative', unit='s', clock_epoch_id='epoch', authority_sha256='a'*64),
                species=fixture_ion_species_from_amu(source.values())))
            data = read_particle_data(Path(directory))
        self.assertEqual([row['event_kind'] for row in data['events']], ['observation', 'mr_phase_origin', 'detector'])
        self.assertEqual([row['event_sequence'] for row in data['events']], [1, 2, 3])
        self.assertEqual(data['events'][1]['crossing_direction'], 0)
        self.assertEqual(data['events'][1]['position_m'][2], .012)
        self.assertEqual(data['events'][1]['component_id'], 'mr')
        self.assertEqual(data['terminal_states'][0]['physical_outcome'], 'detected')

    def test_neutral_without_detector_keeps_unknown_terminal_and_real_samples(self):
        # Synthetic native callback evidence; this is not a vendor Fly.
        source, collection, _ = self.collected_fixture()
        collection['canonical_events'] = []
        collection.pop('plane_observations')
        for outcome in collection['census']['terminal_taxonomy']['particle_outcomes']:
            outcome['category'] = 'unknown_native_terminal'
        result = build_simion_trace_result(source, collection, backend_version='fixture-version',
            observation_bindings={}, observation_times_us=[1.5], constants=CONSTANTS,
            detector_instance=None)
        self.assertEqual(len(result.initial_states), 3)
        self.assertEqual(len(result.terminal_states), 3)
        self.assertFalse(result.events)
        self.assertTrue(all(row['physical_outcome'] == 'unknown' for row in result.terminal_states))
        from msplatform.applications.simion_tracing_execution import _publish_split_particle_data
        from msplatform.io.manifest_records import file_record
        with TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / 'fixture.exe'; binary.write_bytes(b'fixture')
            binary_record = file_record(binary, 'solver_native_binary')
            identity = {key: binary_record[key] for key in ('bytes', 'sha256')}
            session = SimpleNamespace(result_dir=root, context=SimpleNamespace(tools={'simion': str(binary)}),
                declare_file=lambda path, role: path, canonical_path=lambda path: path)
            plan = dict(expected_operation_ids=['tracing_fly'], rows=list(source.values()),
                species=fixture_ion_species_from_amu(source.values()), flight=dict(tracing_kind='neutral_sampled'),
                observations=dict(observation_times_us=[1.5], plane_observations=[]))
            clock = dict(clock_epoch_id='epoch', authority_sha256='a'*64)
            with patch('msplatform.applications.simion_tracing_execution.windows_binary_version', return_value='fixture-version'):
                _, version = _publish_split_particle_data(session, plan, collection, dict(native_frame_id='world'),
                    dict(drive=dict(clock=clock)), identity, {})
            self.assertEqual(version, 'fixture-version')
            self.assertEqual(len(read_particle_data(root/'particle_data')['initial_states']), 3)
        broken = copy.deepcopy(collection)
        broken['terminal_evidence']['particle_evidence'].pop()
        with self.assertRaisesRegex(ValueError, 'identities must close'):
            build_simion_trace_result(source, broken, backend_version='fixture-version',
                observation_bindings={}, observation_times_us=[1.5], constants=CONSTANTS,
                detector_instance=None)
        broken = copy.deepcopy(collection)
        broken['native_shared_states'].pop()
        with self.assertRaisesRegex(ValueError, 'missing'):
            build_simion_trace_result(source, broken, backend_version='fixture-version',
                observation_bindings={}, observation_times_us=[1.5], constants=CONSTANTS,
                detector_instance=None)

    def test_accepted_endpoint_uses_unique_requested_slot_but_keeps_native_time(self):
        source, collection, bindings = self.collected_fixture()
        # Native Fly emitted this binary64 value for its declared 2.5 us endpoint.
        actual = 2.4999999999999893
        for row in collection['native_terminals']:
            row['instrument_time_us'] = 3.
        for row in collection['terminal_evidence']['particle_evidence']:
            row['raw']['records'][-1]['instrument_time_us'] = 3.
        for row in collection['native_shared_states']:
            row.update(reason='accepted_native_endpoint', instrument_time_us=actual)

        def convert(facts, times):
            return build_simion_trace_result(source, facts, backend_version='fixture-version',
                observation_bindings=bindings, observation_times_us=times, constants=CONSTANTS, detector_instance=4)

        result = convert(collection, [2.5])
        with TemporaryDirectory() as directory:
            write_particle_data(Path(directory), result, metadata=dict(schema_version=2,
                initial_state_basis='native_birth_verified', frame_id='world',
                clock=dict(basis='experiment_relative', unit='s'), species=fixture_ion_species(result.initial_states)))
            data = read_particle_data(Path(directory))
        self.assertEqual(data['trajectories']['time_s'].tolist(), [actual * 1e-6] * 3)

        for reason, time, times in (
            ('accepted_native_endpoint', 2.4999, [2.5]),
            ('accepted_native_endpoint', actual, [2.49999999999999, 2.5]),
            ('accepted_step_linear_interpolation', actual, [2.5]),
        ):
            with self.subTest(reason=reason, time=time, times=times):
                wrong = copy.deepcopy(collection)
                wrong['native_shared_states'][0].update(reason=reason, instrument_time_us=time)
                with self.assertRaisesRegex(ValueError, 'undeclared or duplicate'):
                    convert(wrong, times)
        duplicate = copy.deepcopy(collection)
        duplicate['native_shared_states'].append(dict(duplicate['native_shared_states'][0], instrument_time_us=2.5))
        with self.assertRaisesRegex(ValueError, 'undeclared or duplicate'):
            convert(duplicate, [2.5])

    def test_actual_primary_birth_terminal_and_plane_cold_read(self):
        source, collection, bindings = self.collected_fixture()
        result = build_simion_trace_result(source, collection, backend_version='SIMION 8.2',
                                      observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)
        self.assertEqual([row['particle_id'] for row in result.initial_states], [91, 7, 103])
        self.assertEqual([row['charge_state'] for row in result.initial_states], [1, 2, 1])
        self.assertEqual(result.events[0]['velocity_m_s'], [1000., 0., 0.])
        self.assertEqual(result.terminal_states[0]['physical_outcome'], 'detected')
        self.assertEqual(result.terminal_states[1]['stop_reason'], 'time_limit')
        self.assertEqual(result.terminal_states[1]['physical_outcome'], 'unknown')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            write_particle_data(root, result, metadata=dict(schema_version=2, initial_state_basis='native_birth_verified',
                frame_id='world', clock=dict(basis='experiment_relative', unit='s'), species=fixture_ion_species(result.initial_states)))
            data = read_particle_data(root)
            self.assertEqual(summarize_particle_data(data)['census']['counts']['detected'], 1)
            self.assertEqual(data['initial_states'][1]['weight'], 3.)
            self.assertEqual(data['trajectories']['particle_id'].tolist(), [91, 7, 103])
        signed_source = copy.deepcopy(source)
        signed_source[91]['charge_state'] = -1
        signed_source[7]['charge_state'] = -2
        signed = build_simion_trace_result(signed_source, collection, backend_version='SIMION 8.2',
            observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)
        self.assertEqual([row['particle_id'] for row in signed.initial_states], [91, 7, 103])
        self.assertEqual([row['species_id'] for row in signed.initial_states], ['s91', 's7', 's103'])
        self.assertEqual([row['charge_state'] for row in signed.initial_states], [-1, -2, 1])
        self.assertEqual([row['charge_c'] for row in signed.initial_states],
                         [charge * CONSTANTS['elementary_charge_c'] for charge in (-1, -2, 1)])
        self.assertEqual([row['weight'] for row in signed.initial_states], [2., 3., 1.])
        self.assertEqual([row['time_s'] for row in signed.initial_states], [1e-6] * 3)
        self.assertEqual([row['time_s'] for row in signed.terminal_states], [2e-6] * 3)
        self.assertEqual(signed.trajectories['time_s'].tolist(), [1.5e-6] * 3)
        with TemporaryDirectory() as folder:
            clock = dict(basis='experiment_relative', unit='s', clock_epoch_id='parent_epoch', authority_sha256='a'*64)
            write_particle_data(Path(folder), signed, metadata=dict(schema_version=2, initial_state_basis='native_birth_verified',
                frame_id='world', clock=clock, species=fixture_ion_species(signed.initial_states)))
            reread = read_particle_data(Path(folder))
            self.assertEqual(reread['metadata']['clock'], clock)
            self.assertEqual([row['charge_state'] for row in reread['initial_states']], [-1, -2, 1])
            self.assertEqual([row['physical_outcome'] for row in reread['terminal_states']], ['detected', 'unknown', 'unknown'])
        child = copy.deepcopy(signed_source)
        child[91]['parent_particle_id'] = 7
        with self.assertRaisesRegex(ValueError, 'primary births'):
            build_simion_trace_result(child, collection, backend_version='SIMION 8.2', observation_bindings=bindings,
                observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)

    def test_native_age_stop_distinguishes_exact_live_deadline_from_unproven_liveness(self):
        source, collection, _ = self.collected_fixture()
        pid = 7
        collection.update(native_shared_states=[], canonical_events=[])
        collection.pop('plane_observations')
        for name, owner in (('native_terminals', collection),
                            ('particle_outcomes', collection['census']['terminal_taxonomy']),
                            ('particle_evidence', collection['terminal_evidence'])):
            owner[name] = [row for row in owner[name] if row['particle_id'] == pid]
        evidence = collection['terminal_evidence']['particle_evidence'][0]['raw']['records'][-1]
        state = 'x_mm=1 y_mm=0 z_mm=0 vx_mm_per_us=1 vy_mm_per_us=0 vz_mm_per_us=0'
        identity = 'ion=1 particle_id=7 preaction_splat=0 callback_instance=4'
        clock = 'callback_instrument_time_us=2 deadline_instrument_time_us=2'
        native = ' '.join(phase + '_' + value for phase in ('callback', 'terminal') for value in state.split())
        age = (f'PROGRAMMATIC_AGE_STOP_V1: {identity} {clock} {native} '
               'terminal_instance=4 terminal_instrument_time_us=2')
        conflict = (f'TRACING_AGE_STOP_CONFLICT_V1: {identity} {clock} {state}\n'
                    f'NATIVE_PREACTION_CONTACT_V1: ion=1 particle_id=7 splat=-1 instance=4 '
                    f'callback_instrument_time_us=2 {state}\n'
                    'TRACE: non_detector_splat ion=1 instance=4 t=2 x=1 y=0 z=0 zmax=0')
        for name, line, alive in (
                ('exact', age, True), ('late', age.replace('deadline_instrument_time_us=2', 'deadline_instrument_time_us=1.75'), False),
                ('other_slot', age.replace('callback_instance=4', 'callback_instance=3'), False),
                ('other_state', age.replace('callback_x_mm=1', 'callback_x_mm=0'), False),
                ('native_contact', conflict, False),
                ('no_native_contact', '\n'.join(line for line in conflict.splitlines()
                                                 if not line.startswith('NATIVE_PREACTION_CONTACT_V1:')), False),
                ('contact_in_last_step', conflict.replace('instance=4 callback_instrument_time_us=2 x_mm=',
                    'instance=4 callback_instrument_time_us=2.0000000476837158 callback_step_us=4.7683715820313e-08 x_mm='), False),
                ('contact_outside_last_step', conflict.replace('instance=4 callback_instrument_time_us=2 x_mm=',
                    'instance=4 callback_instrument_time_us=2.025 callback_step_us=0.002 x_mm='), False),
                ('contact_different_slot', conflict.replace('splat=-1 instance=4 ', 'splat=-1 instance=3 '), False)):
            with self.subTest(name=name):
                log = SimpleNamespace(read_text=lambda **kwargs: line)
                taxonomy = read_native_events([log], 100., [pid])['terminal_outcomes'][pid]
                is_contact = 'contact' in name
                evidence['splat'] = -1 if is_contact else 1
                collection['census']['terminal_taxonomy']['particle_outcomes'] = [taxonomy]
                terminal = native_result_rows({pid: source[pid]}, collection, backend_version='SIMION 8.2',
                    observation_bindings={}, observation_times_us=(), constants=CONSTANTS,
                    detector_instance=None)['terminal_rows'][0]
                self.assertEqual('alive_at_time_limit' in terminal['detail'], alive)
                self.assertEqual(terminal['stop_reason'], 'normal' if is_contact else 'time_limit')
                self.assertEqual(terminal['physical_outcome'],
                                 'surface_hit' if name in {'native_contact', 'contact_in_last_step'} else 'unknown')
                self.assertIsNone(terminal['component_id'])
                self.assertIsNone(terminal['electrode_id'])
                self.assertIsNone(terminal['native_entity_id'])

    def test_rf_deadline_liveness_needs_exact_live_accepted_callback(self):
        pid, deadline, step = 7, 6.25, 0.125
        rewind = deadline - step
        rebased = {'rewound_one_step', 'wrong_step', 'wrong_raw_clock', 'other_epoch', 'other_run', 'capture_gap'}
        for name in ('exact', 'earlier_terminal', 'collected_terminal_one_ulp_late', 'one_ulp_late', 'missing_phase',
                     'contact_phase', 'other_instance', 'unverified_contact', 'missing_authority', 'other_terminal_reason',
                     'rewind_one_ulp_late', *sorted(rebased)):
            with self.subTest(name=name):
                source, collection, _ = self.collected_fixture()
                collection.update(native_shared_states=[], canonical_events=[])
                collection.pop('plane_observations')
                for key, owner in (('native_terminals', collection),
                                   ('particle_outcomes', collection['census']['terminal_taxonomy']),
                                   ('particle_evidence', collection['terminal_evidence'])):
                    owner[key] = [row for row in owner[key] if row['particle_id'] == pid]
                records = collection['terminal_evidence']['particle_evidence'][0]['raw']['records']
                terminal = collection['native_terminals'][0]
                late = math.nextafter(deadline, math.inf)
                time = {'earlier_terminal': 6.24, 'one_ulp_late': late,
                        'rewind_one_ulp_late': math.nextafter(rewind, math.inf)}.get(name, rewind if name in rebased else deadline)
                clock = dict(particle_id=pid, ion=1, native_run='sealed-run', ion_run=1, raw_birth_us=0., source_origin_us=0.)
                records[0].update(clock, capture_sequence=1)
                records[-1].update(clock, capture_sequence=12, instrument_time_us=time, raw_tof_us=time, splat=None)
                terminal.update(ion=1, instrument_time_us=late if name == 'collected_terminal_one_ulp_late' else time,
                                reason='unknown' if name == 'other_terminal_reason' else 'deadline')
                request = dict(records[-1], event='deadline_endpoint', reason='absolute_deadline',
                               instrument_time_us=max(time, deadline))
                if time < deadline:
                    request['x_mm'] += 0.04
                outcome = collection['census']['terminal_taxonomy']['particle_outcomes'][0]
                outcome.update(category='programmatic_deadline_stop', request_boundary=request,
                               deadline_instrument_time_us=None if name == 'missing_authority' else deadline)
                if name != 'missing_phase':
                    before = dict(request, event='other_actions_before', capture_sequence=10, raw_step_us=step,
                                  raw_tof_us=request['instrument_time_us'], splat=-1 if name == 'contact_phase' else 0)
                    after = dict(before, event='other_actions_after', capture_sequence=11, splat=1)
                    after.update({'other_instance': {'instance': 3}, 'wrong_step': {'raw_step_us': step / 2},
                                  'wrong_raw_clock': {'raw_tof_us': time}, 'other_epoch': {'source_origin_us': 1.},
                                  'other_run': {'native_run': 'foreign-run'}, 'capture_gap': {'capture_sequence': 12}}.get(name, {}))
                    records[1:1] = [before, after]
                if name == 'unverified_contact':
                    outcome['native_preaction_contact'] = dict(splat=-1)
                observed = native_result_rows({pid: source[pid]}, collection, backend_version='SIMION 8.2',
                    observation_bindings={}, observation_times_us=(), constants=CONSTANTS,
                    detector_instance=None)['terminal_rows'][0]
                self.assertEqual('alive_at_time_limit' in observed['detail'], name in {'exact', 'rewound_one_step'})
                self.assertEqual('observed_live_instrument_time_us=6.25' in observed['detail'], name == 'rewound_one_step')
                self.assertEqual(observed['time_s'], terminal['instrument_time_us'] * 1e-6)
                self.assertEqual(observed['position_m'][0], terminal['x_mm'] * 1e-3)
                self.assertEqual((observed['physical_outcome'], observed['stop_reason']), ('unknown', 'time_limit'))
                self.assertIsNone(observed['component_id'])
                self.assertIsNone(observed['electrode_id'])

    def test_shared_native_callbacks_distinguish_contact_escape_and_uncertain(self):
        source, collection, _ = self.collected_fixture()
        collection.update(canonical_events=[], native_shared_states=[])
        collection.pop('plane_observations')
        cases = [(91, -1, -1, 4, 'surface_hit'), (7, -3, -3, 0, 'escaped'),
                 (103, -1, 0, 4, 'unknown')]
        for (pid, before, after, slot, _), evidence, terminal, outcome in zip(
                cases, collection['terminal_evidence']['particle_evidence'], collection['native_terminals'],
                collection['census']['terminal_taxonomy']['particle_outcomes'], strict=True):
            self.assertEqual(pid, terminal['particle_id'])
            terminal['instance'] = slot
            record = evidence['raw']['records']
            record[-1].update(instance=slot, splat=None)
            outcome['category'] = 'unknown_native_terminal' if pid == 7 else 'native_splat_observed'
            record[1:1] = [dict(record[-1], event=event, splat=splat, instrument_time_us=2.0000000476837158,
                               raw_step_us=4.7683715820313e-08)
                           for event, splat in (('other_actions_before', before), ('other_actions_after', after))]
        result = native_result_rows(source, collection, backend_version='SIMION 8.2',
            observation_bindings={}, observation_times_us=(), constants=CONSTANTS, detector_instance=None)
        self.assertEqual([row['physical_outcome'] for row in result['terminal_rows']], [case[-1] for case in cases])
        self.assertEqual([row['native_termination_code'] for row in result['terminal_rows']], ['-1', '-3', None])
        self.assertTrue(all(row['electrode_id'] is None for row in result['terminal_rows']))
        self.assertIsNone(result['terminal_rows'][0]['component_id'])
        self.assertIn('native_category=native_splat_observed', result['terminal_rows'][0]['detail'])

        for mismatch in (dict(x_mm=1.01), dict(instance=2), dict(instrument_time_us=2.01)):
            with self.subTest(mismatch=mismatch):
                invalid = copy.deepcopy(collection)
                invalid['terminal_evidence']['particle_evidence'][0]['raw']['records'][2].update(mismatch)
                terminal = native_result_rows(source, invalid, backend_version='SIMION 8.2',
                    observation_bindings={}, observation_times_us=(), constants=CONSTANTS,
                    detector_instance=None)['terminal_rows'][0]
                self.assertEqual(terminal['physical_outcome'], 'unknown')
                self.assertIsNone(terminal['native_termination_code'])

        witness = Mock(return_value=dict(component_id='mirror', electrode_id='ground', native_entity_id='17'))
        labelled = native_result_rows(source, collection, backend_version='SIMION 8.2',
            observation_bindings={}, observation_times_us=(), constants=CONSTANTS,
            detector_instance=None, contact_attribution=witness)
        witness.assert_called_once()
        self.assertEqual([row['electrode_id'] for row in labelled['terminal_rows']], ['ground', None, None])

    def test_contact_detector_promotes_only_exact_inward_terminal_interval(self):
        from msplatform.results.model import _trace_result_from_recorded_si

        source, collection, _ = self.collected_fixture()
        collection.update(canonical_events=[], native_shared_states=[])
        collection['census']['terminal_taxonomy']['particle_outcomes'][0]['category'] = 'native_splat_observed'
        records = collection['terminal_evidence']['particle_evidence'][0]['raw']['records']
        records[-1]['splat'] = -1
        records[1:1] = [dict(records[-1], event=name, raw_step_us=.5)
                         for name in ('other_actions_before', 'other_actions_after')]
        row = collection['plane_observations']['rows'][0]
        row.update(direction='inward', signed_distance_before_mm=.25, signed_distance_after_mm=-.25,
                   step_start_instrument_time_us=1.5, step_end_instrument_time_us=2.,
                   step_end_x_mm=1., step_end_y_mm=0., step_end_z_mm=0.,
                   step_end_vx_mm_per_us=1., step_end_vy_mm_per_us=0., step_end_vz_mm_per_us=0.)
        selected = {91: 'd', 7: 'd7', 103: 'd103'}
        binding = {name: dict(component_id='mr', surface_id='active', electrode_id=None, kind='observation')
                   for name in selected.values()}
        detector = dict(observation_ids=selected, instance=4, electrode_id='detector',
                        contains=lambda position: position == (.75, 0., 0.))
        contact = dict(component_id='mr', electrode_id='detector', native_entity_id='30')

        def run(facts, identity=contact):
            return native_result_rows(source, facts, backend_version='SIMION 8.2', observation_bindings=binding,
                observation_times_us=(), constants=CONSTANTS, detector_instance=None, contact_detector=detector,
                contact_attribution=lambda terminal: identity)

        projected = run(collection)
        with self.assertRaisesRegex(ValueError, 'exact birth cohort'):
            native_result_rows(source, collection, backend_version='SIMION 8.2', observation_bindings=binding,
                observation_times_us=(), constants=CONSTANTS, detector_instance=None,
                contact_attribution=lambda terminal: contact,
                contact_detector=dict(detector, observation_ids={91: 'd'}))
        self.assertEqual(projected['missing_detector'], [])
        self.assertEqual(projected['terminal_rows'][0]['physical_outcome'], 'detected')
        self.assertEqual(projected['terminal_rows'][0]['time_s'], 2e-6)
        event, = projected['event_rows']
        self.assertEqual((event['event_kind'], event['surface_id'], event['electrode_id'], event['crossing_direction']),
                         ('detector', 'active', 'detector', -1))
        self.assertEqual(event['physical_outcome'], 'detected')
        self.assertAlmostEqual(event['time_s'], 1.75e-6)
        self.assertEqual(_trace_result_from_recorded_si(**projected).data_integrity['detector_observation']['status'],
                         'complete')

        for mutation in (dict(direction='outward'), dict(y_mm=1.), dict(step_end_instrument_time_us=1.9),
                         dict(step_start_instrument_time_us=1.4), dict(step_end_vy_mm_per_us=1.),
                         dict(method='callback_step_linear_projection'), dict(signed_distance_before_mm=0.)):
            with self.subTest(mutation=mutation):
                invalid = copy.deepcopy(collection)
                invalid['plane_observations']['rows'][0].update(mutation)
                actual = run(invalid)
                self.assertEqual(actual['terminal_rows'][0]['physical_outcome'], 'surface_hit')
                self.assertEqual(actual['event_rows'][0]['event_kind'], 'observation')
                self.assertEqual(actual['missing_detector'], [91])
                self.assertEqual(_trace_result_from_recorded_si(**actual).data_integrity[
                    'detector_observation']['status'], 'incomplete')
        self.assertEqual(run(collection, None)['missing_detector'], [91])
        other = run(collection, dict(contact, electrode_id='shield'))
        self.assertEqual(other['terminal_rows'][0]['physical_outcome'], 'surface_hit')
        self.assertEqual(other['missing_detector'], [])

    def test_zero_hit_and_incomplete_or_contradictory_evidence(self):
        source, collection, bindings = self.collected_fixture()
        collection['census']['terminal_taxonomy']['particle_outcomes'][0]['category'] = 'programmatic_age_stop'
        collection['plane_observations']['rows'] = []
        collection['canonical_events'] = []
        result = build_simion_trace_result(source, collection, backend_version='SIMION 8.2',
                                      observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)
        self.assertTrue(all(row['physical_outcome'] == 'unknown' for row in result.terminal_states))
        self.assertEqual(result.events, [])
        unobserved = copy.deepcopy(collection)
        unobserved['census']['terminal_taxonomy']['particle_outcomes'][0]['category'] = 'detector_crossing'
        unobserved['canonical_events'] = [dict(particle_id=91, event='detector_crossing', instrument_time_us=1.8,
                                              x_mm=.8, y_mm=0., z_mm=0.)]
        incomplete = build_simion_trace_result(source, unobserved, backend_version='SIMION 8.2',
            observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)
        self.assertEqual(incomplete.data_integrity['missing_detector_observation_particle_ids'], [91])
        self.assertEqual(incomplete.data_integrity['status'], 'incomplete')
        self.assertEqual(incomplete.terminal_states[0]['physical_outcome'], 'unknown')
        for mutate in (lambda c: c['native_terminals'].pop(),
                       lambda c: c['terminal_evidence']['particle_evidence'][0]['raw']['records'][0].update(x_mm=3.),
                       lambda c: c['native_shared_states'].pop(),
                       lambda c: c['census']['terminal_taxonomy']['particle_outcomes'][0].update(category='detector_crossing')):
            invalid = copy.deepcopy(collection)
            mutate(invalid)
            with self.assertRaises(ValueError):
                build_simion_trace_result(source, invalid, backend_version='SIMION 8.2',
                                     observation_bindings=bindings, observation_times_us=[1.5], constants=CONSTANTS, detector_instance=4)

    def test_native_detector_taxonomy_does_not_make_an_unrequested_plane_missing(self):
        source, collection, detector = self.collected_fixture()
        port = dict(exit=dict(component_id='oa', surface_id='axial_exit', electrode_id=None, kind='observation'))
        detector_row, = collection['plane_observations']['rows']
        port_row = dict(detector_row, observation_id='exit', instrument_time_us=1.5, x_mm=0.5)
        options = dict(backend_version='SIMION 8.2', observation_times_us=[1.5], constants=CONSTANTS,
                       detector_instance=4)
        unobserved = dict(collection, plane_observations=dict(status='complete', rows=[port_row]))
        projected = native_result_rows(source, unobserved, observation_bindings=port, **options)
        self.assertFalse(projected['detector_requested'])
        self.assertEqual(projected['missing_detector'], [])
        self.assertEqual(projected['terminal_rows'][0]['physical_outcome'], 'unknown')
        self.assertIn('native_category=detector_crossing; native_instance=4', projected['terminal_rows'][0]['detail'])
        self.assertEqual([(row['event_kind'], row['surface_id']) for row in projected['event_rows']],
                         [('observation', 'axial_exit')])
        port_only = build_simion_trace_result(source, unobserved, observation_bindings=port, **options)
        self.assertEqual(port_only.data_integrity['status'], 'complete')
        self.assertEqual(port_only.data_integrity['detector_observation']['status'], 'not_requested')

        no_planes = dict(collection)
        no_planes.pop('plane_observations')
        result = build_simion_trace_result(source, no_planes, observation_bindings={}, **options)
        self.assertEqual(result.data_integrity['detector_observation']['status'], 'not_requested')
        self.assertEqual(result.data_integrity['missing_detector_observation_particle_ids'], [])
        self.assertEqual(result.events, [])
        self.assertEqual(result.terminal_states[0]['physical_outcome'], 'unknown')

        bindings = port | detector
        missing = build_simion_trace_result(source, unobserved, observation_bindings=bindings, **options)
        self.assertEqual(missing.data_integrity['detector_observation']['status'], 'incomplete')
        self.assertEqual(missing.data_integrity['missing_detector_observation_particle_ids'], [91])
        mixed = dict(collection, plane_observations=dict(status='complete', rows=[port_row, detector_row]))
        observed = build_simion_trace_result(source, mixed, observation_bindings=bindings, **options)
        self.assertEqual(observed.data_integrity['detector_observation']['status'], 'complete')
        self.assertEqual(observed.terminal_states[0]['physical_outcome'], 'detected')
        self.assertEqual([(row['event_kind'], row['surface_id'], row['physical_outcome']) for row in observed.events],
                         [('observation', 'axial_exit', 'unknown'), ('detector', 'detector', 'detected')])

        with self.assertRaisesRegex(ValueError, 'bound detector instance/event'):
            native_result_rows(source, unobserved, observation_bindings=port, **dict(options, detector_instance=3))
        with self.assertRaisesRegex(ValueError, 'bound detector instance/event'):
            native_result_rows(source, dict(unobserved, canonical_events=[]), observation_bindings=port, **options)
        conflicting = copy.deepcopy(unobserved)
        conflicting['census']['terminal_taxonomy']['particle_outcomes'][0]['category'] = 'unknown_native_terminal'
        with self.assertRaisesRegex(ValueError, 'conflicts with terminal taxonomy'):
            native_result_rows(source, conflicting, observation_bindings=port, **options)

    def test_event_energy_uses_mass_of_each_original_particle_across_batches(self):
        with TemporaryDirectory() as folder:
            first, second = Path(folder) / 'a.log', Path(folder) / 'b.log'
            first.write_text(source_line(1, 91, 1) + source_line(2, 7, 1), encoding='utf8')
            second.write_text(source_line(1, 103, 1), encoding='utf8')
            events = read_native_events([first, second], {91: 100., 7: 200., 103: 100.},
                                        [91, 7, 103], [2, 1])['rows']
            self.assertEqual([row['particle_id'] for row in events], [91, 7, 103])
            self.assertAlmostEqual(events[1]['kinetic_energy_eV'], 2 * events[0]['kinetic_energy_eV'])
            self.assertAlmostEqual(events[2]['kinetic_energy_eV'], events[0]['kinetic_energy_eV'])
            for invalid in ({91: 100., 7: 200.}, {91: 100., 7: 0., 103: 100.}):
                with self.assertRaises(ValueError):
                    read_native_events([first, second], invalid, [91, 7, 103], [2, 1])

    def test_detector_instance_comes_from_actual_split_binding(self):
        with TemporaryDirectory() as folder:
            log = Path(folder) / 'native.log'
            log.write_text(source_line(1, 91, 1) +
                'TRACE: detector_crossing ion=1 t=2 x=1 y=0 z=0\n', encoding='utf8')
            evidence = read_native_events([log], {91: 100.}, [91], [1], detector_instance=9)
            self.assertEqual(evidence['terminal_outcomes'][91]['instance_id'], 9)
            with self.assertRaises(ValueError):
                read_native_events([log], {91: 100.}, [91], [1], detector_instance=0)


if __name__ == '__main__':
    unittest.main()
