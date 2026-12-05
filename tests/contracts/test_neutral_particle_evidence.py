"""Software-only neutral native evidence; no SIMION Fly is claimed."""
import copy
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from msplatform.applications.simion_tracing_execution import collect_rf_tracing_logs


class NeutralEvidenceTests(unittest.TestCase):
    @unittest.skipUnless(Path('C:/Program Files/SIMION-2020/lua.exe').is_file(), 'standalone Lua unavailable')
    def test_actual_lua_committed_callbacks_emit_auditable_selected_sample(self):
        # Real shared callback source with API doubles; no FieldBundle or vendor Fly.
        runtime = Path('src/msplatform/adapters/simion/resources/rf_tracing.lua').read_text(encoding='utf-8')
        prefix = r"""
segment={};local rf_committed_observations=true;local rf_static_operating=true
local rf_trajectory_quality=8;local rf_grouped=0;local rf_step_cap_us=.1
local rf_initial_velocities={{1,0,0}};local single_flight_time_origin_us={0}
local single_flight_absolute_deadline_us={5};local rf_observation_times={0,1}
function single_flight_source_row_index() return 1 end
function single_flight_canonical_particle_id() return 7 end
function single_flight_instrument_time_us() return ion_time_of_flight end
function single_flight_restore_source_velocity(_) end
ion_number=1;ion_instance=1;ion_time_of_flight=0;ion_px_mm=0;ion_py_mm=0;ion_pz_mm=0
ion_vx_mm=1;ion_vy_mm=0;ion_vz_mm=0;ion_mass=100;ion_charge=1;ion_splat=0
"""
        suffix = r"""
segment.initialize_run();segment.initialize()
ion_time_of_flight=.5;ion_px_mm=.5;segment.other_actions()
ion_time_of_flight=1.5;ion_px_mm=1.5;segment.other_actions()
ion_time_of_flight=2;ion_px_mm=2;segment.terminate()
print('status,Fly completed. 1 splats')
"""
        with TemporaryDirectory() as directory:
            script = Path(directory) / 'callbacks.lua'
            script.write_text(prefix + runtime + suffix, encoding='utf-8')
            run = subprocess.run(['C:/Program Files/SIMION-2020/lua.exe', str(script)],
                                 cwd=directory, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            log = Path(directory) / 'callbacks.log'; log.write_text(run.stdout, encoding='utf-8')
            source = dict(particle_id=7, instrument_time_us=0., mass_amu=100., charge_state=1,
                position_x_mm=0., position_y_mm=0., position_z_mm=0.,
                velocity_x_m_s=1000., velocity_y_m_s=0., velocity_z_m_s=0.)
            provenance = dict(state_kind='source_birth', execution_particle_ids=[7], mother_particle_ids=[7],
                mother_records=[dict(particle_id=7, particle_birth_time_us=0.)], mother_fates=[],
                clock_authority_sha256='a'*64, clock_records={})
            batch = dict(source_row_range=[1, 1], expected_particle_ids=[7], build_metadata=dict(
                source_clock=dict(original_birth_times_us=[0.], absolute_deadlines_us=[5.]),
                plane_observations=[], propagation_stop=None, consumed_plane_events=[]))
            result = collect_rf_tracing_logs([log], source_rows={7: source}, source_provenance=provenance,
                flight=dict(tracing_kind='neutral_sampled', grouped=0, observation_times_us=[0., 1.]), batches=[batch])
            self.assertTrue(result['observation_complete'])
            self.assertEqual([(row['instrument_time_us'], row['x_mm'], row['reason']) for row in result['native_shared_states']],
                             [(0., 0., 'actual_birth'), (1., 1., 'accepted_step_linear_interpolation')])
            ip_mr = collect_rf_tracing_logs([log], source_rows={7: source}, source_provenance=provenance,
                flight=dict(tracing_kind='ip_mr', grouped=0, observation_times_us=[0., 1.]), batches=[batch])
            self.assertTrue(ip_mr['observation_complete'])
            tampered = []
            for line in run.stdout.splitlines():
                if line.startswith('RF_NATIVE_STATE_V1: '):
                    payload = json.loads(line.split(': ', 1)[1])
                    if payload['event'] == 'shared' and payload['reason'] == 'actual_birth':
                        payload['x_mm'] = .25
                        line = 'RF_NATIVE_STATE_V1: ' + json.dumps(payload)
                tampered.append(line)
            log.write_text('\n'.join(tampered)+'\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'actual birth observation differs'):
                collect_rf_tracing_logs([log], source_rows={7: source}, source_provenance=provenance,
                    flight=dict(tracing_kind='neutral_sampled', grouped=0, observation_times_us=[0., 1.]), batches=[batch])

    def test_complete_original_birth_and_incomplete_observation_are_distinct(self):
        for tracing_kind in ('neutral_sampled', 'assembly_pulse'):
            source = dict(particle_id=7, instrument_time_us=0., mass_amu=100., charge_state=1,
                          position_x_mm=0., position_y_mm=0., position_z_mm=0.,
                          velocity_x_m_s=1000., velocity_y_m_s=0., velocity_z_m_s=0.)
            mother = dict(particle_id=7, particle_birth_time_us=0.)
            provenance = dict(state_kind='source_birth', execution_particle_ids=[7], mother_particle_ids=[7],
                              mother_records=[mother], mother_fates=[], clock_authority_sha256='a'*64,
                              clock_records={})
            batch = dict(source_row_range=[1, 1], expected_particle_ids=[7], build_metadata=dict(
                source_clock=dict(original_birth_times_us=[0.], absolute_deadlines_us=[5.]),
                plane_observations=[], propagation_stop=None, consumed_plane_events=[]))
            if tracing_kind == 'assembly_pulse':
                batch['build_metadata'].update(native_instance_observations=dict(marker='ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1', semantics='accepted_interval_actual_native_endpoints', none_instance=0, slot_roles=['background']), ideal_surface_observations=dict(marker='ASSEMBLY_IDEAL_SURFACE_CROSSING_V1', semantics='opposite_side_accepted_bracket_with_bounded_aperture', definitions=[]))
            flight = dict(tracing_kind=tracing_kind, grouped=0, observation_times_us=[1.])
            state = dict(event='source_release', reason='none', particle_id=7, ion=1, instrument_time_us=0.,
                         x_mm=0., y_mm=0., z_mm=0., vx_mm_per_us=1., vy_mm_per_us=0., vz_mm_per_us=0.,
                         mass_amu=100., charge_state=1, instance=1)
            shared = dict(state, event='shared', reason='accepted_step_linear_interpolation',
                          instrument_time_us=1., x_mm=1.)
            terminal = dict(state, event='terminal', reason='unknown', instrument_time_us=2., x_mm=2.)
            controls = 'RF_DYNAMICS_V1: ' + json.dumps(dict(grouped=0, repulsion='none', relativity=0, segment_global=1))
            wire = lambda row: 'RF_NATIVE_STATE_V1: ' + json.dumps(row)
            lines = [controls, wire(state), wire(shared), wire(terminal), 'status,Fly completed. 1 splats']
            with TemporaryDirectory() as directory:
                log = Path(directory) / 'native-fixture.log'
                log.write_text('\n'.join(lines)+'\n', encoding='utf-8')
                args = dict(source_rows={7: source}, source_provenance=provenance, flight=flight, batches=[batch])
                result = collect_rf_tracing_logs([log], **args)
                self.assertTrue(result['observation_complete'])
                self.assertEqual(len(result['native_shared_states']), 1)
                if tracing_kind == 'assembly_pulse':
                    self.assertEqual(result['tracing_kind'], 'assembly_pulse')
                    self.assertEqual(result['census']['role'], 'assembly_full_mother_census')
                    self.assertEqual(result['propagation_scope'], 'original_birth_to_native_terminal')
                    from msplatform.applications.simion_tracing_execution import collect_tracing_logs
                    bound_batch = copy.deepcopy(batch)
                    bound_batch['build_metadata']['terminal_evidence'] = dict(schema_version=1, native_run='assembly-unit')
                    bound_arguments = dict(args, batches=[bound_batch])
                    with self.assertRaisesRegex(ValueError, 'required terminal v1 evidence missing'):
                        collect_tracing_logs([log], **bound_arguments)
                    raw = []
                    for sequence, event, endpoint in ((1, 'initialize', state), (2, 'terminate', terminal)):
                        time = endpoint['instrument_time_us']
                        callback = dict(schema_version=1, particle_id=7, ion=1, native_run='assembly-unit',
                            ion_run=1, capture_sequence=sequence, event=event, instance=1, splat=None, grouped=0,
                            raw_birth_us=0., raw_tof_us=time, raw_step_us=None, source_origin_us=0.,
                            pipeline_clock_us=time, instrument_time_us=time,
                            **{key: endpoint[key] for key in ('x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us')})
                        raw.append('SIMION_TERMINAL_V1: ' + json.dumps(callback))
                    log.write_text('\n'.join([*lines[:-1], *raw, lines[-1]])+'\n', encoding='utf-8')
                    recorded = collect_tracing_logs([log], **bound_arguments)
                    self.assertEqual(recorded['terminal_evidence']['status'], 'recorded_v1')
                    self.assertEqual(recorded['native_terminals'][0]['particle_id'], 7)
                marker = 'RF_OBSERVATION_INCOMPLETE_V1: ion=1 particle_id=7 reason=terminal_before_retained_history'
                log.write_text('\n'.join([*lines[:3], marker, *lines[3:]])+'\n', encoding='utf-8')
                incomplete = collect_rf_tracing_logs([log], **args)
                self.assertFalse(incomplete['observation_complete'])
                self.assertEqual(incomplete['native_shared_states'], [])
                bad = copy.deepcopy(provenance); bad['state_kind'] = 'handoff'
                with self.assertRaisesRegex(ValueError, 'original birth cohort'):
                    collect_rf_tracing_logs([log], **dict(args, source_provenance=bad))
                log.write_text('\n'.join(lines)+'\n', encoding='utf-8')
                for key, value in (('particle_id', None), ('particle_id', 99), ('instance', '1')):
                    malformed = dict(state)
                    if value is None:
                        del malformed[key]
                    else:
                        malformed[key] = value
                    log.write_text('\n'.join([controls, wire(malformed), wire(shared), wire(terminal), lines[-1]])+'\n', encoding='utf-8')
                    with self.subTest(kind=tracing_kind, key=key, value=value), self.assertRaises(ValueError):
                        collect_rf_tracing_logs([log], **args)
                plane_batch = copy.deepcopy(batch)
                plane_batch['build_metadata']['plane_observations'] = [dict(observation_id='exit')]
                plane = dict(observation_id='exit', ion=1, particle_id=7, direction='outward',
                    occurrence=1, method='accepted_step_linear_interpolation',
                    instrument_time_us=1., step_start_instrument_time_us=.5,
                    step_end_instrument_time_us=1.5, signed_distance_before_mm=-.5,
                    signed_distance_after_mm=.5)
                for axis in 'xyz':
                    plane[axis+'_mm'] = 1. if axis == 'x' else 0.
                    plane['v'+axis+'_mm_per_us'] = 1. if axis == 'x' else 0.
                    for endpoint, position in (('start', .5), ('end', 1.5)):
                        plane['step_'+endpoint+'_'+axis+'_mm'] = position if axis == 'x' else 0.
                        plane['step_'+endpoint+'_v'+axis+'_mm_per_us'] = 1. if axis == 'x' else 0.
                plane_wire = lambda row: 'PLANE_OBSERVATION_V1: ' + ' '.join(f'{key}={value}' for key,value in row.items())
                log.write_text('\n'.join([*lines, plane_wire(plane)])+'\n', encoding='utf-8')
                observed = collect_rf_tracing_logs([log], **dict(args, batches=[plane_batch]))
                self.assertEqual(observed['plane_observations']['rows'][0]['particle_id'], 7)
                outside_lifetime = dict(plane, step_end_instrument_time_us=3.)
                log.write_text('\n'.join([*lines, plane_wire(outside_lifetime)])+'\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'plane observation exceeds native lifetime'):
                    collect_rf_tracing_logs([log], **dict(args, batches=[plane_batch]))
                log.write_text('\n'.join([*lines, 'PLANE_OBSERVATION_V1: ion=1 particle_id=7'])+'\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'malformed plane observation'):
                    collect_rf_tracing_logs([log], **dict(args, batches=[plane_batch]))
                log.write_text('\n'.join(lines)+'\n', encoding='utf-8')
                consumed = copy.deepcopy(batch)
                consumed['build_metadata']['consumed_plane_events'] = [dict(particle_id=7)]
                with self.assertRaisesRegex(ValueError, 'cannot consume a prior plane state'):
                    collect_rf_tracing_logs([log], **dict(args, batches=[consumed]))
