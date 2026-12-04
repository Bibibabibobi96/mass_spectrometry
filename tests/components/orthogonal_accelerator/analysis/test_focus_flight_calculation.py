from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_flight as app
from msplatform.compute.oa_focus import calculate_focus_flight
from msplatform.inputs.oa_focus_request import FocusFlightRequest
from msplatform.compute.api import calculate
from msplatform.io.manifest_records import file_record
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
            app._hold(stack,dict(self.request.campaign,path='campaign.json'))

    def test_current_same_store_submission_has_one_fixed_operation(self):
        context = SimpleNamespace(workspace=self.root, python_executable=Path('python'), tools={'simion': Path('simion')})
        stage = dict(limits=dict(transient_run_directory_bytes=100), artifact_retention={})
        with patch.object(app, 'read_stage_policy', return_value=(stage, {})), \
             patch.object(app, 'run_managed_stage', return_value={'status':'success'}) as submit:
            result = calculate(self.request, context=context, artifact_store=self.store, run_id='exact-label')
        self.assertEqual(result['status'], 'success')
        args = submit.call_args.kwargs
        self.assertIs(args['artifact_store'], self.store)
        self.assertEqual(args['descriptor']['mode'], 'component_focus_flight')
        self.assertEqual(args['expected_operation_ids'], ['action'])
        self.assertEqual(args['action'].keywords['arguments']['FieldMode'], 'native')
        self.assertEqual(args['action'].keywords['arguments']['RunId'], 'exact-label')
        self.assertIn('adapters/simion/resources/component_focus_flight_action.ps1', str(args['action'].keywords['script']).replace('\\','/'))
        with self.assertRaisesRegex(ValueError, 'field_mode'):
            calculate_focus_flight(replace(self.request, field_mode='three_zone'), context=context, artifact_store=self.store, run_id='bad')

    def test_real_adapter_freezes_exact_launcher_and_keeps_native_argv(self):
        from msplatform.adapters.simion import oa_focus_flight as adapter
        session = SimpleNamespace(input_dir=self.root/'inputs', run_dir=self.root,
            artifact_run_dir=self.root, result_dir=self.root/'results', log_dir=self.root/'logs',
            run_config=self.root/'run_config.json', context=SimpleNamespace(powershell_executable=Path('pwsh')))
        session.input_dir.mkdir()
        session.add_input = lambda *args: None
        session.declare_file = lambda path, role: path
        calls = []
        session.run_process = lambda *args, **kwargs: calls.append((args, kwargs))
        script = adapter.native_resource()
        record = file_record(script, 'required_evidence')
        adapter.fly(session, script=script, arguments=dict(RunId='exact', FieldMode='zone1_ideal'),
            limits={'wall_clock_seconds':10}, source_records=[], role='SIMION', launcher_record=record)
        frozen = session.input_dir/script.name
        self.assertEqual(frozen.read_bytes(), script.read_bytes())
        self.assertEqual(calls[0][0], ('action',))
        argv = calls[0][1]['arguments']
        self.assertEqual(argv[argv.index('-File')+1], str(script))
        self.assertEqual(argv[argv.index('-FieldMode')+1], 'zone1_ideal')
        self.assertIn(record, calls[0][1]['immutable_input_records'])
        frozen.unlink()
        with self.assertRaisesRegex(ValueError, 'launcher differs'):
            adapter.fly(session, script=script, arguments={}, limits={}, source_records=[], role='SIMION',
                launcher_record=dict(record, sha256='0'*64))
        self.assertEqual(len(calls), 1)

    def test_both_real_controllers_use_public_named_flight_without_old_dispatch(self):
        for name in ('oa_focus_adjustment.py','oa_focus_field_contrast.py'):
            source=(ROOT/'src/msplatform/applications'/name).read_text()
            self.assertIn('result = evaluate(FocusFlightRequest' if name=='oa_focus_adjustment.py' else 'result=evaluate(FocusFlightRequest',source)
            self.assertNotIn('msplatform.workflows.oa_focus_component',source)
        for name in ('component_focus_fast_adjust_action.ps1','component_focus_field_contrast_action.ps1'):
            self.assertFalse((ROOT/'src/msplatform/workflows/resources'/name).exists())
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows.oa_focus_component'))


if __name__ == '__main__':
    unittest.main()
