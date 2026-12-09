from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_flight as app
from msplatform.inputs.oa_focus_request import FocusFlightRequest
from msplatform.compute.api import calculate
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.applications.oa_focus_model import prepare_focus_design

ROOT = Path(__file__).resolve().parents[4]
PROJECT = ROOT/'src/msplatform/components/orthogonal_accelerator'


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf8')
    return path


class FocusFlightCalculationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        campaign = json.loads((PROJECT/'config/two_zone_component_focus_campaign.json').read_text(encoding='utf8'))
        release = write(self.root/'release.json', campaign['release_spec'])
        request = write(self.root/'request.json', dict(schema_version=1,
            role='orthogonal_accelerator_component_focus_request', consumer_project_id='multi_reflection_tof',
            geometry_profile_id=campaign['geometry_profile_id'],
            time_focus=dict(final_energy_per_charge_v=4371.2351565, focus_plane_offset_from_exit_mm=0.0,
                gap1_voltage_drop_bounds_v=[100.0,1500.0]),
            numerics=dict(campaign['numerics'], mesh_mm_per_gu=[0.25,0.25,0.1]),
            acceptance=campaign['acceptance'], simion_projection=campaign['simion_projection']))
        compiled = prepare_focus_design(request, release)
        campaign_path = write(self.root/'campaign.json', compiled['campaign'])
        pa = self.root/'pa-source'; (pa/'results').mkdir(parents=True)
        controller = self.root/'private-runtime/orthogonal_accelerator_focus.pa0'
        controller.parent.mkdir()
        members = []
        for index in range(compiled['pa_plan']['electrode_count']+1):
            path = controller.parent/f'orthogonal_accelerator_focus.pa{index}'
            path.write_bytes(b'INERT_NOT_NATIVE')
            members.append(dict(name=path.name, bytes=path.stat().st_size))
        generation = self.root/'generation'; generation.mkdir()
        checkpoint = write(pa/'results/accelerator_runtime_checkpoint.json', dict(
            directory=str(controller.parent), cache_key='key', generation_sha256='generation', members=members))
        result = write(pa/'results/component_focus_pa_result.json', dict(
            role='orthogonal_accelerator_component_focus_pa_result', status='published', action_required='complete',
            cache_key='key', generation_sha256='generation', generation_directory=str(generation),
            runtime_controller_path=str(controller), runtime_checkpoint_path=str(checkpoint)))
        plan = write(pa/'results/component_focus_pa_plan.json', compiled['pa_plan'])
        contract = pa/'inputs/component_contract.json'; contract.parent.mkdir()
        contract.write_bytes((PROJECT/'component_contract.json').read_bytes())
        config = write(pa/'run_config.json', dict(schema_version=1, run_id=pa.name,
            project='orthogonal_accelerator', mode='component_focus_pa_build'))
        manifest = write(pa/'run_manifest.json', dict(schema_version=1, run_id=pa.name, status='success',
            project='orthogonal_accelerator', mode='component_focus_pa_build',
            run_config=file_record(config), inputs=dict(component_contract=file_record(contract)),
            outputs=[file_record(p) for p in (checkpoint, result, plan)]))
        self.request = FocusFlightRequest(file_record(manifest), controller, file_record(campaign_path), file_record(release))
        self.store = SimpleNamespace(root=self.root/'store')

    def test_exact_recorded_parent_and_original_release_admission(self):
        with ExitStack() as stack:
            parent, controller, campaign, release, records = app._admit(stack, self.request)
            self.assertEqual(parent, Path(self.request.pa_build_manifest['path']))
            self.assertEqual(controller, self.request.runtime_controller)
            self.assertEqual(json.loads(release.read_text())['particle_count'], 100)
            self.assertEqual(len(records), 7)
            self.assertTrue(campaign.is_file())

    def test_wrong_parent_tamper_pending_and_runtime_identity_fail_closed(self):
        manifest = Path(self.request.pa_build_manifest['path'])
        original = manifest.read_bytes()
        for mutation, message in ((dict(mode='wrong'), 'manifest mode'), (dict(status='failed'), 'neither successful')):
            value = json.loads(original); value.update(mutation); write(manifest, value)
            request = replace(self.request, pa_build_manifest=file_record(manifest))
            with ExitStack() as stack, self.assertRaisesRegex((ValueError, AssertionError), message):
                app._admit(stack, request)
        manifest.write_bytes(original)
        with ExitStack() as stack, self.assertRaisesRegex((ValueError, AssertionError), 'SHA-256 changed'):
            app._admit(stack, replace(self.request, campaign=dict(self.request.campaign, sha256='0'*64)))
        journal = manifest.parent/'.run_terminal_publication.json'; journal.write_text('{}')
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, 'publication is incomplete'):
            app._admit(stack, self.request)
        journal.unlink()
        self.request.runtime_controller.write_bytes(b'wrong size')
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, 'size differs'):
            app._admit(stack, self.request)

    def test_relative_source_record_is_not_resolved_from_ambient_directory(self):
        with ExitStack() as stack,self.assertRaisesRegex(ValueError,'absolute recorded path'):
            app._admit(stack, replace(self.request, campaign=dict(self.request.campaign, path='campaign.json')))

    def test_current_same_store_submission_has_one_fixed_operation(self):
        selected_manifest = Path(self.request.pa_build_manifest['path'])
        producer = self.store.root/'assets/native_stage/aa/focus-bank/runs'/'prepared-focus'
        inputs, results = producer/'inputs', producer/'results'
        family = inputs/'focus_runtime'
        family.mkdir(parents=True)
        results.mkdir()
        parent = json.loads(selected_manifest.read_text())
        source_result = json.loads((selected_manifest.parent/'results/component_focus_pa_result.json').read_text())
        plan = json.loads((selected_manifest.parent/'results/component_focus_pa_plan.json').read_text())
        plan_path = write(results/'component_focus_pa_plan.json', plan)
        contract_path = inputs/'component_contract.json'
        contract_path.write_bytes(Path(parent['inputs']['component_contract']['path']).read_bytes())
        members = []
        for index in range(plan['electrode_count'] + 1):
            old = self.request.runtime_controller.parent/f'orthogonal_accelerator_focus.pa{index}'
            new = family/old.name
            new.write_bytes(old.read_bytes())
            members.append(file_record(new, 'solver_native_binary'))
        controller = family/'orthogonal_accelerator_focus.pa0'
        checkpoint = write(results/'accelerator_runtime_checkpoint.json', dict(
            schema_version=2, role='orthogonal_accelerator_shared_runtime_checkpoint', status='prepared',
            directory=str(family), cache_key=source_result['cache_key'], generation_sha256=source_result['generation_sha256'],
            controller_refine='solutions={0}', response_refine_performed=False, published_native_members_opened=False,
            members=[dict(name=Path(record['path']).name, bytes=record['bytes'], sha256=record['sha256'])
                     for record in members]))
        pa_result = write(results/'component_focus_pa_result.json',
                          dict(source_result, runtime_controller_path=str(controller), runtime_checkpoint_path=str(checkpoint)))
        parent.update(run_id=producer.name, run_config=file_record(write(producer/'run_config.json', dict(
            schema_version=1, run_id=producer.name, project=parent['project'], mode=parent['mode']))))
        parent['outputs'] = [file_record(path, 'required_evidence') for path in (pa_result, plan_path, checkpoint)]
        parent['inputs'] = dict(component_contract=file_record(contract_path),
                                **{f'focus_runtime_pa{i}': record for i, record in enumerate(members)})
        manifest = write(producer/'run_manifest.json', parent)
        request = replace(self.request, pa_build_manifest=file_record(manifest), runtime_controller=controller)
        context = SimpleNamespace(workspace=self.root, python_executable=Path('python'), tools={'simion': Path('simion')})
        stage = dict(limits=dict(transient_run_directory_bytes=1048576), artifact_retention={})
        held = []

        @contextmanager
        def prove_original(store, record):
            self.assertIs(store, self.store)
            self.assertEqual(Path(record['path']), manifest)
            def hold(records, **_):
                for record in records:
                    verify_record('fixture held producer', record)
                    held.append(record['path'])
            yield parent, hold

        action_root = self.root/'foreign cwd'/'private stage'
        native_work = self.store.new_work()
        self.addCleanup(self.store.discard_work, native_work)
        outputs, source_inputs, accounted = {}, {}, []
        session = SimpleNamespace(input_dir=action_root/'inputs', artifact_run_dir=action_root,
            result_dir=action_root/'results', log_dir=action_root/'logs',
            add_input=source_inputs.__setitem__, canonical_path=Path,
            native_work_directory=lambda: native_work,
            declare_file=lambda path, role: outputs.setdefault(str(path), role) and path,
            _account_store_growth=lambda primary: accounted.append(primary))

        def inert_fly(active_session, *, arguments, source_records, **_):
            self.assertIs(active_session, session)
            runtime = arguments['RuntimeControllerPath']
            self.assertEqual(runtime.parent, session.input_dir/'focus_flight_runtime')
            self.assertNotEqual(runtime, controller)
            self.assertEqual(runtime.read_bytes(), controller.read_bytes())
            self.assertEqual(runtime.with_suffix('.pa1').read_bytes(), controller.with_suffix('.pa1').read_bytes())
            # The disposable vendor copy can be written without touching producer or its guards.
            runtime.write_bytes(b'VENDOR_WRITE')
            self.assertEqual(controller.read_bytes(), b'INERT_NOT_NATIVE')
            self.assertFalse(any(str(runtime.parent) in record['path'] for record in source_records))
            wire = arguments['EventsWire']
            self.assertEqual(wire, native_work/'events.csv')
            self.assertFalse(wire.is_relative_to(action_root))
            self.assertFalse(wire.exists())
            summary = write(action_root/'summary.json', dict(status='candidate_complete'))
            observations = write(session.result_dir/'focus_observations.parquet', dict(inert=True))
            receipt = write(session.log_dir/'focus_fly_process.json', dict(inert=True))
            stderr = write(session.log_dir/'focus.stderr.log', dict(inert=True))
            write(action_root/'results/action_publication.json',
                  dict(role='oa_focus_action_publication', outputs=list(map(str,
                        (summary, observations, receipt, stderr)))))

        def submit_action(_context, **kwargs):
            return kwargs['action'](session)

        with (
            patch.object(app, 'read_stage_policy', return_value=(stage, {})),
            patch.object(app, 'guard_store_manifests', return_value=nullcontext()),
            patch('msplatform.execution.native_source_guard.guard_ready_store_evidence', side_effect=prove_original),
            patch.object(app, 'run_managed_stage', side_effect=submit_action) as submit,
            patch.object(app, '_run_native_flight', side_effect=inert_fly) as fly,
        ):
            result = calculate(request, context=context, artifact_store=self.store, run_id='exact-label')
            self.assertEqual(result['status'], 'success')
            args = submit.call_args.kwargs
            self.assertIs(args['artifact_store'], self.store)
            self.assertEqual(args['descriptor']['mode'], 'component_focus_flight')
            self.assertEqual(args['expected_operation_ids'], ['action'])
            self.assertEqual(fly.call_args.kwargs['arguments']['FieldMode'], 'native')
            self.assertEqual(fly.call_args.kwargs['arguments']['RunId'], 'exact-label')
            script_path = Path(args['action'].keywords['script']).resolve(strict=True)
            self.assertEqual(script_path.parts[-3:],
                ('applications', 'resources', 'component_focus_flight_action.ps1'))
            self.assertEqual([source_inputs[f'focus_runtime_source_pa{i}'] for i in range(len(members))], members)
            self.assertEqual(len(accounted), len(members))
            self.assertTrue(all(outputs[str(session.input_dir/'focus_flight_runtime'/Path(record['path']).name)]
                                == 'solver_native_binary' for record in members))
            self.assertTrue(all(record['path'] in held for record in members))
            controller.with_suffix('.pa1').write_bytes(b'INERT_CORRUPTED!')
            self.assertEqual(controller.with_suffix('.pa1').stat().st_size, members[1]['bytes'])
            with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
                calculate(request, context=context, artifact_store=self.store, run_id='must-not-start')
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(fly.call_count, 1)
        with self.assertRaisesRegex(ValueError, 'field_mode'):
            calculate(replace(request, field_mode='three_zone'), context=context,
                                   artifact_store=self.store, run_id='bad')

    def test_unknown_inner_fly_stop_marks_the_existing_store_owner(self):
        for started in (False, True):
            with self.subTest(started=started):
                work = self.store.new_work()
                self.addCleanup(self.store.discard_work, work)
                observed_uncertainty = []
                session = SimpleNamespace(artifact_run_dir=self.root/'empty run', log_dir=self.root/'empty logs',
                    add_input=lambda *_: None, native_work_directory=lambda: work,
                    mark_native_work_writer_uncertain=observed_uncertainty.append)

                def fail_before_publication(_session, *, arguments, **_kwargs):
                    self.assertEqual(arguments['EventsWire'], work/'events.csv')
                    if started:
                        (work/'fly-writer-active').touch()
                    raise RuntimeError('inert Fly failure')

                with (patch.object(app, '_copy_focus_flight_runtime', return_value=work/'fixture.pa0'),
                      patch.object(app, '_run_native_flight', side_effect=fail_before_publication)):
                    with self.assertRaisesRegex(RuntimeError, 'inert Fly failure'):
                        app._execute(session, arguments={}, limits={}, records=[{}], script=Path('fixture.ps1'),
                                     launcher_record={}, implementation_records=[], runtime_records=[])
                self.assertEqual(observed_uncertainty, [True] if started else [])

    def test_both_real_controllers_use_public_named_flight_without_old_dispatch(self):
        for name in ('oa_focus_adjustment.py','oa_focus_field_contrast.py'):
            source=(ROOT/'src/msplatform/applications'/name).read_text()
            self.assertIn('result = evaluate(FocusFlightRequest' if name=='oa_focus_adjustment.py' else 'result=evaluate(FocusFlightRequest',source)
            self.assertNotIn('msplatform.workflows.oa_focus_component',source)
        for name in ('component_focus_fast_adjust_action.ps1','component_focus_field_contrast_action.ps1'):
            self.assertFalse((ROOT/'src/msplatform/workflows/resources'/name).exists())
        import importlib.util
        retired_module = 'msplatform.workflows.oa_focus_component'
        try:
            retired_spec = importlib.util.find_spec(retired_module)
        except ModuleNotFoundError as error:
            if error.name not in {'msplatform', 'msplatform.workflows', retired_module}:
                raise
            retired_spec = None
        self.assertIsNone(retired_spec)


class FocusFlightActionPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_flight_owner_freezes_launcher_and_atoms_transport_with_exact_native_argv(self):
        session = SimpleNamespace(input_dir=self.root/'inputs', run_dir=self.root,
            artifact_run_dir=self.root, result_dir=self.root/'results', log_dir=self.root/'logs',
            run_config=self.root/'run_config.json', context=SimpleNamespace(powershell_executable=Path('pwsh')))
        session.input_dir.mkdir()
        inputs = {}
        session.add_input = inputs.__setitem__
        session.declare_file = lambda path, role: path
        calls = []
        session.run_process = lambda *args, **kwargs: calls.append((args, kwargs))
        script = ROOT/'src/msplatform/applications/resources/component_focus_flight_action.ps1'
        record = file_record(script, 'required_evidence')
        app._run_native_flight(session, script=script, arguments=dict(RunId='exact', FieldMode='zone1_ideal'),
            limits={'wall_clock_seconds':10}, source_records=[], role='SIMION', launcher_record=record)
        frozen = session.input_dir/script.name
        self.assertEqual(frozen.read_bytes(), script.read_bytes())
        self.assertEqual(calls[0][0], ('action',))
        argv = calls[0][1]['arguments']
        self.assertEqual(argv[argv.index('-File')+1], str(script))
        self.assertEqual(argv[argv.index('-FieldMode')+1], 'zone1_ideal')
        self.assertIn(record, calls[0][1]['immutable_input_records'])
        transport = session.input_dir/'action_transport.json'
        self.assertEqual(argv[argv.index('-PackagePath')+1], str(transport))
        expected = dict(schema_version=1, role='oa_focus_store_action_transport', package=dict(
            run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
            input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
            run_config=str(session.run_config), summary=str(session.run_dir/'summary.json')))
        expected_bytes = (json.dumps(expected, indent=2, ensure_ascii=False)+'\n').encode('utf-8')
        self.assertEqual(transport.read_bytes(), expected_bytes)
        self.assertEqual(inputs['action_transport'], file_record(transport, 'required_evidence'))
        self.assertIn(inputs['action_transport'], calls[0][1]['immutable_input_records'])
        self.assertIs(calls[0][1]['run_in_native_work'], True)

        frozen.unlink()
        del inputs['action_transport']
        from os import replace as real_replace
        def fail_transport_replace(source, destination):
            if destination == transport:
                self.assertEqual(Path(source).parent, transport.parent)
                self.assertEqual(Path(source).read_bytes(), expected_bytes)
                raise OSError('injected transport publish error')
            return real_replace(source, destination)
        with patch('msplatform.execution.recorded_file_removal.os.replace', side_effect=fail_transport_replace):
            with self.assertRaisesRegex(OSError, 'transport publish error'):
                app._run_native_flight(session, script=script, arguments={}, limits={}, source_records=[],
                                       role='SIMION', launcher_record=record)
        self.assertEqual(transport.read_bytes(), expected_bytes)
        self.assertNotIn('action_transport', inputs)
        self.assertEqual(list(transport.parent.glob('.action_transport.json.*')), [])
        self.assertEqual(len(calls), 1)
        frozen.unlink()
        with self.assertRaisesRegex(ValueError, 'launcher differs'):
            app._run_native_flight(session, script=script, arguments={}, limits={}, source_records=[], role='SIMION',
                launcher_record=dict(record, sha256='0'*64))
        self.assertEqual(len(calls), 1)

if __name__ == '__main__':
    unittest.main()
