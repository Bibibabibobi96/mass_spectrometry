"""Public paired static source admission; no commercial solver is invoked."""
import json
from pathlib import Path
import tempfile
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.storage import ArtifactStore
from msplatform.compute.paired_static_field import PairedStaticFieldRequest
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis import test_paired_accelerator_static_field_prepare as preparation


_OPERATION = 'msplatform.applications.paired_static_field.'


class PairedStaticWorkflowAdmissionTests(unittest.TestCase):
    def test_successful_frozen_inputs_enter_store_owner_and_tamper_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = preparation.PairedAcceleratorStaticFieldPrepareTests()
            store = ArtifactStore(root / "store")
            request, model_path, reference = fixture._store_request(root, store)
            path = fixture._write_request(root, request)
            policy = root / 'policy.json'
            policy.write_text('{}', encoding='utf8')
            stage = {'artifact_retention': {}, 'limits': {}}
            simion = root / 'simion.exe'
            launcher = root / 'comsol-launcher.ps1'
            matlab = root / 'matlab' / 'bin' / 'matlab.exe'
            matlab.parent.mkdir(parents=True)
            simion.touch()
            launcher.touch()
            context = SimpleNamespace(tools={'simion': simion, 'comsol_launcher': launcher, 'matlab_root': matlab.parent.parent})
            def owner(context, **kwargs):
                self.assertIs(kwargs['artifact_store'], store)
                self.assertEqual(len(kwargs['commitment_inputs']), 7)
                decoders = kwargs['action'].keywords['sample_fact_decoders']
                self.assertEqual(set(decoders), {'comsol', 'simion'})
                for record in decoders.values():
                    self.assertIn(record, kwargs['commitment_inputs'])
                self.assertEqual(kwargs['expected_operation_ids'], ['paired_simion', 'paired_comsol', 'paired_analysis'])
                return {'status': 'success', 'fixture': 'mock_owner'}
            with patch(_OPERATION + 'current_managed_native_store', return_value={'store': store}), \
                 patch(_OPERATION + 'read_stage_policy', return_value=(stage, {'path': str(policy)})), \
                 patch(_OPERATION + 'run_managed_stage', side_effect=owner):
                with self.assertRaisesRegex(ValueError, 'requires explicit tool: matlab$'):
                    calculate(PairedStaticFieldRequest(path), context=context, artifact_store=store,
                              run_id='paired-unavailable', committed_new_bytes=1024)
                matlab.touch()
                result = calculate(PairedStaticFieldRequest(path), context=context, artifact_store=store, run_id='paired-fixture', committed_new_bytes=1024)
                self.assertEqual(result['fixture'], 'mock_owner')
                model_path.write_text('{}', encoding='utf8')
                with self.assertRaises((AssertionError, ValueError)):
                    calculate(PairedStaticFieldRequest(path), context=context, artifact_store=store, run_id='paired-tampered', committed_new_bytes=1024)

    def test_selected_saved_samples_never_probe_comsol_tools(self):
        class SimionOnly(dict):
            def get(self, key, *default):
                if key != 'simion':
                    raise AssertionError(f'not a selected executable: {key}')
                return super().get(key, *default)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = preparation.PairedAcceleratorStaticFieldPrepareTests()
            store = ArtifactStore(root / 'store')
            document, _, _ = fixture._store_request(root, store)
            path = fixture._write_request(root, document)
            simion = root / 'simion.exe'
            simion.touch()
            context = SimpleNamespace(tools=SimionOnly(simion=simion))
            request = PairedStaticFieldRequest(path, 'saved_samples', root / 'recorded.json')
            saved = dict.fromkeys(('manifest', 'plan', 'samples', 'facts'), {})
            with patch(_OPERATION + 'read_stage_policy', return_value=({'artifact_retention': {}, 'limits': {}}, {})), \
                 patch(_OPERATION + 'current_managed_native_store', return_value={'store': store}), \
                 patch(_OPERATION + 'guard_paired_saved_samples', return_value=nullcontext(saved)) as source, \
                 patch(_OPERATION + 'run_managed_stage', return_value={'status': 'success'}) as owner:
                result = calculate(request, context=context, artifact_store=store,
                                   run_id='paired-saved', committed_new_bytes=1024)
                self.assertEqual(result['status'], 'success')
                source.assert_called_once()
                self.assertEqual(owner.call_args.kwargs['expected_operation_ids'], ['paired_simion', 'paired_analysis'])

    def test_rejects_unpublished_and_failed_parent(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = preparation.PairedAcceleratorStaticFieldPrepareTests()
            store = ArtifactStore(root / "store")
            request, _, reference = fixture._store_request(root, store, producer_status="failed")
            path = fixture._write_request(root, request)
            with patch(_OPERATION + 'read_stage_policy', return_value=({'artifact_retention': {}, 'limits': {}}, {})), \
                 patch(_OPERATION + 'run_managed_stage') as owner:
                with self.assertRaisesRegex(ValueError, 'requires the current SIMION Assembly model'):
                    calculate(PairedStaticFieldRequest(path), context=None, artifact_store=store,
                              run_id='paired-failed', committed_new_bytes=1024)
                outside = root / 'run_manifest.json'
                outside.write_bytes(Path(reference['manifest']['path']).read_bytes())
                request['prepared_model']['manifest'] = file_record(outside, 'required_evidence')
                fixture._write_request(root, request)
                with self.assertRaisesRegex(ValueError, 'must belong to this ArtifactStore'):
                    calculate(PairedStaticFieldRequest(path), context=None, artifact_store=store,
                              run_id='paired-unpublished', committed_new_bytes=1024)
                owner.assert_not_called()

    def test_typed_source_choice_has_no_implicit_fallback_or_execution_identity(self):
        import dataclasses
        from msplatform.applications import paired_static_field as store_workflow
        path = Path('explicit-common-bvp.json')
        source = Path('explicit-sealed-manifest.json')
        self.assertFalse(hasattr(store_workflow, 'run_paired_static_comparison'))
        self.assertEqual({field.name for field in dataclasses.fields(PairedStaticFieldRequest)},
                         {'bvp_request_path', 'comsol_source', 'source_manifest'})
        for mode in ('saved_samples', 'saved_model', 'failed_prepared'):
            self.assertEqual(PairedStaticFieldRequest(path, mode, source).source_manifest, source)
            with self.assertRaises(ValueError):
                PairedStaticFieldRequest(path, mode)
        for mode, manifest in (('fresh', source), ('automatic', None), ('latest', source)):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                PairedStaticFieldRequest(path, mode, manifest)
        with self.assertRaises(TypeError):
            PairedStaticFieldRequest(path, run_id='not-science')

    def test_selected_missing_source_fails_before_owner_and_never_uses_fresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = preparation.PairedAcceleratorStaticFieldPrepareTests()
            store = ArtifactStore(root / "store")
            document, _, _ = fixture._store_request(root, store)
            path = fixture._write_request(root, document)
            for mode, guard in (('saved_samples', 'guard_paired_saved_samples'),
                                ('saved_model', 'guard_paired_saved_model'),
                                ('failed_prepared', 'guard_paired_failed_prepared_model')):
                with self.subTest(mode=mode), \
                     patch(_OPERATION + 'read_stage_policy', return_value=({'artifact_retention': {}, 'limits': {}}, {})), \
                     patch(_OPERATION + guard, side_effect=ValueError('selected source invalid')) as admitted, \
                     patch(_OPERATION + 'run_managed_stage') as owner:
                    with self.assertRaisesRegex(ValueError, 'selected source invalid'):
                        calculate(PairedStaticFieldRequest(path, mode, root / 'missing-manifest.json'),
                                  context=None, artifact_store=store, run_id='no-fallback', committed_new_bytes=1024)
                    admitted.assert_called_once()
                    owner.assert_not_called()

    def test_action_projection_with_stubbed_native_leaves(self):
        """Real preparation and analysis; both vendor leaves explicitly stubbed."""
        import csv
        import subprocess
        import sys
        from types import SimpleNamespace
        from msplatform.io.manifest_records import file_record
        from msplatform.applications import paired_static_field as workflow
        from msplatform.compute import paired_static_field

        from msplatform.adapters.comsol.paired_static_execution import run_paired_static_comsol
        from msplatform.adapters.comsol.paired_static_sample_facts import read_sample_facts as comsol_facts
        from msplatform.adapters.simion.paired_static_sample_facts import read_sample_facts as simion_facts
        decoders = {name: file_record(Path(reader.__code__.co_filename), 'required_evidence')
                    for name, reader in (('comsol', comsol_facts), ('simion', simion_facts))}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author = root / 'author'; author.mkdir()
            fixture = preparation.PairedAcceleratorStaticFieldPrepareTests()
            store = ArtifactStore(root / "store")
            request, model_path, reference = fixture._store_request(author, store)
            request_path = fixture._write_request(author, request)
            run = root / 'run'; run.mkdir()
            class Session:
                run_dir = run
                input_dir = run / 'inputs'
                result_dir = run / 'results'
                log_dir = run / 'logs'
                run_id = 'inert'
                context = SimpleNamespace(workspace=root, python_executable=Path(sys.executable),
                    powershell_executable=Path(sys.executable), host_state_path=root/'host',
                    policy_path=root/'policy', tools={'comsol_launcher':Path(sys.executable), 'matlab_root':root})
                def declare_file(self, path, role):
                    Path(path).parent.mkdir(parents=True, exist_ok=True)
                    return Path(path)
                def add_input(self, name, record): pass
                def native_work_directory(self):
                    private = root / ('private-' + self.run_dir.name)
                    private.mkdir(exist_ok=True)
                    return private
                def mark_native_work_writer_uncertain(self, value):
                    self.writer_uncertain = value
                def run_process(self, name, **kwargs):
                    if name == 'paired_analysis':
                        arguments = kwargs['arguments']
                        if arguments[:3] != ['-I', '-B', '-m']:
                            raise AssertionError(f'analysis process isolation changed: {arguments[:3]}')
                        source = Path(__file__).resolve().parents[2] / 'src'
                        bootstrap = ('import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); '
                                     'runpy.run_module(sys.argv.pop(1),run_name="__main__",alter_sys=True)')
                        process = subprocess.run([str(kwargs['executable']), '-I', '-B', '-c', bootstrap,
                            str(source), *arguments[3:]], capture_output=True, text=True, cwd=self.run_dir, timeout=30)
                        if process.returncode:
                            raise AssertionError(process.stderr)
                        return
                    self.assert_comsol = name
                    output = self.run_dir / 'comsol'
                    task = (self.input_dir/'paired_comsol_task.m').read_text(encoding='utf8')
                    import re
                    point_wire, sample_wire = map(Path, re.findall(r"'([^']+\.csv)'", task))
                    points = list(csv.DictReader(point_wire.read_text(encoding='utf8').splitlines()))
                    fields = ['point_id','x_mm','y_mm','z_mm','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m']
                    with sample_wire.open('w', newline='', encoding='utf8') as stream:
                        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
                        for row in points: writer.writerow(dict(row, Ex_V_per_m=1, Ey_V_per_m=2, Ez_V_per_m=3))
                    model = output/'paired_accelerator_static.mph'; model.write_text('INERT MODEL', encoding='utf8')
                    (output/'comsol_field_native_facts.json').write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_field_sample_facts',field_sampler='comsol',coordinate_unit='mm',
                        field_unit=['V/m']*3,point_count=len(points),plan_path=str(self.input_dir/'bvp/paired_accelerator_static_field_plan.json'),model_path=str(model),sample_path=str(sample_wire))), encoding='utf8')
                    (output/'comsol_field_solution.json').write_text(json.dumps(dict(role='oatof_paired_accelerator_static_field_solution',
                        schema_version=1,solution_tag='sol1',study_tag='std1',plan_path=str(self.input_dir/'bvp/paired_accelerator_static_field_plan.json'),model_path=str(model),status='solved_saved',solution_present=True,mesh_complete=True,tetrahedra=1)), encoding='utf8')
                    (self.log_dir/'paired_comsol.bootstrap.log').write_text('STATUS=PASS', encoding='utf8')
                    self.comsol_wire_paths = (point_wire, sample_wire)
                    completion = Path(kwargs['arguments'][kwargs['arguments'].index('-CompletionPath')+1])
                    completion.write_text(json.dumps(dict(schema_version=1, role='comsol_launcher_completion',
                        run_id=self.run_id, operations=[dict(operation_id='inert', observation=dict(
                            exit_confirmed=True, returncode=0, process_id=1, process_started_at_utc_ticks=2))],
                        host_release=dict(inherited=True,token='fixture',result=None,error=None))),encoding='utf8')

            session = Session()
            def simion(session, *, plan_record, **kwargs):
                plan = json.loads(Path(plan_record['path']).read_text(encoding='utf8'))
                from msplatform.io.paired_field_samples import read_planned_field_points, write_paired_field_samples
                points = read_planned_field_points(plan, Path(plan['sample_points']['path']))
                samples = session.log_dir/'simion.parquet'; facts = session.log_dir/'simion.txt'
                samples.parent.mkdir(parents=True,exist_ok=True)
                write_paired_field_samples(samples, points.assign(Ex_V_per_m=1., Ey_V_per_m=2., Ez_V_per_m=3.),
                    sampler='simion', coordinate_frame=plan['coordinate_frame'])
                facts.write_text('INERT',encoding='utf8')
                return dict(sample_record=file_record(samples,'required_evidence'),facts_record=file_record(facts,'required_evidence'),
                            cache_disposition='fixture',native_count=0)
            caller = file_record(Path(paired_static_field.__file__), 'required_evidence')
            model_record = file_record(model_path, 'required_evidence')
            native_scope = patch.object(workflow, 'current_managed_native_store',
                return_value={'required_source_assets': set()})
            native_scope.start()
            self.addCleanup(native_scope.stop)
            model_kwargs = dict(prepared_model_record=model_record, prepared_model_reference=reference,
                source_asset='inert-model-source')
            with patch.object(workflow,'run_paired_static_simion',side_effect=simion), \
                 patch('msplatform.adapters.comsol.paired_static_execution.require_launcher_completion'):
                result = workflow._action(session,caller_record=caller,request_record=file_record(request_path,'required_evidence'),
                    **model_kwargs,source_base=author,limits={},sample_fact_decoders=decoders,run_comsol=run_paired_static_comsol)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['summary']['qualification'],'descriptive_only_no_equivalence_tolerance')
            self.assertEqual(list(run.rglob('*.csv')), [])
            self.assertTrue((run/'comsol/comsol_field_samples.parquet').is_file())
            self.assertTrue((run/'inputs/bvp/paired_accelerator_field_points.parquet').is_file())
            self.assertEqual(session.assert_comsol,'paired_comsol')
            self.assertTrue(all(path.is_relative_to(session.native_work_directory()) for path in session.comsol_wire_paths))
            self.assertNotIn('wire_sample_path', json.loads((run/'comsol/comsol_field_native_facts.json').read_text()))

            for name, record in decoders.items():
                self.assertEqual((run/'inputs/sample_fact_decoders'/(name+'.py')).read_bytes(), Path(record['path']).read_bytes())
            metrics = json.loads((run/'results/comparison/accelerator_vector_field_metrics.json').read_text(encoding='utf8'))
            self.assertEqual(metrics['sample_points'],2)
            # The saved model is passed in place to the COMSOL launch, not copied.
            class StopAtNative(Exception): pass
            second = root/'run_saved'; second.mkdir()
            class SavedSession(Session):
                run_dir=second
                input_dir=second/'inputs'
                result_dir=second/'results'
                log_dir=second/'logs'
                def run_process(self, name, **kwargs):
                    self.native = (name, kwargs)
                    raise StopAtNative()
            prior_plan=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
            prior_model=run/'comsol/paired_accelerator_static.mph'
            saved=dict(manifest=file_record(request_path,'required_evidence'),
                plan=file_record(prior_plan,'required_evidence'),
                solution=file_record(run/'comsol/comsol_field_solution.json','required_evidence'),
                model=file_record(prior_model,'required_evidence'),asset_id=None,claim_token=None,
                source_stage='solved_saved')
            other=SavedSession()
            with patch.object(workflow,'run_paired_static_simion',side_effect=simion):
                with self.assertRaises(StopAtNative):
                    workflow._action(other,caller_record=caller,request_record=file_record(request_path,'required_evidence'),
                        **model_kwargs,source_base=author,limits={},sample_fact_decoders=decoders,run_comsol=run_paired_static_comsol,saved_model=saved)
            self.assertIn(str(prior_model),(second/'inputs/paired_comsol_task.m').read_text(encoding='utf8'))
            self.assertIn(saved['model'],other.native[1]['immutable_input_records'])
            self.assertTrue(other.writer_uncertain)
            self.assertTrue((other.native_work_directory()/'comsol-points-wire.csv').is_file())

            self.assertFalse((second/'comsol/paired_accelerator_static.mph').exists())
            third=root/'run_samples';third.mkdir()
            class SamplesSession(Session):
                run_dir=third
                input_dir=third/'inputs'
                result_dir=third/'results'
                log_dir=third/'logs'
                def run_process(self, name, **kwargs):
                    if name!='paired_analysis':
                        raise AssertionError('completed samples must not invoke COMSOL')
                    return super().run_process(name,**kwargs)
            prior_samples=dict(plan=file_record(prior_plan,'required_evidence'),
                samples=file_record(run/'comsol/comsol_field_samples.parquet','required_evidence'), sample_format='parquet',
                facts=file_record(run/'comsol/comsol_field_native_facts.json','required_evidence'),asset_id=None)
            prior_model.unlink()
            with patch.object(workflow,'run_paired_static_simion',side_effect=simion):
                reused=workflow._action(SamplesSession(),caller_record=caller,request_record=file_record(request_path,'required_evidence'),
                    **model_kwargs,source_base=author,limits={},sample_fact_decoders=decoders,run_comsol=None,saved_samples=prior_samples)
            self.assertEqual(reused['summary']['comsol_native_count'],0)
            self.assertEqual(reused['summary']['comsol_source'],'completed_samples')
            fourth=root/'run_failure';fourth.mkdir()
            class FailureSession(Session):
                run_dir=fourth
                input_dir=fourth/'inputs'
                result_dir=fourth/'results'
                log_dir=fourth/'logs'
                def run_process(self,name,**kwargs):
                    (self.run_dir/'comsol/paired_accelerator_static.mph').write_bytes(b'INERT FAILURE EVIDENCE')
                    (self.run_dir/'comsol/comsol_field_solution.json').write_text('{}',encoding='utf8')
                    raise RuntimeError('simulated native failure')
            with patch.object(workflow,'run_paired_static_simion',side_effect=simion):
                with self.assertRaisesRegex(RuntimeError,'simulated native failure') as failure:
                    workflow._action(FailureSession(),caller_record=caller,request_record=file_record(request_path,'required_evidence'),
                        **model_kwargs,source_base=author,limits={},sample_fact_decoders=decoders,run_comsol=run_paired_static_comsol)
            self.assertEqual({path.name for path in failure.exception.failure_output_paths},
                             {'paired_accelerator_static.mph','comsol_field_solution.json'})
