"""Frozen IP source observations remain readable after production handoff retirement."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.contracts.particle_state import write_component_particle_state_csv
from msplatform.contracts.particle_physics import kinetic_energy_ev, mass_to_charge_th
from msplatform.results.ip_source import frozen_release_states


class FrozenIPSourceTests(unittest.TestCase):
    def test_injected_history_preserves_ids_birth_arrival_weights_without_sampling(self):
        rows = [dict(particle_id=pid, parent_particle_id='', generation=0, species_id='reference_100da_ion',
            particle_weight=weight, source_component_id='multipole', target_component_id='ion_processor',
            state_event='mechanical_exit', frame_id='dual_pressure_ion_processor_local_v1',
            clock_epoch_id='instrument_clock_epoch_v1', instrument_time_us=43.+pid/100,
            lineage_age_us=42.5+pid/100, particle_age_us=42.5+pid/100,
            last_component_elapsed_time_us=42.5+pid/100, lineage_birth_time_us=.5,
            particle_birth_time_us=.5, mass_to_charge_Th=mass_to_charge_th(100., 1), mass_amu=100., charge_state=1,
            position_x_mm=0., position_y_mm=.1, position_z_mm=-.2,
            velocity_x_m_s=2000., velocity_y_m_s=10., velocity_z_m_s=-20.,
            kinetic_energy_eV=kinetic_energy_ev(100., 2000., 10., -20.), phase_reference_id='', phase_rad='')
            for pid, weight in ((2, .125), (42, 3.5))]
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary) / "run"
            (run / 'inputs').mkdir(parents=True)
            path = run / 'inputs/injected_states.csv'
            write_component_particle_state_csv(path, rows)
            before = path.read_bytes()
            config = dict(injected_source=dict(mother_particle_count=3), source=dict(particle_count=2))
            with patch('msplatform.results.ip_source.generate_release_states', side_effect=AssertionError('resampling')):
                states = frozen_release_states(run, config)
            self.assertEqual([r['particle_id'] for r in states], [2, 42])
            self.assertEqual([r['particle_weight'] for r in states], [.125, 3.5])
            self.assertEqual([r['arrival_time_us'] for r in states], [43.02, 43.42])
            self.assertTrue(all(r['birth_time_s'] == .5e-6 for r in states))
            self.assertEqual(path.read_bytes(), before)
            # Actual frozen analysis consumer, not a new native-run producer.
            from tests.components.ion_processor.test_functional import load_config
            from msplatform.applications.ip_population_analysis import analyze
            from msplatform.io.ip_native_events import FORMAT, publish_native_events
            from msplatform.io.manifest_records import file_record
            from msplatform.results.ip_continuation import IP_POPULATION_EVENT_INPUT
            from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector
            config = load_config()
            config.update(source_profile='upstream', particle_state_format='ip_event_parquet_v1',
                injected_source=dict(mother_particle_count=3),
                source=dict(particle_count=2, species=dict(mass_amu=100., charge_state=1)))
            (run / 'results').mkdir()
            native_work = run.parent / 'private_work'
            native_work.mkdir()
            (run / 'inputs/resolved_model.json').write_text(json.dumps(config))
            (run / 'inputs/upstream_mother_census.json').write_text(json.dumps(dict(mother_count=3)))
            events = []
            for state in states:
                position = to_project_position(config, [state[f'{a}_mm'] for a in 'xyz'])
                velocity = to_project_vector(config, [state[f'v{a}_m_s']/1000 for a in 'xyz'])
                event = dict(particle_id=state['particle_id'], event='source', reason='none',
                    t_us=state['arrival_time_us'], **dict(zip(('x_mm', 'y_mm', 'z_mm'), position)),
                    **dict(zip(('vx_mm_us', 'vy_mm_us', 'vz_mm_us'), velocity)))
                events.extend([event, dict(event, event='terminal', reason='solver_stop', t_us=event['t_us']+.1)])
            table = native_work / 'native_events.parquet'
            publish_native_events(table, events)
            model = file_record(run / 'inputs/resolved_model.json', 'required_evidence')
            batch = {**file_record(table, 'required_evidence'), 'format': FORMAT}
            receipt = native_work / IP_POPULATION_EVENT_INPUT
            receipt.write_text(json.dumps(dict(schema_version=1, role='ion_processor_population_event_input',
                run=str(run.resolve()), resolved_model=model, batches=[batch])), encoding='utf-8')
            with patch('msplatform.results.ip_source.generate_release_states', side_effect=AssertionError('resampling')):
                summary = analyze(run, native_work=native_work)
            self.assertEqual(summary['status'], 'failed')
            self.assertEqual(summary['actual_particle_count'], 2)
            self.assertEqual(summary['mother_particle_count'], 3)
            self.assertEqual(path.read_bytes(), before)

    def test_removed_production_apis_are_not_forwarded_by_frozen_reader(self):
        from contextlib import redirect_stderr
        import inspect
        from io import StringIO
        from tests.test_support.retirement import module_is_retired
        from msplatform import cli
        from msplatform.results import ip_source
        from msplatform.applications import ip_native_preparation as functional
        from msplatform.compute.ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
        for name in ('msplatform.backends.simion.ip_handoff', 'msplatform.backends.simion.ip_exit', 'msplatform.workflows.ion_processor.native_functional'):
            self.assertTrue(module_is_retired(name), name)
        self.assertFalse(hasattr(ip_source, 'load_injected_source'))
        self.assertFalse(hasattr(ip_source, 'freeze_injected_source'))
        self.assertNotIn('injected_source', inspect.signature(functional.prepare).parameters)
        self.assertNotIn('injected_source', inspect.signature(IonProcessorNativeRequest).parameters)
        self.assertNotIn('injected_source', inspect.signature(IonProcessorWholeUnitReplayRequest).parameters)
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit) as exit_context:
            cli.main(['ion-processor-native', '--run-id', 'unused', '--execution-environment', 'unused.json',
                      '--environment-profile', 'unused', '--workspace', '.', '--artifact-root', 'unused',
                      '--injected-source', 'retired.json'])
        self.assertEqual(exit_context.exception.code, 2)
        self.assertIn('unrecognized arguments: --injected-source', stderr.getvalue())
