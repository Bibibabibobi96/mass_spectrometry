"""Small scientific-case state boundary; no solver or host process is launched."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.io.manifest_records import file_record


class RadialCaseBoundaryTests(unittest.TestCase):

    def test_compensation_decision_uses_original_measured_thresholds(self):
        from msplatform.components.single_reflection_oa_tof.radial_design import _radial_case_passes, _radial_needs_compensation
        config = {'acceptance': {'minimum_hit_fraction':0.8, 'minimum_resolution_ratio_to_reference':0.9,
                                 'maximum_significant_kde_modes':1},
                  'ring_count_compensation': {'execute_when_target_fails':True}}
        target = {'diagnostics':{'Hit':90,'Emitted':100},
                  'canonical_peak_metrics':{'mass_resolution':80.0,'significant_kde_modes':1}}
        actual = {'case':target}
        ideal = {'ideal_reflectron':{'case':{'canonical_peak_metrics':{'mass_resolution':95.0}}}}
        self.assertFalse(_radial_case_passes(target,config['acceptance'],100.0))
        self.assertTrue(_radial_needs_compensation(config,'case',actual,ideal,100.0))
        ideal['ideal_reflectron']['case']['canonical_peak_metrics']['mass_resolution'] = 94.999
        self.assertFalse(_radial_needs_compensation(config,'case',actual,ideal,100.0))
        ideal['ideal_reflectron']['case']['canonical_peak_metrics']['mass_resolution'] = 100.0
        target['diagnostics']['Hit'] = 79
        self.assertFalse(_radial_needs_compensation(config,'case',actual,ideal,100.0))
        target['diagnostics']['Hit'] = 90
        target['canonical_peak_metrics']['mass_resolution'] = 90.0
        self.assertTrue(_radial_case_passes(target,config['acceptance'],100.0))
        self.assertFalse(_radial_needs_compensation(config,'case',actual,ideal,100.0))





    def test_ready_primary_runtime_retains_exact_stage_and_pa_claim_boundary(self):
        """Recorded codec/claim seam; the fixture is not native solve evidence."""
        import copy
        from contextlib import contextmanager, ExitStack
        from msplatform.io.file_identity import guarded_file_identity
        from msplatform.applications import oa_radial as radial
        for arm in ('success','wrong_mode','actual_failed','runtime_run','context','cwd','plan_digest',
                    'pending_family','ambiguous_family','changed_private_member','pa_claim_refused'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);(root/'inputs').mkdir();(root/'results').mkdir();(root/'simion').mkdir()
                component=dict(role='reflectron',cacheable=True,cache_key='fixture')
                plan=root/'inputs/component_plan_case_a.json';radial._write_json(plan,{'components':[component]})
                iob=root/'simion/oatof_ideal_grounded.iob';iob.write_bytes(b'INERT original IOB')
                ion=root/'simion/oatof_comsol_524amu_gaussian_N1000.ion';ion.write_bytes(b'INERT original source')
                execution=root/'inputs/execution_request.json';radial._write_json(execution,{'payload':{'case_id':'case_a','particle_count':1000,'trajectory_quality':8}})
                pa=root/'simion/ref.pa0';pa.write_bytes(b'INERT private response view')
                texts=[root/'simion'/name for name in ('oatof_ideal_grounded.lua','oatof_resolved.lua','oatof_ideal_grounded.fly2','oatof_ideal_grounded.con')]
                for path in texts:path.write_text('INERT guarded runtime text',encoding='utf-8')
                actual=root/'results/radial_primary_actual.json';radial._write_json(actual,dict(schema_version=1,
                    role='oatof_radial_compaction_case_result',status='success',mode='actual',run_id=root.name,
                    case_id='case_a',context_sha256='A'*64))
                before_component=dict(role='reflectron',source='private_pending_standalone_responses',asset={'software_fixture':True})
                pending=dict(schema_version=1,role='oatof_simion_private_runtime',status='verified',run_id=root.name,
                    context_sha256='A'*64,output_directory=str(root/'simion'),canonical_iob_verified=True,
                    execution_alias_removed=True,published_native_members_opened=False,component_plan_sha256=file_record(plan)['sha256'],
                    components=[before_component],files=[file_record(pa)],iob=file_record(iob))
                pending_path=root/'simion/simion_runtime_receipt.json'
                radial._write_json(pending_path,pending)
                published=copy.deepcopy(pending);published['components'][0]['source']='published_standalone_responses'
                published['source_build_receipt']=file_record(pending_path)
                published_path=root/'results/simion_runtime_published_receipt.json'
                manifest=dict(status='success',project=radial.PROJECT_ID,mode='simion_radial_compaction',inputs={'plan':file_record(plan),'execution_request':file_record(execution)})
                if arm=='wrong_mode':manifest['mode']='other'
                elif arm=='actual_failed':
                    document=radial.load_json(actual);document['status']='failed';radial._write_json(actual,document)
                elif arm=='runtime_run':published['run_id']='another'
                elif arm=='context':published['context_sha256']='B'*64
                elif arm=='cwd':published['output_directory']=str(root/'foreign')
                elif arm=='plan_digest':published['component_plan_sha256']='B'*64
                elif arm=='pending_family':published['components'][0]['source']='private_pending_standalone_responses'
                elif arm=='ambiguous_family':published['components'].append(copy.deepcopy(published['components'][0]))
                elif arm=='changed_private_member':published['files'][0]['sha256']='B'*64
                radial._write_json(published_path,published)
                manifest['outputs']=[file_record(path) for path in (actual,pending_path,published_path,iob,pa,ion,*texts)]
                manifest_path=root/'run_manifest.json';radial._write_json(manifest_path,manifest)
                @contextmanager
                def source_guard(*args,**kwargs):
                    with ExitStack() as held:
                        def hold(records):
                            for record in records:
                                held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
                        yield manifest,hold
                with patch('msplatform.execution.native_source_guard.guard_ready_store_evidence',side_effect=source_guard), \
                     patch('msplatform.applications.pa_family_store.validate_ready_pa_publication',
                           side_effect=ValueError('PA claim refused') if arm=='pa_claim_refused' else None) as claim:
                    if arm=='success':
                        with radial.guard_radial_primary_runtime(file_record(manifest_path),artifact_store=object()) as facts:
                            self.assertEqual(facts['runtime_record'],file_record(published_path))
                            self.assertEqual(facts['actual']['mode'],'actual')
                            self.assertEqual({Path(record['path']) for record in facts['native_members']},{iob,pa,ion,*texts})
                        claim.assert_called_once()
                        self.assertEqual(claim.call_args.args[-1],component)
                    else:
                        with self.assertRaises((ValueError,AssertionError)),radial.guard_radial_primary_runtime(file_record(manifest_path),artifact_store=object()):
                            self.fail('invalid runtime cannot be admitted')

    def test_recorded_ps_native_leaf_holds_source_through_exit_and_rejects_conflicts(self):
        """Execute actual embedded Python with inert observer/Store authority seams."""
        import sys
        from types import SimpleNamespace
        from contextlib import contextmanager, ExitStack
        from msplatform.io.file_identity import guarded_file_identity
        from msplatform.applications import oa_radial as radial
        script=Path(radial.__file__).resolve().parents[1]/'applications/resources/run_oa_flight.ps1'
        code=script.read_text(encoding='utf-8').split("$code=@'\n",1)[1].split("\n'@",1)[0]
        for arm in ('success','unrelated_stage','conflicting_receipt','foreign_iob','wrong_cwd','changed_source_count','foreign_ion','claim_failed',
                    'unregistered_family'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                store=Path(directory)/'store';source=store/'assets/native_stage/slot/source/runs/donor';current=store/'assets/native_stage/slot/current/runs/consumer'
                for path in (source/'inputs',source/'results',source/'simion',current/'simion',current/'results'):path.mkdir(parents=True,exist_ok=True)
                result_path=current/'results/flight.json';log=current/'results/native.log'
                radial._write_json(current/'run_config.json',{'project':radial.PROJECT_ID,'mode':'simion_radial_compaction'})
                request_path=source/'inputs/execution_request.json';radial._write_json(request_path,{'payload':{'case_id':'case_a','particle_count':1000,'trajectory_quality':8}})
                native=[]
                for name in ('oatof_ideal_grounded.iob','ref.pa0','oatof_comsol_524amu_gaussian_N1000.ion',
                             'oatof_ideal_grounded.lua','oatof_resolved.lua','oatof_ideal_grounded.fly2','oatof_ideal_grounded.con'):
                    path=source/'simion'/name;path.write_bytes(b'INERT original native source');native.append(path)
                iob,pa,ion=native[:3]
                generation=store/'assets/simion_pa_family/cache/family/generation';generation.mkdir(parents=True)
                raw=generation/'ref.pa#';response=generation/'ref.p0.pa0';raw.write_bytes(b'INERT raw');response.write_bytes(b'INERT response')
                def family_record(path):return dict(name=path.name,bytes=file_record(path)['bytes'],sha256=file_record(path)['sha256'])
                runtime_path=source/'results/simion_runtime_published_receipt.json'
                runtime=dict(run_id=source.name,output_directory=str(source/'simion'),files=[file_record(pa)],iob=file_record(iob),components=[dict(
                    source='published_standalone_responses',asset=dict(generation_directory=str(generation),source_raw=family_record(raw),source_responses=[family_record(response)]))])
                radial._write_json(runtime_path,runtime)
                manifest=dict(run_id=source.name,project=radial.PROJECT_ID,mode='simion_radial_compaction',
                    inputs={'execution_request':file_record(request_path)},outputs=[file_record(path) for path in (runtime_path,*native)])
                manifest_path=source/'run_manifest.json';radial._write_json(manifest_path,manifest)
                request=dict(executable='INERT-NEVER-EXECUTED',argv=['--default-num-particles','1000','--trajectory-quality','8',
                    '--particles',str(ion),str(iob)],cwd=str(current/'simion'),stdout=str(log),stderr=str(current/'results/native.stderr'),
                    warning_seconds=1800,result_receipt=str(result_path),case_id='case_a',source_runtime={'manifest':file_record(manifest_path),'receipt':file_record(runtime_path)})
                if arm=='unrelated_stage':manifest['project']='other'
                elif arm=='conflicting_receipt':request['source_runtime']['receipt']=file_record(iob)
                elif arm=='foreign_iob':request['argv'][-1]=str(ion)
                elif arm=='wrong_cwd':request['cwd']=str(source/'simion')
                elif arm=='changed_source_count':request['argv'][1]='100'
                elif arm=='foreign_ion':request['argv'][5]=str(iob)
                flight=current/'inputs.json';radial._write_json(flight,request)
                held_state={'source':False,'family':False};calls=[]
                @contextmanager
                def source_guard(*args,**kwargs):
                    held_state['source']=True
                    try:
                        with ExitStack() as held:
                            def hold(records):
                                for record in records:held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
                            yield manifest,hold
                    finally:held_state['source']=False
                @contextmanager
                def claim(identity):
                    self.assertEqual(identity,'family')
                    if arm=='claim_failed':raise ValueError('claim refused')
                    held_state['family']=True
                    try:yield generation.parent
                    finally:held_state['family']=False
                family_path=generation.parent.relative_to(store)
                registered={} if arm=='unregistered_family' else {family_path:'family'}
                fake_store=SimpleNamespace(root=store,claim_verified=claim,asset_id_at_path=registered.get)
                def observe(command,**kwargs):
                    self.assertTrue(all(held_state.values()));calls.append(command)
                    self.assertEqual(kwargs['cwd'],current/'simion')
                    self.assertEqual(command[-1],str(iob));self.assertEqual(command[command.index('--particles')+1],str(ion))
                    kwargs['stdout'].write_text('INERT native log',encoding='utf-8')
                    return SimpleNamespace(returncode=0),123
                argv=['leaf',str(flight),json.dumps({'native_exit_confirmed':False}),str(store),str(current),str(runtime_path)]
                before={path:path.read_bytes() for path in source.rglob('*') if path.is_file()}
                with patch.object(sys,'argv',argv),patch('msplatform.execution.host_resource_python.await_managed_process_start'), \
                     patch('msplatform.storage.store.ArtifactStore',return_value=fake_store), \
                     patch('msplatform.execution.native_source_guard.guard_ready_store_evidence',side_effect=source_guard), \
                     patch('msplatform.execution.process_observation.run_observed_process',side_effect=observe):
                    with self.assertRaises(SystemExit) as stopped:exec(compile(code,str(script)+'::<native-worker>','exec'),{})
                    self.assertEqual(stopped.exception.code,0 if arm=='success' else 1,result_path.read_text(encoding='utf-8'))
                if arm=='unregistered_family':
                    self.assertIn('Recorded PA family has no exact Store owner',
                                  json.loads(result_path.read_bytes())['exception'])
                self.assertEqual(len(calls),1 if arm=='success' else 0)
                self.assertFalse(any(held_state.values()))
                self.assertEqual(before,{path:path.read_bytes() for path in before})
                self.assertEqual(log.exists(),arm=='success')

    def test_completed_failed_unit_keeps_failure_and_missing_native_replays_only_in_full(self):
        """Strict recorded protocol checks under an explicit inert Stage-guard seam."""
        from contextlib import contextmanager
        from msplatform.applications import oa_radial as radial
        for arm in ('complete_failed','incomplete','wrong_case','bad_worker','bad_splats','tampered_log'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);result=root/'cases/case_a/results';logs=root/'cases/case_a/logs'
                for path in (root/'inputs',root/'simion',result,logs):path.mkdir(parents=True,exist_ok=True)
                ion=root/'simion/source.ion';ion.write_bytes(b'INERT original release')
                stdout=logs/'actual.log';stdout.write_text('status,Fly completed. 1000 splats, 0.01 seconds\n',encoding='utf-8')
                stderr=logs/'actual.stderr.log';stderr.write_text('',encoding='utf-8')
                unit_path=result/'actual_native.json'
                unit=dict(schema_version=1,role='oatof_radial_compaction_native_unit',run_id=root.name,case_id='case_a',mode='actual',
                    native_returncode=0,native_splats=1000,particle_count=1000,trajectory_quality=8,context_sha256='A'*64,
                    stdout=str(stdout),stderr=str(stderr),ion=str(ion),reused_from_receipt=None)
                managed=dict(schema_version=1,role='repository_managed_python_completion',software_fixture=True,
                    ownership_confirmed=True,worker_exit_confirmed=True,launcher_exit_confirmed=True,stdout_drained=True,stderr_drained=True,
                    launcher_process_id=101,worker_process_id=102,worker_started_at_utc_ticks=103,exit_code=0)
                if arm=='wrong_case':unit['case_id']='other'
                if arm=='bad_splats':unit['native_splats']=999
                if arm=='bad_worker':managed['worker_exit_confirmed']=False
                radial._write_json(unit_path,unit)
                process_path=result/'actual_process_result.json';radial._write_json(process_path,dict(schema_version=2,
                    role='oatof_managed_flight_process_result',native_exit_confirmed=True,native_returncode=0,
                    context_sha256='A'*64,managed_process_completion=managed))
                execution=root/'inputs/execution_request.json';radial._write_json(execution,dict(schema_version=2,role='managed_stage_request',
                    stage={},action={},payload=dict(case_id='case_a',particle_count=1000,trajectory_quality=8)))
                config=root/'run_config.json';radial._write_json(config,{'run_id':root.name})
                outputs=[file_record(path) for path in (stdout,stderr,ion,process_path)]
                if arm!='incomplete':outputs.append(file_record(unit_path))
                manifest=dict(schema_version=2,role='simulation_run_manifest',status='failed',project=radial.PROJECT_ID,
                    mode='simion_radial_compaction',run_id=root.name,inputs={'execution_request':file_record(execution)},
                    run_config=file_record(config),outputs=outputs)
                manifest_path=root/'run_manifest.json';radial._write_json(manifest_path,manifest)
                if arm=='tampered_log':stdout.write_text('changed bytes',encoding='utf-8')
                @contextmanager
                def source(*args,**kwargs):yield manifest,lambda records:None
                with patch.object(radial,'_guard_radial_stage',side_effect=source):
                    if arm=='complete_failed':
                        with radial.guard_radial_whole_unit(file_record(manifest_path),artifact_store=object()) as facts:
                            self.assertEqual(facts['source_execution_status'],'failed')
                            self.assertIsNone(facts['analysis_result'])
                            self.assertEqual(facts['unit']['native_splats'],1000)
                            plan=radial.build_whole_unit_replay_plan(predecessor_run_dir=root,output_dir=root/'replay',
                                units=[radial.WholeUnitReplayUnit('case_a.actual',facts['unit_paths'],True)])
                            self.assertEqual(plan['units'][0]['action'],'reuse')
                    else:
                        expected=radial.RadialIncompleteUnit if arm in ('incomplete','bad_splats') else (ValueError,AssertionError)
                        with self.assertRaises(expected),radial.guard_radial_whole_unit(file_record(manifest_path),artifact_store=object()):
                            self.fail('invalid or incomplete unit cannot be reused')


    def test_public_radial_reanalysis_admits_only_a_stopped_source_without_simion(self):
        from contextlib import contextmanager
        import sys
        from msplatform.applications import oa_radial as radial
        from msplatform.execution import owner
        from msplatform.execution.context import ExecutionContext
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            executable = Path(sys.executable).resolve()
            context = ExecutionContext(workspace=root, python_executable=executable,
                powershell_executable=root / "unavailable-pwsh.exe", tools={},
                host_state_path=root / "host.sqlite3", policy_path=root / "not-accessed.json")
            store = ArtifactStore(root / "store")
            original = root / "failed-source.json"
            original.write_text("stopped fixture", encoding="utf-8")
            source = file_record(original)
            run_id = "20261207_210000__test__python__radial-reanalysis"

            @contextmanager
            def admit(record, *, artifact_store):
                self.assertIs(artifact_store, store)
                self.assertEqual(record, source)
                radial.verify_record("stopped source", record)
                if not complete:
                    raise radial.RadialIncompleteUnit("whole source missing its Fly")
                yield dict(native_manifest_record=source, source_execution_status="failed", unit_records=[source])

            def inspect_dispatch(selected, **stage):
                self.assertIs(selected, context)
                self.assertIs(owner.current_managed_native_store()["store"], store)
                self.assertEqual(stage["descriptor"]["software"], ["Python 3.11"])
                self.assertEqual(stage["expected_operation_ids"], ("radial_analysis",))
                self.assertEqual(stage["payload"], dict(source_manifest=source,
                    context_sha256="A" * 64, artifact_store_root=str(store.root)))
                self.assertEqual(stage["source_references"], [{"manifest_record": source}])
                self.assertIs(stage["action"].func, radial._radial_reanalysis_action)
                return {"status": "failed", "fixture": "stopped before Windows worker dispatch"}

            complete = True
            with patch.object(radial, "guard_radial_whole_unit", side_effect=admit), \
                    patch.object(owner, "run_managed_stage", side_effect=inspect_dispatch) as dispatch:
                result = radial.reanalyze_radial_whole_unit(source, run_id=run_id, context=context,
                    artifact_store=store, context_sha256="A" * 64)
                self.assertEqual(result["fixture"], "stopped before Windows worker dispatch")
                dispatch.assert_called_once()

                complete = False
                with self.assertRaisesRegex(radial.RadialIncompleteUnit, "missing its Fly"):
                    radial.reanalyze_radial_whole_unit(source, run_id=run_id, context=context,
                        artifact_store=store, context_sha256="A" * 64)
                original.write_text("tamperd fixture", encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
                    radial.reanalyze_radial_whole_unit(source, run_id=run_id, context=context,
                        artifact_store=store, context_sha256="A" * 64)
                dispatch.assert_called_once()


if __name__ == '__main__':
    unittest.main()
