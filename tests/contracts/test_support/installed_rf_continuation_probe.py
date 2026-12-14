"""Installed RF whole-batch continuation, using a tiny inert published fixture."""
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
from importlib.resources import files


def publish_inert_rf_state(path, particle_id=1):
    """Write one scientific test row using the current typed RF state schema."""
    from msplatform.io.rf_transport_observations import STATE_SCHEMA
    from msplatform.io.scientific_parquet import publish_rows

    row = {field.name: 0.0 for field in STATE_SCHEMA}
    row.update(particle_id=particle_id, event="terminal", status="lost", terminal_reason="unknown",
               acceptance_status=None, acceptance_reason=None)
    publish_rows(path, STATE_SCHEMA, [row])


def inert_prepared_field_binding(run, *, bind_input=None):
    """Bind the fixture's inert bytes using the current prepared worker document."""
    from msplatform.io.manifest_records import file_record

    native = run / "simion"
    native.mkdir(exist_ok=True)
    family = tuple(native / f"quad_monolithic.pa{suffix}" for suffix in ("#", "0", "1", "-surf"))
    iob, con = (native / f"workbench.{suffix}" for suffix in ("iob", "con"))
    for path in (*family, iob, con):
        if not path.exists():
            path.write_bytes(("inert prepared layout: " + path.name).encode("ascii"))

    def compact(path):
        record = file_record(path)
        return {key: record[key] for key in ("path", "bytes", "sha256")}

    checkpoint = run / "results/simion_field_checkpoint.json"
    checkpoint.write_text(json.dumps({
        "role": "multipole_simion_field_checkpoint", "status": "prepared",
        "producer_run_directory": str(run), "controller_path": str(family[1]),
        "payload_paths": [str(path) for path in family], "field_identity": {"response_ids": [1]},
    }), encoding="utf-8")
    family_records = [compact(path) for path in family]
    name = "simion_fly_pa_binding"
    binding = run / "inputs" / (name + ".json")
    binding.write_text(json.dumps({
        "schema_version": 1, "role": "rf_prepared_fly_pa_binding", "run_id": run.name,
        "layout_iob": compact(iob), "layout_con": compact(con), "checkpoint": compact(checkpoint),
        "source_manifest": None,
        "inventory": {Path(record["path"]).name: {key: record[key] for key in ("bytes", "sha256")}
                      for record in family_records},
    }), encoding="utf-8")
    if bind_input is None:
        config_path = run / "run_config.json"
        config = json.loads(config_path.read_bytes())
        config["inputs"][name] = str(binding)
        config_path.write_text(json.dumps(config), encoding="utf-8")
    else:
        bind_input(name, file_record(binding, "required_evidence"))
    return compact(binding)["sha256"], [*family, iob, con, checkpoint]


