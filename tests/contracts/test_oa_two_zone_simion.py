"""Independent two-zone request and exact protected transport, no native solver."""
from dataclasses import replace
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications.oa_two_zone_simion import TwoZoneNativeInputs, _fly_n100
from msplatform.applications.oa_two_zone_simion import build_runtime
from msplatform.applications import oa_two_zone_simion as operation
from msplatform.compute.oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.io.manifest_records import file_record
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source

REPOSITORY = Path(__file__).resolve().parents[2]


INERT_NATIVE = r'''
import json,os,shutil,sys
from pathlib import Path
name=sys.argv[1];args=json.loads(sys.argv[2])
value=lambda key:args[args.index(key)+1]
managed=dict(schema_version=1,role='repository_managed_python_completion',ownership_confirmed=True,
 worker_exit_confirmed=True,launcher_exit_confirmed=True,stdout_drained=True,stderr_drained=True,
 exit_code=0,worker_process_id=os.getpid(),worker_started_at_utc_ticks=456)
if name=='simion_build':
 output=Path(value('-OutputDir'));(output/'build_logs').mkdir(parents=True)
 shutil.copyfile(value('-SourceIonPath'),output/'oatof_comsol_524amu_gaussian_N100.ion')
 (output/'oatof_ideal_grounded.iob').write_text('INERT NOT IOB')
 # Exercise the actual private-builder state machine with explicitly inert payloads.
 from msplatform.applications.pa_family_store import advance_private_pa_family
 from msplatform.io.file_identity import file_sha256
 plan=json.loads(Path(value('-ComponentPlanPath')).read_text())
 descriptor=json.loads(Path(value('-PrivateBuilderDescriptorPath')).read_text())
 components=[];built=[]
 for component in plan['components']:
  if not component['cacheable']:continue
  entry=next(row for row in descriptor['builders'] if row['cache_key']==component['cache_key'])
  directory=Path(entry['directory']);asset=entry['asset_id'];names=entry['filenames'];stem=component['stem']
  exporter=output/(stem+'.inert_export.lua');exporter.write_text('-- INERT exporter, no SIMION execution')
  recipe=dict(schema_version=2,source_location='build_scratch',receipt_name=stem+'.standalone_responses.json',
   exporter_path=str(exporter),exports=[dict(response_id=i,source_name=f'{stem}.pa{i}',
    standalone_name=f'{stem}.response{i}.pa') for i in component['response_ids']])
  state=advance_private_pa_family(directory,asset,component['identity'],names,response_receipt=recipe)
  for filename in names:
   if filename!=recipe['receipt_name']:(state.build_directory/filename).write_bytes(('INERT '+filename).encode())
  for row in recipe['exports']:(state.scratch_directory/row['source_name']).write_bytes(('INERT '+row['source_name']).encode())
  state=advance_private_pa_family(directory,asset,component['identity'],names)
  verifier=output/(stem+'.inert_verifier.lua');verifier.write_text('-- INERT verification fixture')
  verification_log=output/(stem+'.inert_verification.log');verification_log.write_text('INERT no native qualification')
  evidence=dict(schema_version=1,role='simion_pa_family_verification',status='pass',cache_key=state.cache_key,
   inventory_sha256=state.inventory_sha256,solver_release='SIMION 2020',verifier_path=str(verifier),
   verifier_sha256=file_sha256(verifier),verification_output_path=str(verification_log),
   verification_output_sha256=file_sha256(verification_log))
  state=advance_private_pa_family(directory,asset,component['identity'],names,verification_evidence=evidence)
  components.append(dict(role=component['role'],source='private_pending_standalone_responses',
   asset=dict(cache_key=state.cache_key,generation_sha256=state.generation_sha256,source_transaction=dict(owner=asset))))
  built.append(dict(role=component['role'],cache_key=state.cache_key,response_ids=component['response_ids'],
   response_build_operation_ids=['inert_fixture']))
 (output/'simion_runtime_receipt.json').write_text(json.dumps(dict(role='oatof_simion_private_runtime',
  run_id=value('-RunId'),status='verified',context_sha256=value('-ContextSha256'),components=components)))
 (output/'stage_summary.json').write_text(json.dumps(dict(status='success',inert_test_only=True)))
 (output/'build_logs/canonical_iob_verification.txt').write_text('STATUS=PASS INERT_TEST_ONLY')
 completion=Path(value('-CompletionPath'));run_id=value('-RunId');context=value('-ContextSha256')
 receipt=dict(role='oatof_component_build_completion',components=built,operations=[dict(operation_id='inert_fixture',
  observation=dict(exit_confirmed=True,returncode=0),managed_process_completion=managed)])
else:
 request=json.loads(Path(value('-ExecutionRequestPath')).read_text())
 Path(request['stdout']).write_text(''.join(f'TRACE: detector_crossing ion={i} t={30+i/100} x=0 y=0 z=500 r=0 zmax=600\n' for i in range(1,101)))
 completion=Path(request['result_receipt']);run_id=request['run_id'];context=request['context_sha256']
 receipt=dict(role='oatof_managed_flight_process_result',native_exit_confirmed=True,native_returncode=0,managed_process_completion=managed)
receipt.update(schema_version=1 if name=='simion_build' else 2,run_id=run_id,context_sha256=context,
 host_release=dict(inherited=False,token=name,error=None,result=dict(status='released',token=name)))
completion.parent.mkdir(parents=True,exist_ok=True);completion.write_text(json.dumps(receipt))
'''

