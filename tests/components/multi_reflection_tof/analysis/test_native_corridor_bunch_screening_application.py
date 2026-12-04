"""Software dispatch and read-only recovery of the actual screening consumer."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import mr_bunch_screening as screening
from msplatform.io.manifest_records import file_record


class ScreeningApplicationTests(unittest.TestCase):
    def test_scientific_selection_preserves_authorities_and_refuses_drift(self):
        from msplatform.io.file_identity import file_sha256
        with TemporaryDirectory() as temporary, ExitStack() as patches:
            root = Path(temporary)
            for name in ('workpoint/inputs', 'workpoint/results', 'source/results', 'screen/inputs'):
                (root/name).mkdir(parents=True, exist_ok=True)
            def write(path, value):
                path.write_text(json.dumps(value), encoding='utf-8')
                return path
            contract = write(root/'workpoint/inputs/contract.json', dict(accelerator=dict(focus_y_anchor=dict(project_y_mm=10))))
            oa = write(root/'oa.json', {})
            provider = write(root/'provider.json', {})
            binding = write(root/'binding.json', {})
            variation = write(root/'variation.json', {})
            source = write(root/'source/results/bunch_source_receipt.json', dict(particle_count=100,
                cohort_role='formal_volume', source_y_offset_mm=2,
                nominal_center_state=dict(position_workbench_mm=[0, 12, 0])))
            source_manifest = write(root/'source/run_manifest.json', dict(outputs=[file_record(source)]))
            handoff = write(root/'workpoint/results/best_physical_workpoint_handoff.json', dict(
                role='mrtof_best_physical_workpoint_handoff', status='within_tolerance',
                qualification='workpoint_bunch_screening_authorized', selected_workpoint=dict(voltages_v=[1, 2, 3, 4])))
            manifest = write(root/'workpoint/run_manifest.json', dict(project='multi_reflection_tof',
                mode='downstream_fixed_grid_workpoint_iteration', status='success', outputs=[file_record(handoff)]))
            config = dict(inputs=dict(contract=str(contract)), parameters=dict(corridor_field='comsol_static_scalar_v'))
            write(root/'workpoint/run_config.json', config)
            center_config = dict(inputs=dict(accelerator_component_contract=str(oa), terminal_time_mirror_voltage_variation=str(variation)),
                parameters=dict(accelerator_geometry_profile_id='original-profile'))
            selected = dict(manifest=str(manifest), materialization_path=str(binding), config=center_config,
                materialization=dict(field_binding=dict(path=str(binding), mode='comsol_static_scalar_v')))
            problem = dict(geometry='original geometry', mirror='original mirror', stripe='original stripe',
                accelerator_provider_receipt=str(provider), contract_sha256=file_sha256(contract),
                trajectory_profile='original trajectory', trajectory_step_scale=2, source_y_offset_mm=2)
            verify = patches.enter_context(patch.object(screening.admission, 'verify_run_manifest'))
            patches.enter_context(patch.object(screening.admission, 'selected_static_center', return_value=selected))
            patches.enter_context(patch.object(screening.admission, 'static_center_problem', return_value=problem))
            field = patches.enter_context(patch.object(screening.admission, 'validate_static_field'))
            session = SimpleNamespace(input_dir=root/'screen/inputs', context=SimpleNamespace(workspace=root), declare_file=lambda p, r: p)
            arguments = dict(WorkpointRunPath=str(root/'workpoint'), BunchSourceReceiptPath=str(source),
                CompositionPlanPath=str(oa), CohortParticleCount=100, RunId='20261203_120000__sim__simion__screen')
            before = {p: p.read_bytes() for p in (manifest, source_manifest, handoff, source, contract, binding)}
            admitted = screening._admit(arguments, session)
            self.assertEqual(verify.call_args_list[0].kwargs['require_status'], 'success')
            with patch.object(screening.admission, 'verify_run_manifest', side_effect=ValueError('Run manifest status is checkpoint')):
                with self.assertRaisesRegex(ValueError, 'checkpoint'):
                    screening._admit(arguments, session)
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            child = admitted['child']
            for key, value in dict(stripe1_voltage_v=1, stripe2_voltage_v=2, prism1_voltage_v=3, prism2_voltage_v=4,
                    accelerator_geometry_profile_id='original-profile', trajectory_step_scale=2,
                    field_binding_path=str(binding), mirror_voltage_variation_path=str(variation), contract_path=str(contract),
                    accelerator_provider_receipt_path=str(provider), bunch_particle_id_min=1, bunch_particle_id_max=100).items():
                self.assertEqual(child[key], value)
            self.assertNotIn('native_runtime_checkpoint', child)
            self.assertNotIn('native_system_runtime_bundle_path', child)
            self.assertEqual(field.call_args.args[2], str(variation))
            self.assertIn((('accelerator_component_contract', oa),), [c.kwargs.get('consumed_inputs') for c in verify.call_args_list])
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            for broken in (dict(config, parameters=dict(corridor_field='native_static_pa')),
                    dict(config, parameters=dict(corridor_field='comsol_static_scalar_v'))):
                # Both field representations use the same frozen contract hash guard.
                write(root/'workpoint/run_config.json', broken)
                problem['contract_sha256'] = '0'*64
                with self.assertRaisesRegex(ValueError, 'physical-problem identity'):
                    screening._admit(arguments, session)
            problem['contract_sha256'] = file_sha256(contract)
            center_config['inputs'].pop('accelerator_component_contract')
            with self.assertRaisesRegex(ValueError, 'complete frozen OA authority'):
                screening._admit(arguments, session)
            historical = screening._admit(dict(arguments, InitialCohortRunPath=str(root/'workpoint')), session)
            self.assertNotIn('accelerator_component_contract_path', historical['child'])

    def test_checkpoint_admission_option_is_not_supported(self):
        store = object()
        with patch.object(screening, 'current_managed_native_store', return_value={'store': store}):
            with self.assertRaisesRegex(ValueError, 'Unknown screening arguments: AllowCheckpointWorkpoint'):
                screening.execute_screening(None, artifact_store=store, run_id='screen',
                    arguments={'RunId': 'screen', 'AllowCheckpointWorkpoint': True},
                    policy={}, retention={}, limits={}, committed_new_bytes=1)

    def test_population_and_time_step_admission(self):
        for purpose, count in (('', 100), ('', 1000), ('focus_z', 3), ('slow_energy', 3), ('controlled_aberration', 13)):
            self.assertEqual(screening._options(dict(DiagnosticPurpose=purpose, CohortParticleCount=count)), (purpose, count, None))
        for arguments in (dict(CohortParticleCount=True), dict(CohortParticleCount=13),
                dict(DiagnosticPurpose='focus_z', CohortParticleCount=100),
                dict(DiagnosticPurpose='controlled_aberration', FocusDiagnosticOnly=True),
                dict(TrajectoryStepScaleOverride=0), dict(TrajectoryStepScaleOverride=float('nan'))):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                screening._options(arguments)

    def test_revision_and_old_powershell_route_are_closed(self):
        from msplatform.applications.mr_condition_execution import _run_store_child
        self.assertEqual(screening.cohort_run_id('20261203_120000__sim__simion__screen__r02', 100),
            '20261203_120000__sim__simion__screen-n100-static__r02')
        store = object()
        with patch('msplatform.applications.mr_condition_execution.current_managed_native_store', return_value={'store': store}):
            with self.assertRaisesRegex(ValueError, 'application owner'):
                _run_store_child(None, artifact_store=store,
                    script_name='run_native_corridor_bunch_screening.ps1', mode='mr_bunch_screening',
                    run_id='unused', arguments={}, policy={}, retention={}, limits={}, committed_new_bytes=1)

    def test_verifier_keeps_strict_new_owner_and_exact_historical_pairs(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)/'manifest.json'
            for owner, mode, accepted in (('instrument_assembly', 'oa_mr', True),
                    ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial', True),
                    ('multi_reflection_tof', 'oa_mr', False),
                    ('instrument_assembly', 'finite_3d_two_prism_voltage_trial', False)):
                path.write_text(json.dumps(dict(project=owner, mode=mode)))
                with patch.object(screening.admission, 'verify_run_manifest') as verify:
                    if accepted:
                        screening._verify(path, 'success', 'oa_mr', historical=True)
                        self.assertEqual(verify.call_args.kwargs['require_project'], owner)
                        self.assertEqual(verify.call_args.kwargs['require_mode'], mode)
                    else:
                        with self.assertRaises(ValueError):
                            screening._verify(path, 'success', 'oa_mr', historical=True)
                        verify.assert_not_called()
            with patch.object(screening.admission, 'verify_run_manifest') as verify:
                screening._verify(path, 'success', 'oa_mr')
                self.assertEqual(verify.call_args.kwargs['require_project'], 'instrument_assembly')

    def _measure(self, *, reuse=False, failed=False, bad_cohort=False):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ('inputs', 'results', 'cohort/results', 'source/results'):
                (root/name).mkdir(parents=True, exist_ok=True)
            source = root/'source/results/bunch_source_receipt.json'
            source.write_text(json.dumps(dict(mother_particle_count=1000, particle_states_sha256='a'*64)))
            summary_path = root/'cohort/summary.json'
            summary_path.write_text(json.dumps(dict(source_particle_count=99 if bad_cohort else 100,
                stripe_biases_v=[1, 2], prism_voltages_v=[3, 4], accelerator_pulse=dict(mode='static'),
                source_cohort=dict(mother_particle_count=1000, selection=dict(parent_particle_states_sha256='a'*64)))))
            gate = root/'cohort/results/bunch_collection_gate.json'
            gate.write_text(json.dumps(dict(hard_stop=False, observed_unknown_count=7)))
            manifest = root/'cohort/run_manifest.json'
            manifest.write_text(json.dumps(dict(outputs=[file_record(gate)], project='instrument_assembly', mode='oa_mr')))
            session = SimpleNamespace(artifact_run_dir=root, input_dir=root/'inputs', result_dir=root/'results',
                context=SimpleNamespace(workspace=root), declare_file=lambda path, role: path, add_input=lambda *a: None)
            child = dict(run_id='20261203_120000__sim__simion__screen-n100-static',
                stripe1_voltage_v=1, stripe2_voltage_v=2, prism1_voltage_v=3, prism2_voltage_v=4,
                native_family_manifest=file_record(manifest))
            admitted = dict(purpose='', count=100, voltages=[1, 2, 3, 4], static=False,
                selected=None, binding=None, source=source, initial=manifest.parent if reuse else None, child=child)
            originals = {path: path.read_bytes() for path in (source, summary_path, gate, manifest)}
            store, context = object(), object()
            with ExitStack() as stack:
                stack.enter_context(patch.object(screening, '_admit', return_value=admitted))
                stack.enter_context(patch.object(screening, '_verify'))
                stack.enter_context(patch('msplatform.applications.mr_workpoint_audit._hold_trial_sources'))
                stack.enter_context(patch.object(screening, 'result', side_effect=lambda s, summary, status: dict(status=status, summary=summary)))
                execute = stack.enter_context(patch('msplatform.applications.oa_mr.execute', return_value=dict(
                    status='failed' if failed else 'success', manifest=file_record(manifest))))
                if failed or bad_cohort:
                    with self.assertRaises(ValueError):
                        screening._measure(session, arguments=dict(WorkpointRunPath=str(root), BunchSourceReceiptPath=str(source)),
                            context=context, artifact_store=store)
                    self.assertFalse((root/'results/bunch_screening_result.json').exists())
                else:
                    value = screening._measure(session, arguments=dict(WorkpointRunPath=str(root), BunchSourceReceiptPath=str(source)),
                        context=context, artifact_store=store)
                    self.assertEqual(value['status'], 'success')
                    self.assertEqual(value['summary']['cohort_collection_gate']['observed_unknown_count'], 7)
                if reuse:
                    execute.assert_not_called()
                else:
                    self.assertIs(execute.call_args.kwargs['artifact_store'], store)
                    self.assertIs(execute.call_args.kwargs['context'], context)
                    request = json.loads(Path(execute.call_args.args[0].request['path']).read_text())
                    self.assertEqual(request, child)
                self.assertEqual(originals, {path: path.read_bytes() for path in originals})

    def test_direct_typed_cohort_uses_same_store_and_bound_family(self):
        self._measure()

    def test_native_screening_family_must_match_the_workpoint_input(self):
        from msplatform.applications.mr_screening_admission import bound_native_family

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            producer = root / 'family.json'
            producer.write_text('{"family": "original"}', encoding='utf-8')
            record = file_record(producer)
            workpoint = root / 'run_manifest.json'
            workpoint.write_text(json.dumps({'inputs': {'native_family_manifest': record}}), encoding='utf-8')
            self.assertEqual(bound_native_family(workpoint, record), record)
            with self.assertRaisesRegex(ValueError, 'different native family'):
                bound_native_family(workpoint, dict(record, sha256='0'*64))
            producer.write_text('{"family": "changed"}', encoding='utf-8')
            with self.assertRaises((ValueError, AssertionError)):
                bound_native_family(workpoint, record)

    def test_verified_initial_cohort_is_read_without_reflight(self):
        self._measure(reuse=True)

    def test_failed_flight_does_not_publish_screening(self):
        self._measure(failed=True)

    def test_wrong_population_does_not_publish_screening(self):
        self._measure(bad_cohort=True)



if __name__ == '__main__':
    unittest.main()