def run(root, arm, timer, blocked_roots, installed_find_spec, context_settings):
    """Exercise actual installed direct and CLI routes; no SIMION is started."""
    from msplatform.adapters.simion import native_completion
    from msplatform.adapters.simion.native_completion import retention_api
    from msplatform.contracts.machine_contracts import ContractError
    from msplatform.execution.manifest_publication import build_run_manifest
    from msplatform.execution.retention import verify_record
    from msplatform.execution.terminal_publication import publish_terminal_state
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record
    from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, read_states
    from msplatform.storage import ArtifactStore
    from msplatform.io.strict_json import StrictJsonError
    from msplatform.results.rf_continuation import read_rf_ancestry
    from msplatform.applications import rf_continuation as continuation

    purelib=Path(sysconfig.get_paths()['purelib']).resolve()
    module=Path(continuation.__file__).resolve()
    assert module==purelib/'msplatform/applications/rf_continuation.py'
    assert installed_find_spec('msplatform.workflows.rf_batch_continuation') is None
    assert Path(read_rf_ancestry.__code__.co_filename).resolve()==purelib/'msplatform/results/rf_continuation.py'
    declared_powershell = context_settings.get('powershell_executable')
    if not isinstance(declared_powershell, str) or not declared_powershell:
        raise AssertionError('RF continuation probe requires an explicit managed PowerShell executable')
    powershell = Path(declared_powershell)
    if not powershell.is_absolute() or not powershell.is_file():
        raise AssertionError(f'RF continuation probe managed PowerShell executable is not an existing absolute file: {powershell}')
    base=Path(root)/('installed-rf-continuation-'+str(arm));base.mkdir(exist_ok=False)
    parent=base/'20261114_120000__sim__simion__fixture'
    direct=base/'20261114_120001__sim__simion__fixture'
    cli=base/'20261114_120002__sim__simion__fixture'
    worker_parent=base/'20261114_120003__sim__simion__fixture'
    worker_child=base/'20261114_120004__sim__simion__fixture'
    names=['resolved_design','particle_table','simion_program_source','numerical_contract',
           'simion_layout_template_iob','simion_layout_template_con']
    case='interface_readiness';project='rf_multipole_ion_optics';mode='transport_interface_readiness'
    def configure(run, *, session=None, version=2):
        for directory in ('inputs','results','logs'): (run/directory).mkdir(parents=True,exist_ok=True)
        inputs={}
        for name in names:
            path=run/'inputs'/(name+'.json');path.write_text(name,encoding='utf8');inputs[name]=str(path)
        physics=run/'inputs/simion_fly_physics.json'
        physics.write_text(json.dumps({'role':'multipole_simion_fly_physics','cases':{case:{'rf':7}},
                                       'source_modules':{'slicer.py':'unchanged'}}),encoding='utf8')
        inputs['simion_fly_physics']=str(physics)
        partition=run/'inputs/simion_execution_batch_plan.json'
        partition.write_text(json.dumps({'particle_count':2,'batch_count':2,'batches':[
            {'index':i,'particle_id_min':i,'particle_id_max':i,'simion_particle_id_offset':i-1} for i in (1,2)]}),encoding='utf8')
        inputs['simion_execution_batch_plan']=str(partition)
        if session is None:
            config={'schema_version':version,'run_id':run.name,'project':project,'mode':mode,'inputs':inputs}
            if version == 2:
                config['parameters'] = {'transport_table_format': TRANSPORT_TABLE_FORMAT}
            (run/'run_config.json').write_text(json.dumps(config),encoding='utf8')
        else:
            session.add_inputs((name,file_record(Path(path),'required_evidence')) for name,path in inputs.items())
    for child in (direct,cli,worker_child):
        configure(child)
    def inert_outputs(run, indices, *, field_binding_sha256=None):
        """Explicit inert transport bytes; never claim an actual SIMION flight."""
        outputs = []
        for index in indices:
            log = run / f'logs/batch_{index:02d}/simion_stdout.txt'
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text('INERT: no native launch\n', encoding='utf-8')
            suffix = 'parquet' if field_binding_sha256 else 'csv'
            state = run / f'results/particle_state__batch_{index:02d}.{suffix}'
            if field_binding_sha256:
                publish_inert_rf_state(state, index)
            else:
                state.write_text('INERT historical state\n', encoding='utf-8')
            summary = run / f'results/solver_summary__batch_{index:02d}.json'
            summary.write_text(json.dumps({'inert': True, 'particle_count': 1}), encoding='utf-8')
            unit = [log, state, summary]
            receipt = run / f'results/simion_batch_completion__{case}__batch_{index:02d}.json'
            fact = {'role': 'multipole_simion_completed_batch', 'case': case, 'batch_index': index,
                    'particle_id_min': index, 'particle_id_max': index, 'particle_count': 1,
                    'outputs': [p.relative_to(run).as_posix() for p in unit]}
            if field_binding_sha256:
                fact.update(schema_version=2, state_format=TRANSPORT_TABLE_FORMAT,
                            field_binding_sha256=field_binding_sha256)
            receipt.write_text(json.dumps(fact), encoding='utf-8')
            outputs.extend([*unit, receipt])
        return outputs
    settings=context_settings
    context=ExecutionContext(workspace=base/'workspace',python_executable=Path(sys.executable),
        powershell_executable=powershell,tools={},
        host_state_path=Path(settings['host_state_path']),policy_path=resource_path('host_resource_policy.json'),
        capacity_policy_path=Path(settings['capacity_policy_path']),stage_policy_path=Path(settings['stage_policy_path']))
    context.workspace.mkdir(parents=True,exist_ok=True)
    store=ArtifactStore(base/'store')
    def managed_parent(label,indices):
        def inert_action(session):
            configure(session.artifact_run_dir,session=session)
            field_digest, field_outputs = inert_prepared_field_binding(
                session.artifact_run_dir, bind_input=session.add_input)
            outputs = field_outputs + inert_outputs(session.artifact_run_dir, indices,
                                                    field_binding_sha256=field_digest)
            for path in outputs:session.declare_file(path,"required_evidence")
            return dict(status='failed',summary=dict(scope='inert_contract_fixture_no_native_execution'),
                output_paths=outputs,required_output_paths=outputs,retention_preserve_paths=[],manifest_extra_fields={})
        authority=file_record(Path(__file__).resolve(),'required_evidence')
        result=run_managed_stage(context,descriptor=dict(project=project,mode=mode,software=[]),
            run_id='20261114_120000__sim__python__'+label,
            payload=dict(scope='inert_contract_fixture', transport_table_format=TRANSPORT_TABLE_FORMAT),
            committed_new_bytes=16*1024**2,commitment_inputs=[authority],
            retention=dict(policy_version=1,**{'class':'solver_review'},reason='Inert continuation contract only'),
            expected_operation_ids=[],operation_dependencies={},action=inert_action,action_record=authority,
            completion_api=lambda: native_completion,artifact_store=store)
        return Path(result['run_directory'])
    parent=managed_parent('partial',[2])
    worker_parent=managed_parent('complete',[1,2])
    legacy=base/'20261114_120005__sim__simion__historical'
    configure(legacy,version=1)
    legacy_outputs=inert_outputs(legacy,[2])
    publish_terminal_state(legacy,{'status':'failed'},build_run_manifest(legacy/'run_config.json','failed',
        output_paths=legacy_outputs,retention_api=retention_api))
    legacy_before={p:p.read_bytes() for p in legacy.rglob('*') if p.is_file()}
    try:continuation.prepare_rf_continuation(direct,legacy,[case],'compact',False,names,'prepared')
    except ValueError as error:assert str(error)=='RF historical configuration is read-only and cannot supply new replay units'
    else:raise AssertionError('historical schema1 source was used for new replay')
    assert all(p.read_bytes()==value for p,value in legacy_before.items())
    assert not (direct/'inputs/simion_whole_unit_replay_plan.json').exists()

    worker_original={p:p.read_bytes() for p in worker_parent.rglob('*') if p.is_file()}
    original=(parent/'run_manifest.json').read_bytes()
    blocked=json.dumps([str(Path(p).resolve()) for p in blocked_roots])
    bootstrap=r'''import importlib.abc,json,os,pathlib,runpy,sys
blocked=[pathlib.Path(v).resolve() for v in json.loads(sys.argv.pop(1))]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)):
  path=pathlib.Path(os.fsdecode(args[0])).resolve()
  if any(path.is_relative_to(root) for root in blocked):raise AssertionError('author read: '+str(path))
sys.addaudithook(deny)
class Guard(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'common','projects','integrations'}:raise AssertionError('author import: '+fullname)
sys.meta_path.insert(0,Guard())
import msplatform.applications.rf_continuation as target,sysconfig
assert pathlib.Path(target.__file__).resolve()==pathlib.Path(sysconfig.get_path('purelib')).resolve()/'msplatform/applications/rf_continuation.py'
sys.argv[0]='msplatform.applications.rf_continuation'
runpy.run_module('msplatform.applications.rf_continuation',run_name='__main__')
'''
    def invoke(arguments):
        return subprocess.run([sys.executable,'-I','-B','-c',bootstrap,blocked,*arguments],cwd=base,
            capture_output=True,text=True,encoding='utf8',timeout=30,check=False)
    with timer('rf_continuation_installed',str(arm)):
        assert read_rf_ancestry(parent,project,mode,record_verifier=verify_record)==[parent.resolve()]
        result=continuation.prepare_rf_continuation(direct,parent,[case],'compact',False,names,'prepared')
        assert [unit['action'] for unit in result['replay']['units']]==['replay','reuse']
        assert (direct/'inputs/simion_whole_unit_replay_plan.json').is_file()
        ancestry=invoke(['ancestry','--predecessor',str(parent),'--project',project,'--mode',mode])
        assert ancestry.returncode==0,(ancestry.stdout,ancestry.stderr)
        assert json.loads(ancestry.stdout)==[str(parent.resolve())]
        command=['prepare','--predecessor',str(parent),'--project',project,'--mode',mode,'--run-dir',str(cli),
                 '--case',case,'--retention','compact','--output-layout','prepared']
        for name in names: command.extend(['--input',name])
        planned=invoke(command)
        assert planned.returncode==0,(planned.stdout,planned.stderr)
        assert [unit['action'] for unit in json.loads(planned.stdout)['replay']['units']]==['replay','reuse']
        assert json.loads(planned.stdout)['replay']['schema_version']==2
        written=cli/'inputs/simion_whole_unit_replay_plan.json';written_bytes=written.read_bytes()
        for flag,value in (('--project','wrong_original_owner'),('--mode','wrong_original_mode'),('--case','unrequested_case')):
            changed=list(command);changed[changed.index(flag)+1]=value
            denied=invoke(changed)
            assert denied.returncode!=0,(denied.stdout,denied.stderr)
            assert written.read_bytes()==written_bytes,'rejected identity replaced current plan'
        state=parent/'results/particle_state__batch_02.parquet';old=state.read_bytes()
        assert [row['particle_id'] for row in read_states(state)] == [2]
        assert result['prepared_reused_pa_inventory'] == json.loads(
            (parent/'inputs/simion_fly_pa_binding.json').read_bytes())['inventory']
        try:
            state.write_bytes(old[:-1] + bytes([old[-1] ^ 1]))
            try: continuation.prepare_rf_continuation(direct,parent,[case],'compact',False,names,'prepared')
            except ContractError as error: assert 'hash differs' in str(error),str(error)
            else: raise AssertionError('tampered predecessor accepted')
        finally: state.write_bytes(old)
        manifest_path=parent/'run_manifest.json';old_manifest=manifest_path.read_bytes()
        try:
            manifest_path.unlink()
            try: read_rf_ancestry(parent,project,mode,record_verifier=verify_record)
            except StrictJsonError as error:
                assert f'cannot read {manifest_path}' in str(error),str(error)
                assert isinstance(error.__cause__,FileNotFoundError),repr(error.__cause__)
            else: raise AssertionError('missing predecessor manifest accepted')
        finally: manifest_path.write_bytes(old_manifest)
        assert manifest_path.read_bytes()==original
        module_bytes=module.read_bytes()
        try:
            module.unlink()
            missing=subprocess.run([sys.executable,'-I','-B','-c',bootstrap,blocked,'ancestry','--predecessor',str(parent),'--project',project,'--mode',mode],cwd=base,capture_output=True,text=True,encoding='utf8',timeout=30,check=False)
            assert missing.returncode!=0 and missing.stderr.rstrip().splitlines()[-1:] == ["ModuleNotFoundError: No module named 'msplatform.applications.rf_continuation'"],missing.stderr
            assert 'author read:' not in missing.stderr and 'author import:' not in missing.stderr,missing.stderr
        finally: module.write_bytes(module_bytes)
        assert module.read_bytes()==module_bytes
        # Execute the real all-reused PS helper off checkout. Its two actual
        # Python CLI calls must stay installed; native/refine boundaries throw.
        package=Path(str(files('msplatform'))).resolve()
        worker_script=base/'verify-prepared-worker.ps1'
        worker_script.write_text(r'''param($Package,$Run,$Parent,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Package 'execution/resources/run_artifact_support.ps1')
. (Join-Path $Package 'adapters/simion/resources/simion_execution.ps1')
. (Join-Path $Package 'applications/resources/rf_simion_continuation_support.ps1')
function Invoke-ResourceBudgetedProcess {throw 'NATIVE_MUST_NOT_START'}
function Initialize-RfSimionPaBasis {throw 'REFINE_MUST_NOT_START'}
function Invoke-RfSimionAdaptiveBatchWave {throw 'FLY_MUST_NOT_START'}
$configPath=Join-Path $Run 'run_config.json';$config=Get-Content $configPath -Raw|ConvertFrom-Json -AsHashtable
$context=Initialize-RfStoreSimionPreparedContinuation -ManifestPath (Join-Path $Parent 'run_manifest.json') -RunDir $Run -PythonExe $Python -RepositoryRoot $Run -RunConfig $config -RunConfigPath $configPath -TrajectoryRetentionClass compact -CaseName interface_readiness -InputNames @('resolved_design','particle_table','simion_program_source','numerical_contract','simion_layout_template_iob','simion_layout_template_con') -BatchPlanPath (Join-Path $Run 'inputs/simion_execution_batch_plan.json') -DispatchPlanPath (Join-Path $Run 'NATIVE_MUST_NOT_CREATE')
try{
 if(-not$context.all_reused-or$context.units.Count-ne2){throw 'Installed RF worker lost the original complete units'}
 if(Test-Path (Join-Path $Run 'NATIVE_MUST_NOT_CREATE')){throw 'All-reuse started dispatch'}
}finally{foreach($guard in $context.guards){$guard.Dispose()}}
'RF_INSTALLED_PS_CONTINUATION=PASS NATIVE=0'
''',encoding='utf8')
        import os
        environment=dict(os.environ);environment.pop('PYTHONPATH',None)
        worker=subprocess.run([str(context.powershell_executable),'-NoProfile','-NonInteractive','-File',str(worker_script),
            str(package),str(worker_child),str(worker_parent),sys.executable],cwd=base,env=environment,
            capture_output=True,text=True,encoding='utf8',errors='replace',timeout=30,check=False)
        assert worker.returncode==0,(worker.stdout,worker.stderr)
        assert 'RF_INSTALLED_PS_CONTINUATION=PASS NATIVE=0' in worker.stdout
        print(worker.stdout.strip(),flush=True)
        assert {p:p.read_bytes() for p in worker_original}==worker_original
    print('INSTALLED_RF_CONTINUATION=PASS native=NOT_STARTED arm='+str(arm),flush=True)