PREFLIGHT = r'''
$ErrorActionPreference='Stop'
$case=Get-Content -LiteralPath $args[0] -Raw|ConvertFrom-Json -AsHashtable
. (Join-Path $case.repository 'src/msplatform/execution/resources/run_paths.ps1')
$alias=New-ManagedExecutionAlias -TargetDirectory $case.run -ExecutionRoot $case.aliases
$env:MASS_SPECTROMETRY_RUN_DIRECTORY=$case.run
$env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY=$alias.execution_alias
$env:SIMULATION_PYTHON_EXE=$case.python
$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON=($case.host|ConvertTo-Json -Compress)
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=$case.host.host_state_path
try {
 $parameters=$case.parameters
 if($case.mode-eq'build'){
  $parameters.CompletionPath=Project-RunPath -Path $parameters.CompletionPath -ArtifactRunDir $case.run -RunDir $alias.execution_alias -Python $case.python
 }else{
  $request=Get-Content -LiteralPath $parameters.ExecutionRequestPath -Raw|ConvertFrom-Json -AsHashtable
  foreach($name in @('cwd','stdout','stderr','result_receipt')){
   $request[$name]=Project-RunPath -Path $request[$name] -ArtifactRunDir $case.run -RunDir $alias.execution_alias -Python $case.python
  }
  $request.argv=@($request.argv|ForEach-Object{
   if([IO.Path]::IsPathFullyQualified([string]$_)){Project-RunPath -Path $_ -ArtifactRunDir $case.run -RunDir $alias.execution_alias -Python $case.python}else{$_}
  })
  $request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $parameters.ExecutionRequestPath -Encoding utf8
 }
 try {& $case.entrypoint @parameters;throw 'Expected preflight refusal is absent'}
 catch {Write-Output $_.Exception.Message}
}finally{
 Remove-ManagedExecutionAlias -ExecutionAlias $alias.execution_alias -TargetDirectory $case.run
}
'''


def material_request(root):
    from msplatform.storage import ArtifactStore
    from tests.contracts.test_simion_layout_registration import registered_layout_fixture

    package = Path(str(files('msplatform')))
    config = package/'components/single_reflection_oa_tof/config'
    contract = json.loads((config/'resolved_geometry.json').read_text(encoding='utf8'))
    for original,name in (('resolved_geometry.json','resolved.json'),('baseline.json','baseline.json')):
        (root/name).write_bytes((config/original).read_bytes())
    source, target = contract['particle_source'], contract['validation_target']
    ion = root/'source.ion'
    validation = write_particle_source(source_path=ion, particle_count=100, mass_amu=target['mass_amu'], charge=1,
        energy_mean_ev=target['initial_energy_mean_ev'], energy_std_ev=target['initial_energy_sigma_ev'],
        half_width_xyz_mm=tuple(source['size_'+axis+'_mm']/2 for axis in 'xyz'),
        center_xyz_mm=tuple(source['center_'+axis+'_mm'] for axis in 'xyz'), seed=123,
        validator=validate_particle_source)
    proof = root/'validation.json'; proof.write_text(json.dumps(validation), encoding='utf8')
    reference = registered_layout_fixture(root, ArtifactStore(root/'store'), layout_kind='oa_tof_four_slot')
    records = [file_record(path,'required_evidence') for path in (
        root/'resolved.json', root/'baseline.json', ion, proof)]
    return OaTwoZoneSimionEvaluationRequest(*records, layout_reference=json.loads(reference.read_text()), particle_seed=123)


