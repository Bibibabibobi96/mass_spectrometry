"""Pure admission tests; no solver or candidate qualification is implied."""
import copy
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
import struct
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.applications.mr_mirror_diagnostic import (
    _compose_worker, _diagnostic_action, _hold_member_geometry, _hold_prepared_field, _materialization_bytes, _materialize_action,
    _proposal_voltages, _publish_materialized_field, _run_probe,
)
from msplatform.adapters.simion.mr_static_field import compose_run
from msplatform.adapters.simion.standalone_pa_composition import PaHeader
from msplatform.io.manifest_records import file_record


class MirrorNativeProposalTests(unittest.TestCase):
    def test_member_geometry_selects_unique_output_when_also_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'resolved_geometry.json'
            path.write_text('{}', encoding='utf-8')
            geometry = file_record(path, 'lightweight_optional')
            manifest = {'inputs': {'resolved_geometry': geometry}, 'outputs': [geometry]}
            def guard(records, *, outputs_only=False):
                candidates = manifest['outputs'] if outputs_only else [*manifest['outputs'], *manifest['inputs'].values()]
                for record in records:
                    if candidates.count(record) != 1:
                        raise ValueError('selected record is not uniquely bound by the stopped manifest')
            self.assertEqual(_hold_member_geometry(manifest, guard), geometry)
            manifest['outputs'].append(geometry)
            with self.assertRaisesRegex(ValueError, 'not uniquely bound'):
                _hold_member_geometry(manifest, guard)
            manifest['outputs'].clear()
            self.assertEqual(_hold_member_geometry(manifest, guard), geometry)
            manifest['inputs']['duplicate'] = geometry
            with self.assertRaisesRegex(ValueError, 'not uniquely bound'):
                _hold_member_geometry(manifest, guard)

    def test_native_diagnostic_complete_three_energy_flow_remains_unqualified(self):
        from msplatform.components.multi_reflection_tof.mirror_period_comparison import build_period_probe_contract

        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            source = run / 'source.json'
            source.write_text('{}', encoding='utf-8')
            source_record = file_record(source, 'required_evidence')
            period = build_period_probe_contract(energy_centers_ev=[100., 200., 300.], derivative_step_ev=1.,
                nominal_energy_ev=200., particle_mass_th=1., particle_charge_e=1., probe_y_mm=280.,
                mirror_voltages_v=[0., 1., 2., 3., 4.], theory_periods_us=[10.] * 9,
                theory_normalized_period_slopes_per_v=[0.] * 3, source_records={'model': source_record},
                source_particle_id=1, time_of_birth_us=0.)
            profile = dict(native_validation_trajectory_profile_id='native', fixed_grid_l1_trajectory_profile_id='native',
                           maximum_leg_time_us=100., tbar_relative_change_absolute_floor_us_per_mm2=1e-6)
            screen = dict(probe_convergence_scale_factors=[1., 2., 4.], position_probe_mm=.1, angle_probe_rad=.1,
                          maximum_adjacent_gamma_change_degrees=.001, maximum_adjacent_relative_Tbar_change=.01,
                          target_gamma_degrees=90., maximum_gamma_target_residual_degrees=.01)
            model = {'mirror': {'theory_requirements': {'real_3d_l1_screen_profile': profile,
                'l1_screen_profile': screen, 'l0_acceptance_budget': {'minimum_mass_resolution': 1000.,
                'mirror_time_width_fraction': .1}}}, 'simion': {'trajectory_profiles': {'native': {}}}}
            prepared = dict(period_probe=period, model=model, proposal_record=source_record)
            field = dict(manifest={}, payload_records=[], field=dict(role='mrtof_paired_mirror_operating_field',
                mirror_voltages_v=[0., 1., 2., 3., 4.], geometry_record={},
                parent=dict(grid={}, pa={'path': 'unused'}, composition_receipt={}), refinement_windows=[]))
            class Session:
                artifact_run_dir = run
                result_dir = run / 'results'
                def declare_file(self, path, _role): return Path(path)
                def add_inputs(self, items): list(items)
            calls = []
            def probe(_session, *, label, probe, **_kwargs):
                calls.append(label)
                probe_path = run / (label + '.json')
                probe_path.write_text(json.dumps(probe), encoding='utf-8')
                lines = []
                for particle in probe['particles']:
                    if label == 'period':
                        energy = particle['target_energy_ev']
                        lines.append(f"MRTOF_MIRROR_PERIOD ion={particle['particle_id']} target_energy_ev={energy} "
                            f"period_us=10 turns=2 x_mm=0 y_mm=280 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1 "
                            f"reference_energy_ev={energy} launch_energy_ev={energy} nominal_readback_delta_ev=0 relativity=0")
                    else:
                        energy = particle['energy_ev']; direction = particle['direction_z']
                        x = particle['initial_x_mm']; alpha = particle['initial_alpha_rad']
                        for phase, turns in (('first_return', 1), ('full_return', 2)):
                            first = turns == 1
                            t = 5. if first else 10. + 3.*x*x + 12.*alpha*alpha
                            out_x = 2.*alpha if first else 0.
                            vx = -.5*x if first else 0.
                            vz = -direction if first else direction
                            lines.append(f"MRTOF_NATIVE_L1 ion={particle['particle_id']} phase={phase} "
                                f"direction_z={direction} probe_kind={particle['probe_kind']} energy_ev={energy} "
                                f"time_us={t:.17g} turns={turns} x_mm={out_x:.17g} y_mm=280 "
                                f"vx_mm_us={vx:.17g} vy_mm_us=0 vz_mm_us={vz} "
                                f"reference_energy_ev={energy} launch_energy_ev={energy} nominal_readback_delta_ev=0 relativity=0")
                lines.append(f"Fly completed. {len(probe['particles'])} splats")
                log = run / (label + '.log')
                log.write_text('\n'.join(lines), encoding='utf-8')
                return probe_path, log
            with (patch('msplatform.applications.mr_mirror_diagnostic._run_probe', side_effect=probe),
                  patch('msplatform.execution.stage_sources.declare_stage_payload', return_value=[])):
                result = _diagnostic_action(Session(), prepared=prepared, field=field,
                    stage={'limits': {'wall_clock_seconds': 60}}, sources={}, operation_ids=())
            self.assertEqual(result['status'], 'success', result['summary'])
            self.assertFalse(result['summary']['qualification_passed'])
            self.assertEqual(calls, ['period'] + [f'l1_e{e}_s{s}' for e in range(3) for s in range(3)])
            report = json.loads((run / 'results/native_three_energy_l1.json').read_text(encoding='utf-8'))
            self.assertTrue(report['complete'])
            self.assertEqual(len(report['reports']), 3)
            self.assertTrue(all(row['probe_convergence']['status'] == 'pass' for row in report['reports']))
            period_sha = file_record(run / 'period.json')['sha256'].upper()
            for label in calls[1:]:
                saved = json.loads((run / (label + '.json')).read_text(encoding='utf-8'))
                analysis = json.loads((run / 'results' / (label + '.json')).read_text(encoding='utf-8'))
                self.assertEqual(saved['source_period_probe_contract_sha256'], period_sha)
                self.assertEqual(analysis['source_native_l1_probe_contract_sha256'],
                                 file_record(run / (label + '.json'))['sha256'].upper())

    def test_native_wire_allows_builder_companion_restore_then_guards_flight(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            program_source = run/'program-source.lua'; program_source.write_text('program', encoding='utf-8')
            work = run/'simion'/'period'; program = work/'mirror_diagnostic.lua'
            fly2 = work/'mirror_diagnostic.fly2'; iob = work/'mirror_diagnostic.iob'
            wire = dict(materializations={str(fly2): 'particles'}, source_copies={str(program): str(program_source)},
                required_sources=[file_record(program_source, 'required_evidence')],
                built_companions=[str(program), str(fly2)], workbench=str(iob),
                build_arguments=['build'], verify_arguments=['verify'], fly_arguments=['fly'])
            class Session:
                run_dir = run
                input_dir = run/'inputs'
                log_dir = run/'logs'
                context = SimpleNamespace(tools={'simion': Path('inert')})
                def declare_file(self, path, _role): return Path(path)
                def add_inputs(self, items): list(items)
                def canonical_path(self, path): return Path(path).resolve()
                def run_process(self, name, **kwargs):
                    guards = {Path(row['path']) for row in kwargs['immutable_input_records']}
                    if name.endswith('_build'):
                        self.assert_not_held = program not in guards and fly2 not in guards
                        program.write_text('program', encoding='utf-8')
                        fly2.write_text('particles', encoding='utf-8')
                        iob.write_text('workbench', encoding='utf-8')
                    else:
                        self.assert_held = program in guards and fly2 in guards and iob in guards
                    self.log_dir.mkdir(exist_ok=True)
                    ordinal = {'period_build': 1, 'period_verify': 2, 'period_fly': 3}[name]
                    marker = {'period_build': 'REGIONAL_STATIC_TRACING_IOB=PASS',
                              'period_verify': 'REGIONAL_STATIC_TRACING_IOB_REOPEN=PASS',
                              'period_fly': 'MR_MIRROR_REGION_SELECTED slot=1'}[name]
                    (self.log_dir/f'operation_{ordinal:04d}.stdout.log').write_text(marker, encoding='utf-8')
            session = Session()
            import time
            with patch('msplatform.adapters.simion.oa_mr_trial.prepare_mirror_diagnostic_wire', return_value=wire) as prepare:
                probe_path, log = _run_probe(session, label='period', probe={'role': 'fixture'}, binding={},
                    trajectory={}, maximum_flight=1., limits={'wall_clock_seconds': 60},
                    deadline=time.monotonic()+60, operation_ids=('period_build','period_verify','period_fly'),
                    field_records=[])
            from msplatform.execution.resources import resource_path
            self.assertEqual(prepare.call_args.kwargs['native_run_path'], resource_path('native_run_path.lua'))
            self.assertTrue(session.assert_not_held)
            self.assertTrue(session.assert_held)
            self.assertTrue(probe_path.is_file())
            self.assertEqual(log.read_text(encoding='utf-8'), 'MR_MIRROR_REGION_SELECTED slot=1')

    def test_native_period_gate_failure_retains_result_and_stops_before_l1(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            class Session:
                artifact_run_dir = run
                result_dir = run / 'results'
                def declare_file(self, path, _role): return Path(path)
                def add_inputs(self, items): list(items)
            period = dict(particles=[{}], energy_centers_ev=[1., 2., 3.])
            model = {'mirror': {'theory_requirements': {
                'real_3d_l1_screen_profile': {'native_validation_trajectory_profile_id': 'native',
                                               'maximum_leg_time_us': 1.},
                'l1_screen_profile': {}, 'l0_acceptance_budget': {'minimum_mass_resolution': 1.,
                                                                   'mirror_time_width_fraction': 1.}}},
                'simion': {'trajectory_profiles': {'native': {}}}}
            prepared = dict(period_probe=period, model=model, proposal_record={})
            field = dict(manifest={}, payload_records=[], field=dict(role='mrtof_paired_mirror_operating_field',
                mirror_voltages_v=[0., 1., 2., 3., 4.], geometry_record={},
                parent=dict(grid={}, pa={'path': 'unused'}, composition_receipt={}), refinement_windows=[]))
            with (patch('msplatform.applications.mr_mirror_diagnostic._run_probe', return_value=(run/'probe', run/'log')) as probe,
                  patch('msplatform.adapters.simion.mirror_period_observations.read_period_events', return_value={}),
                  patch('msplatform.components.multi_reflection_tof.mirror_period_comparison.compare_period_events',
                        return_value={'simion_normalized_period_slopes_per_v': [0., 0., 2.]}),
                  patch('msplatform.components.multi_reflection_tof.mirror_l0.derive_mirror_l0_slope_tolerance_per_v',
                        return_value=1.),
                  patch('msplatform.execution.stage_sources.declare_stage_payload', return_value=[])):
                result = _diagnostic_action(Session(), prepared=prepared, field=field,
                    stage={'limits': {'wall_clock_seconds': 1}}, sources={}, operation_ids=())
            self.assertEqual(result['status'], 'failed')
            self.assertFalse(result['summary']['qualification_passed'])
            self.assertIn('period slopes', result['summary']['failure_reason'])
            self.assertTrue((run / 'results/mirror_real_field_period_comparison.json').is_file())
            probe.assert_called_once()

    def test_composition_action_uses_real_tiny_payload_and_keeps_field_unqualified(self):
        from tests.components.multi_reflection_tof.analysis.test_native_static_field_provider import PairedMirrorCompositionPlannerTest

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            members = PairedMirrorCompositionPlannerTest().members(root)
            for record in members['B']['source_records'].values():
                path = Path(record['path']); path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{}', encoding='utf-8')
            source_records = {name: file_record(Path(row['path']), 'required_evidence')
                              for name, row in members['B']['source_records'].items()}
            header = PaHeader(-2, 1, 100000., 3, 3, 3, 1, 1., 1., 1.)
            for index, group in enumerate('BCDE', 1):
                members[group]['source_records'] = copy.deepcopy(source_records)
                for label, record in members[group]['regional_pa_records'].items():
                    path = Path(record['path']); path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(header.pack() + struct.pack('<27d', *([float(index)] * 27)))
                    members[group]['regional_pa_records'][label] = file_record(path, 'solver_native_binary')
                for window in members[group]['refinement_windows']:
                    window['name'] = window['level_label']
            run = root / 'run'; run.mkdir()
            source = source_records['source_request']
            prepared = dict(members=members, voltages=[0., -5000., -2500., 3000., 6000.],
                response_record=source, proposal_record=source, source_record=source,
                geometry_record=source, sources={}, member_records={}, descriptors={},
                sidecars={group: {} for group in 'BCDE'})

            class Session:
                artifact_run_dir = run
                input_dir = run / 'inputs'
                context = SimpleNamespace(python_executable=Path('unused'))
                writers_stopped = True
                def declare_file(self, path, _role): return Path(path)
                def add_inputs(self, items): list(items)
                def add_input(self, _name, _record): pass
                def run_process(self, _name, **kwargs):
                    import json
                    plan = json.loads(Path(kwargs['arguments'][-1]).read_text(encoding='utf-8'))
                    compose_run(plan, run)

            with patch('msplatform.execution.stage_sources.declare_stage_payload', return_value=[]):
                result = _materialize_action(Session(), prepared=prepared, limits={}, code_records={})
            self.assertEqual(result['status'], 'success')
            self.assertFalse(result['summary']['fly_authorized'])
            self.assertFalse(result['summary']['qualification_passed'])
            output = Path(result['summary']['parent']['pa']['path']).read_bytes()
            self.assertAlmostEqual(struct.unpack_from('<d', output, len(header.pack()))[0], 2.3)
            manifest_path = run / 'run_manifest.json'
            manifest_path.write_text('{}', encoding='utf-8')
            manifest_record = file_record(manifest_path, 'required_evidence')
            field_path = run / 'results' / 'paired_mirror_operating_field.json'
            field_record = file_record(field_path, 'required_evidence')
            levels = [result['summary']['parent'], *result['summary']['refinement_windows']]
            output_records = [field_record, *(row[key] for row in levels for key in ('pa', 'composition_receipt'))]
            manifest = dict(project='multi_reflection_tof', outputs=output_records)
            with (patch('msplatform.applications.mr_mirror_diagnostic.registered_native_manifest_record',
                        return_value=manifest_record),
                  patch('msplatform.applications.mr_mirror_diagnostic.enter_native_stage',
                        return_value=(manifest_record, manifest, None, None, lambda *_args, **_kwargs: None)),
                  patch('msplatform.applications.mr_condition_sources.stage_output',
                        return_value=(field_record, result['summary'])), ExitStack() as held):
                reused = _hold_prepared_field(held, None, manifest_path=manifest_path, prepared=prepared)
                self.assertEqual(len(reused['payload_records']), 6)
                receipt_path = Path(levels[0]['composition_receipt']['path'])
                receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
                receipt['responses'][0]['coefficient'] += 1
                receipt_path.write_text(json.dumps(receipt), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'bounded receipt'):
                    _hold_prepared_field(held, None, manifest_path=manifest_path, prepared=prepared)

    def test_worker_rejects_unmanaged_launch_and_insufficient_budget_never_writes(self):
        with patch.dict('os.environ', {}, clear=True), self.assertRaisesRegex(ValueError, 'managed host grant'):
            _compose_worker(Path('unused.json'))
        prepared = {'members': {'B': {'regional_pa_records': {'parent': {'bytes': 100}}}},
                    'sidecars': {'B': {}}}
        stage = {'limits': {'compact_final_retained_bytes': 110, 'transient_run_directory_bytes': 200},
                 'runtime': {'materialization_overhead_bytes': 10}}
        with patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})):
            for budget in (109, 201, True):
                with self.subTest(budget=budget), self.assertRaisesRegex(ValueError, 'commitment'):
                    _publish_materialized_field(prepared, context=None, artifact_store=None,
                                                run_id='not-started', committed_new_bytes=budget)
            for bad_stage in (dict(stage, runtime={}),
                              dict(stage, limits=dict(stage['limits'], compact_final_retained_bytes=109))):
                with patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(bad_stage, {})):
                    with self.assertRaisesRegex(ValueError, 'commitment'):
                        _publish_materialized_field(prepared, context=None, artifact_store=None,
                                                    run_id='not-started', committed_new_bytes=110)
            with patch('msplatform.execution.inputs.resolve_python_module_sources',
                       side_effect=RuntimeError('budget admitted exactly once')):
                with self.assertRaisesRegex(RuntimeError, 'budget admitted exactly once'):
                    _publish_materialized_field(prepared, context=None, artifact_store=None,
                                                run_id='not-started', committed_new_bytes=110)

    def test_worker_rejects_a_plan_not_bound_by_its_managed_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / 'assets' / 'native_stage' / '00' / 'asset' / 'runs' / 'run'
            (run / 'inputs').mkdir(parents=True)
            plan = run / 'inputs' / 'paired_mirror_composition.json'
            plan.write_text('{}', encoding='utf-8')
            (run / 'run_config.json').write_text(json.dumps(dict(project='multi_reflection_tof',
                mode='paired_mirror_operating_field', run_id='run', inputs={})), encoding='utf-8')
            environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='fixture',
                               MASS_SPECTROMETRY_RUN_DIRECTORY=str(run),
                               MASS_SPECTROMETRY_ARTIFACT_ROOT=str(root))
            with (patch.dict('os.environ', environment),
                  patch('msplatform.execution.host_resource_python.ensure_heavy_entry'),
                  patch('msplatform.adapters.simion.mr_static_field.compose_run',
                        side_effect=AssertionError('unbound plan reached writer')),
                  self.assertRaisesRegex(ValueError, 'run identity differs')):
                _compose_worker(plan)

    def test_capacity_counts_only_one_output_set_and_its_surfaces(self):
        members = {'B': {'regional_pa_records': {'parent': {'bytes': 100}, 'window_0': {'bytes': 200}}}}
        self.assertEqual(_materialization_bytes(members, {'B': {'parent': {'bytes': 7}}}), 307)
        for surfaces in ({'B': {'unknown': {'bytes': 7}}}, {'B': {'parent': {'bytes': 0}}}):
            with self.assertRaises(ValueError):
                _materialization_bytes(members, surfaces)

    def test_explicit_source_and_grounded_bounded_voltage_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            records = {}
            for name in ('response_manifest', 'physical_model', 'exact_k_manifest'):
                path = Path(directory) / (name + '.json')
                path.write_text(name, encoding='utf-8')
                records[name] = file_record(path, 'required_evidence')
            proposal = dict(schema_version=1, role='mr_mirror_native_voltage_proposal',
                            **records, mirror_voltages_v=[0., -5., -2., 3., 6.])
            bounds = dict(lower=(-10., -10., -10., 4.), upper=(4., 4., 4., 10.))
            def validate(value):
                return _proposal_voltages(value, response_record=records['response_manifest'],
                    physical_record=records['physical_model'], exact_record=records['exact_k_manifest'], **bounds)
            self.assertEqual(validate(proposal), [0., -5., -2., 3., 6.])
            for bad_values in ([1., -5., -2., 3., 6.], [0., -5., -2., 3., 4.-1e-6],
                               [0., -5., -2., 3., float('nan')], [0., -5., -2., 3., True]):
                with self.subTest(values=bad_values), self.assertRaises(ValueError):
                    validate(dict(proposal, mirror_voltages_v=bad_values))
            for key in records:
                altered = copy.deepcopy(proposal)
                altered[key]['sha256'] = '0' * 64
                with self.subTest(source=key), self.assertRaises(ValueError):
                    validate(altered)
            with self.assertRaises(ValueError):
                validate(dict(proposal, qualification_passed=True))


if __name__ == '__main__':
    unittest.main()