def admitted_records(request):
    from msplatform.results.simion_layout_registration import OA_LAYOUT_KIND, read_layout_registration

    return operation._admit(request, read_layout_registration(request.layout_reference, expected_layout_kind=OA_LAYOUT_KIND))


class TwoZoneSimionTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows execution alias required')
    def test_selected_alias_members_match_actual_manifest_roles_and_cold_open_after_alias_removal(self):
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.manifest_publication import build_run_manifest
        from msplatform.execution.owner import _retention_api
        from msplatform.execution.run_paths import create_execution_alias, remove_execution_alias
        from msplatform.execution.run_session import RunSession
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.artifacts import open_artifact
        with tempfile.TemporaryDirectory(prefix='oa-evaluation-record-alias-') as directory:
            root=Path(directory);run=root/'canonical';run.mkdir()
            context=ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={},host_state_path=root/'unused.sqlite3',
                policy_path=root/'unused.json',execution_root=root/'aliases')
            alias=Path(create_execution_alias(context,run)['execution_alias'])
            try:
                run_id='20261202_120000__test__python__two-zone-records'
                session=RunSession(context,root,run_id,'software_fixture','record_projection',
                    dict(run_dir=str(alias),artifact_run_dir=str(run)),{},run/'request.json',run/'result.json')
                names=('source','source_validation','resolved_contract','baseline','template_iob','template_con',
                    'template_registration','component_pa_plan','implementation','native_iob','native_runtime_receipt',
                    'runtime_structure_report','build_summary','build_completion','flight_completion','particles',
                    'diagnostics','transport_summary')
                paths={name:alias/(name+('.iob' if name=='native_iob' else '.json')) for name in names}
                for name,path in paths.items():path.write_text('INERT RECORD FIXTURE '+name)
                result=operation._evaluation_publication(session,paths)
                config=session.declare_file(run/'run_config.json','required_evidence')
                config.write_text(json.dumps(dict(schema_version=2,run_id=run_id,project='software_fixture',
                    mode='record_projection',inputs={},artifact_retention=dict(policy_version=1,
                        **{'class':'solver_review'},reason='inert selected record projection'))))
                manifest=build_run_manifest(config,'success',retention_api=lambda:_retention_api(session.classify_file,None),
                    output_paths=result['output_paths'],extra_fields=result['manifest_extra_fields'])
                product=manifest['products']['evaluation']
                for name,record in product['data'].items():
                    self.assertEqual(Path(record['path']).parent,run)
                    self.assertIn(record,manifest['outputs'])
                    self.assertEqual(record['retention_role'],'solver_native_binary' if name=='native_iob' else 'required_evidence')
                publish_terminal_state(run,{'status':'success'},manifest)
                reference=dict(manifest=file_record(run/'run_manifest.json','required_evidence'),product_id='evaluation')
            finally:
                remove_execution_alias(context,alias,run)
            self.assertFalse(alias.exists())
            with patch('subprocess.Popen',side_effect=AssertionError('cold reader launched process')):
                opened=open_artifact(reference,expected_kind='oa_two_zone_simion_evaluation')
                self.assertEqual(len(opened.data_records),18)

    @unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows PowerShell alias transport required')
    def test_actual_shared_powershell_alias_guards_refuse_before_native_or_lease(self):
        repository=REPOSITORY;package=repository/'src/msplatform'
        with tempfile.TemporaryDirectory(prefix='oa-native-path-preflight-') as directory:
            root=Path(directory);project=root/'project';run=project/'runs/inert'
            for name in ('logs','inputs','simion'):(run/name).mkdir(parents=True,exist_ok=True)
            completion=run/'logs/completion.json';completion.write_text('{}')
            capacity=run/'logs/capacity.json';capacity.write_text(json.dumps(dict(role='store_native_stage_capacity',status='active',artifact_root=str(project))))
            host=dict(workspace=str(root),python_executable=sys.executable,host_state_path=str(root/'untouched-host.sqlite3'),
                      policy_path=str(package/'execution/resources/host_resource_policy.json'))
            base=dict(repository=str(repository),run=str(run),aliases=str(root/'aliases'),python=sys.executable,host=host)
            harness=root/'preflight.ps1';harness.write_text(PREFLIGHT,encoding='utf8')
            case=dict(base,mode='build',entrypoint=str(package/'applications/resources/build_oatof_simion_runtime.ps1'),
                parameters=dict(SimionExe=sys.executable,ArtifactProjectRoot=str(project),RunId='inert',
                    StoreCapacitySessionPath=str(capacity),ComponentPlanPath=str(run/'inputs/component.json'),
                    CompletionPath=str(completion),ContextSha256='A'*64,ParticleCount=100,DeferRunFinalization=True))
            path=root/'case.json';path.write_text(json.dumps(case))
            output=subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(harness),str(path)],
                                  cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(output.returncode,0,output.stderr)
            self.assertIn('Build completion already exists',output.stdout)
            iob=run/'simion/model.iob';iob.write_text('INERT NOT IOB')
            runtime=run/'simion/runtime.json';runtime.write_text(json.dumps(dict(schema_version=1,
                role='oatof_simion_private_runtime',status='verified',run_id='inert',context_sha256='A'*64,
                canonical_iob_verified=True,execution_alias_removed=True,published_native_members_opened=False,
                output_directory=str(iob.parent),iob=dict(path=str(iob)),components=[])))
            stdout=run/'logs/stdout.txt';stdout.write_text('INERT EXISTING OUTPUT')
            request=run/'inputs/flight.json';request.write_text(json.dumps(dict(schema_version=2,
                role='oatof_managed_flight_request',run_id='inert',context_sha256='A'*64,cwd=str(iob.parent),
                argv=['--nogui','fly',str(iob)],stdout=str(stdout),stderr=str(run/'logs/stderr.txt'),
                result_receipt=str(run/'logs/flight_completion.json'),executable=sys.executable)))
            case.update(mode='flight',entrypoint=str(package/'applications/resources/run_oa_flight.ps1'),
                parameters=dict(ExecutionRequestPath=str(request),RuntimeReceiptPath=str(runtime),
                    StoreCapacitySessionPath=str(capacity),PythonExe=sys.executable,RepositoryRoot=str(repository)))
            path.write_text(json.dumps(case))
            output=subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(harness),str(path)],
                                  cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(output.returncode,0,output.stderr)
            self.assertIn('Flight output is not a fresh run-owned path: stdout',output.stdout)
            old_wire = json.loads(request.read_text())
            old_wire.update(schema_version=1, role='oatof_candidate_flight_request')
            request.write_text(json.dumps(old_wire))
            rejected = subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(harness),str(path)],
                                      cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(rejected.returncode,0,rejected.stderr)
            self.assertIn('Flight request does not bind a verified private runtime',rejected.stdout)
            self.assertFalse(Path(host['host_state_path']).exists())
            self.assertFalse((run/'logs/flight_completion.json').exists())
    def test_existing_repository_and_installed_component_identities_are_exact(self):
        from msplatform.adapters.simion.oa_component_pa import compile_component_pa_plan
        package = Path(str(files('msplatform'))).resolve()
        contract = json.loads((package/'components/single_reflection_oa_tof/config/resolved_geometry.json').read_text())
        repository = compile_component_pa_plan(contract, repository_root=REPOSITORY, simion_exe=Path(sys.executable))
        installed = compile_component_pa_plan(contract, repository_root=package, simion_exe=Path(sys.executable),
            source_path=lambda relative: package/relative.removeprefix('src/msplatform/'))
        self.assertEqual(repository, installed)
        self.assertEqual(len(installed['components']), 4)

    def test_direct_material_admission_and_no_owner_after_changed_source(self):
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = material_request(root)
            self.assertEqual(len(admitted_records(request)), 11)
            bad = dict(request.source_ion)
            Path(bad['path']).write_text('tampered')
            with patch.object(operation, 'run_managed_stage', side_effect=AssertionError('entered owner')):
                with self.assertRaises((ValueError, AssertionError)) as caught:
                    operation.evaluate_two_zone_simion(replace(request, source_ion=bad), context=None,
                        artifact_store=ArtifactStore(root/'store'))
            self.assertNotEqual(str(caught.exception), 'entered owner')

    def test_registered_template_and_validation_identity_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); request = material_request(root)
            with self.assertRaisesRegex(ValueError, 'deterministic source'):
                admitted_records(replace(request, particle_seed=124))
            bad = dict(request.layout_reference, product_id='archived_template')
            with self.assertRaisesRegex(ValueError, 'artifact product is missing'):
                admitted_records(replace(request, layout_reference=bad))

    def test_public_request_uses_existing_owner_and_explicit_deployment_limits(self):
        from contextlib import nullcontext
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); request = material_request(root)
            context = SimpleNamespace(tools={'simion':Path(sys.executable)})
            stage = dict(limits={'transient_run_directory_bytes':123456}, artifact_retention={'policy':'inert'})
            authority = file_record(Path(__file__),'required_evidence')
            with patch.object(operation, 'compile_component_pa_plan', return_value={'committed_new_bytes':1,'components':[]}), \
                 patch.object(operation, 'read_stage_policy', return_value=(stage, authority)) as policy, \
                 patch.object(operation, 'standalone_native_store', return_value=nullcontext({})), \
                 patch.object(operation, 'run_managed_stage', return_value={'manifest':'inert_owner','status':'success'}) as owner, \
                 patch.object(operation, 'open_artifact', return_value='opened_evaluation') as opened:
                self.assertEqual(operation.evaluate_two_zone_simion(request, context=context,
                    artifact_store=ArtifactStore(root/'store')), 'opened_evaluation')
            self.assertEqual(opened.call_args.kwargs['expected_kind'],'oa_two_zone_simion_evaluation')
            self.assertEqual(policy.call_args.args[1], 'evaluate_oa_two_zone_simion')
            arguments = owner.call_args.kwargs
            self.assertEqual(arguments['expected_operation_ids'], ['simion_prepare','simion_build','simion_flight','simion_analysis'])
            self.assertEqual(arguments['committed_new_bytes'],123456)
            self.assertEqual(arguments['retention'],stage['artifact_retention'])
            self.assertIn(authority, arguments['commitment_inputs'])
            self.assertEqual(arguments['descriptor']['mode'],'simion_two_zone_evaluation')

    def test_same_builder_copy_and_exact_n100_q8_guarded_flight(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = TwoZoneNativeInputs(root,'run','A'*64,root/'contract',root/'baseline',root/'texts',
                root/'template.iob',root/'source.ion',123,root/'component.json',root/'capacity.json',
                root/'code',Path(sys.executable),Path(sys.executable))
            calls = []
            receipt = build_runtime(inputs, lambda *args: calls.append(args))
            self.assertEqual(calls[0][1], inputs.source_root/'src/msplatform/applications/resources/build_oatof_simion_runtime.ps1')
            args = calls[0][2]
            self.assertEqual(args[args.index('-SourceIonPath')+1],str(inputs.source_ion))
            self.assertEqual(args[args.index('-ParticleCount')+1],'100')
            (root/'simion').mkdir()
            for name in ('oatof_ideal_grounded.iob','oatof_comsol_524amu_gaussian_N100.ion','simion_runtime_receipt.json'):
                (root/'simion'/name).write_text('INERT')
            def refuse(*args):
                calls.append(args)
                raise RuntimeError('private runtime guard refusal')
            with self.assertRaisesRegex(RuntimeError,'guard refusal'):
                _fly_n100(inputs,receipt,refuse)
            wire = json.loads((root/'logs/two_zone_flight_request.json').read_text())
            self.assertEqual((wire['schema_version'], wire['role']), (2, 'oatof_managed_flight_request'))
            self.assertEqual(wire['argv'],['--default-num-particles','100','--nogui','fly',
                '--trajectory-quality','8','--retain-trajectories','0','--particles',
                str(root/'simion/oatof_comsol_524amu_gaussian_N100.ion'),'--adjustable','trajectory_quality=8',
                '--adjustable','trajectory_log_enable=1',str(root/'simion/oatof_ideal_grounded.iob')])
            self.assertEqual(calls[-1][1].name,'run_oa_flight.ps1')
            self.assertFalse((root/'results/simion_particles.csv').exists())
            with self.assertRaisesRegex(RuntimeError,'overwrite'):
                _fly_n100(inputs,receipt,refuse)

    def _managed_inert_action(self, root, *, fail_build=False):
        from msplatform.compute.api import calculate
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.execution.run_session import RunSession
        from msplatform.storage.store import ArtifactStore
        request=material_request(root)
        operations=[]
        stage=root/'stage.json'
        limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=8*1024**3,
            process_tree_working_set_bytes=2*1024**3,minimum_system_available_memory_bytes=1,
            compact_final_retained_bytes=128*1024**2,automatic_retry_count=0)
        stage.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
            'evaluate_oa_two_zone_simion':dict(limits=limits,artifact_retention=dict(policy_version=1,
            **{'class':'solver_review'},reason='explicitly inert native-leaf transport fixture'))})))
        context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable)},
            host_state_path=root/'host.sqlite3',policy_path=resource_path('host_resource_policy.json'),stage_policy_path=stage)
        store=ArtifactStore(root/'store');actual=RunSession.run_process
        def transport(session,operation_id,**kwargs):
            operations.append(operation_id)
            if operation_id=='simion_build' and fail_build:
                raise RuntimeError('inert builder failure')
            if operation_id in {'simion_build','simion_flight'}:
                native_args=kwargs['arguments'][kwargs['arguments'].index('-File')+2:]
                kwargs['executable']=Path(sys.executable)
                kwargs['arguments']=['-I','-B','-c',INERT_NATIVE,operation_id,json.dumps(native_args)]
            return actual(session,operation_id,**kwargs)
        env=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                 MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
        with patch.dict(os.environ,env),patch.object(RunSession,'run_process',new=transport):
            try:
                product=calculate(request,context=context,artifact_store=store)
            except BaseException as error:
                error.inert_operations=operations
                raise
        return product,store,operations

    @unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows managed process transport required')
    def test_calculate_managed_publication_and_independent_cold_open_with_inert_native_leaves(self):
        import csv
        import pyarrow.parquet as pq
        from msplatform.results.artifacts import open_artifact
        from msplatform.applications.results_export import export_csv
        with tempfile.TemporaryDirectory(prefix='oa-two-zone-inert-') as directory:
            root=Path(directory)
            product,store,operations=self._managed_inert_action(root)
            self.assertEqual(operations,['simion_prepare','simion_build','simion_flight','simion_analysis'])
            self.assertEqual(product.kind,'oa_two_zone_simion_evaluation')
            self.assertEqual(product.metadata['particle_count'],100)
            for name in ('resolved.json','baseline.json','source.ion','validation.json'):
                (root/name).unlink()
            with patch('subprocess.Popen',side_effect=AssertionError('cold reader launched process')):
                cold=open_artifact(product.reference,expected_kind='oa_two_zone_simion_evaluation')
            self.assertEqual(cold.metadata,product.metadata)
            self.assertEqual(set(cold.data_records),set(product.data_records))
            parquet = cold.data_path('particles')
            summary = cold.data_path('transport_summary')
            census=json.loads(summary.read_text())
            self.assertEqual((census['emitted'],census['crossed'],census['hit']),(100,100,100))
            self.assertEqual(Path(census['particle_table']['path']),parquet)
            before = {path: path.read_bytes() for path in (parquet, summary, cold.manifest_location)}
            self.assertFalse(parquet.with_suffix('.csv').exists())
            external_csv = root / 'external.csv'
            with patch('subprocess.Popen', side_effect=AssertionError('CSV export launched a process')):
                export_csv('oa-two-zone-particles', summary, external_csv, artifact_root=store.root)
            table = pq.read_table(parquet)
            with external_csv.open(encoding='utf-8', newline='') as stream:
                reader = csv.reader(stream)
                self.assertEqual(next(reader), table.column_names)
                self.assertEqual(list(reader), [[str(row[name]) for name in table.column_names]
                                                for row in table.to_pylist()])
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            with self.assertRaises(FileExistsError):
                export_csv('oa-two-zone-particles',summary,external_csv,artifact_root=store.root)
            with self.assertRaises(ValueError):
                export_csv('oa-two-zone-particles',summary,summary.parent/'external.csv',artifact_root=store.root)
            self.assertEqual({path: path.read_bytes() for path in before}, before)

    @unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows managed process transport required')
    def test_original_builder_failure_prevents_flight_and_analysis(self):
        with tempfile.TemporaryDirectory(prefix='oa-two-zone-inert-failure-') as directory:
            root=Path(directory)
            with self.assertRaisesRegex(RuntimeError,'inert builder failure') as caught:
                self._managed_inert_action(root,fail_build=True)
            self.assertEqual(caught.exception.inert_operations,['simion_prepare','simion_build'])
            self.assertFalse(list((root/'store').rglob('simion_particles.parquet')))
            self.assertFalse(list((root/'store').rglob('simion_flight_completion.json')))
