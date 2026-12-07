"""Controlled stopped-process and bound-source handoff tests; no native execution."""
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import mr_condition_execution as owner
from msplatform.execution.processes import ProcessExecutionError
from msplatform.io.manifest_records import file_record, guarded_input_records


class Session:
    def __init__(self,root):
        self.artifact_run_dir=root;self.run_dir=root
        self.input_dir=root/'inputs';self.input_dir.mkdir()
        self.result_dir=root/'results';self.result_dir.mkdir()
        self.log_dir=root/'logs';self.log_dir.mkdir()
        self.run_config=root/'run_config.json';self.run_config.write_text('{"inputs":{}}')
        self.context=SimpleNamespace(workspace=root,powershell_executable=Path('pwsh'))
        self.capacity_session={}
        self.file_roles={};self.writers_stopped=True
        self.expected_operation_ids=('workpoint_action',)
        self.operations=[dict(operation_id='workpoint_action',resource_release_id='release',
            observation=dict(exit_confirmed=True,returncode=130,process_id=123,process_started_at_utc_ticks=456))]
        self.resource_releases=[dict(release_id='release',completion_receipt=dict(host_release=dict(
            inherited=False,token='software-observation',result=dict(status='released',token='software-observation'),error=None)))]
    def declare_file(self,path,role):self.file_roles[str(path)]=role;return path
    def canonical_path(self,path):return Path(path).resolve()
    def add_input(self,name,record):
        config=json.loads(self.run_config.read_text());config['inputs'][name]=record['path']
        self.run_config.write_text(json.dumps(config))


class MrWorkpointCheckpointHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.session=Session(self.root)
        self.script=owner._resource('mr_workpoint_iteration.ps1')
        self.raw=dict(schema_version=1,role='mrtof_downstream_workpoint_iteration_summary',status='checkpoint',
            workflow_outcome='execution_failed_recovery_pending',external_interruption=True,reason='original stop')
        self.failure=ProcessExecutionError('original observed interruption',dict(
            observation=dict(exit_code=130,root_process_id=123,root_process_started_at_utc_ticks=456),
            error=None,host_release=self.session.resource_releases[0]['completion_receipt']['host_release']))

    def action(self,*,failure=None,script=None):
        (self.root/'summary.json').write_text(json.dumps(self.raw))
        with patch.object(owner,'_invoke_powershell',side_effect=failure,return_value=dict(self.raw)):
            return owner._powershell_action(self.session,operation_id='workpoint_action',script=script or self.script,
                arguments={},limits={},source_records=[])

    def test_observed_external_checkpoint_preserves_science_and_original_failure_bytes(self):
        result=self.action(failure=self.failure)
        self.assertEqual(result['status'],'interrupted')
        self.assertEqual(result['summary']['scientific_status'],'checkpoint')
        self.assertEqual(result['summary']['process_failure']['message'],str(self.failure))
        preserved=self.session.result_dir/'workpoint_scientific_checkpoint.json'
        self.assertEqual(json.loads(preserved.read_text()),self.raw)
        self.assertIn(preserved,result['output_paths'])

    def test_actual_shared_invoke_checkpoint_error_reaches_owned_stop_handling(self):
        (self.root/'summary.json').write_text(json.dumps(self.raw))
        with patch.object(self.session,'run_process',side_effect=self.failure,create=True) as process:
            result=owner._powershell_action(self.session,operation_id='workpoint_action',script=self.script,
                arguments={},limits={},source_records=[])
        self.assertEqual(process.call_count,1)
        self.assertEqual(result['status'],'interrupted')
        self.assertEqual(result['summary']['scientific_status'],'checkpoint')

    def test_unknown_exit_or_unreleased_writer_preserves_original_exception(self):
        for stopped in (False,True):
            self.session.writers_stopped=stopped
            if stopped:self.session.operations=[]
            with self.assertRaises(ProcessExecutionError) as caught:self.action(failure=self.failure)
            self.assertIs(caught.exception,self.failure)

    def test_technical_error_checkpoint_is_not_converted_to_warning_or_success(self):
        self.raw['external_interruption']=False
        with self.assertRaises(ProcessExecutionError) as caught:self.action(failure=self.failure)
        self.assertIs(caught.exception,self.failure)
        self.assertEqual(json.loads((self.session.result_dir/'workpoint_scientific_checkpoint.json').read_text()),self.raw)

    def test_conflicting_checkpoint_status_preserves_original_failure(self):
        summary = self.root / 'summary.json'
        ambiguous = b'{"status":"failed",' + json.dumps(self.raw).encode('utf-8')[1:]
        summary.write_bytes(ambiguous)
        with patch.object(owner, '_invoke_powershell', side_effect=self.failure):
            with self.assertRaises(ProcessExecutionError) as caught:
                owner._powershell_action(self.session, operation_id='workpoint_action', script=self.script,
                                         arguments={}, limits={}, source_records=[])
        self.assertIs(caught.exception, self.failure)
        self.assertIn('duplicate JSON key', ' '.join(caught.exception.__notes__))
        self.assertEqual(summary.read_bytes(), ambiguous)
        self.assertFalse((self.session.result_dir / 'workpoint_scientific_checkpoint.json').exists())

    def test_shared_worker_keeps_original_process_error_for_ambiguous_failed_summary(self):
        summary = self.root / 'summary.json'
        ambiguous = b'{"status":"checkpoint","status":"failed"}'
        summary.write_bytes(ambiguous)
        with patch.object(self.session, 'run_process', side_effect=self.failure, create=True):
            with self.assertRaises(ProcessExecutionError) as caught:
                owner._powershell_action(self.session, operation_id='workpoint_action', script=self.script,
                                         arguments={}, limits={}, source_records=[])
        self.assertIs(caught.exception, self.failure)
        self.assertIn('duplicate JSON key', ' '.join(caught.exception.__notes__))
        self.assertIn(summary, caught.exception.failure_output_paths)
        self.assertEqual(summary.read_bytes(), ambiguous)

    def test_foreign_script_and_non_checkpoint_error_are_not_reclassified(self):
        foreign=self.root/self.script.name;foreign.write_text('# foreign')
        with self.assertRaises(ProcessExecutionError) as caught:self.action(failure=self.failure,script=foreign)
        self.assertIs(caught.exception,self.failure)
        self.raw['status']='success'
        with self.assertRaises(ProcessExecutionError):self.action(failure=self.failure)

    def test_normal_unqualified_checkpoint_retains_scientific_status(self):
        self.raw.update(external_interruption=False,workflow_outcome='workpoint_incomplete_downstream_blocked')
        result=self.action()
        self.assertEqual(result['status'],'success')
        self.assertEqual(result['summary']['scientific_status'],'checkpoint')
        self.assertFalse((self.session.result_dir/'workpoint_scientific_checkpoint.json').exists())

    def test_wrong_checkpoint_status_owner_or_interruption_type_is_refused(self):
        self.raw['external_interruption']='true'
        with self.assertRaises(ValueError):self.action()
        self.raw['external_interruption']=False
        with self.assertRaises(ValueError):self.action()
        self.raw.update(external_interruption=True)
        foreign=self.root/self.script.name;foreign.write_text('# foreign')
        with self.assertRaises(ValueError):self.action(script=foreign)

    def test_actual_ps_warning_predicate_reads_science_not_normalized_execution_status(self):
        probe=self.root/'predicate.ps1'
        probe.write_text('''param([string]$Source)
Set-StrictMode -Version Latest
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'PS syntax failed'}
$matches=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.IfStatementAst] -and
  $n.Clauses[0].Item1.Extent.Text.Contains('$workpointSummary.scientific_status')},$true))
if($matches.Count-ne1){throw 'No unique current warning predicate'}
$predicate=[ScriptBlock]::Create($matches[0].Clauses[0].Item1.Extent.Text)
$workpointManifestData=@{status='success'}
$workpointSummary=@{role='mrtof_downstream_workpoint_iteration_summary';status='success';
  scientific_status='checkpoint';workflow_outcome='workpoint_incomplete_downstream_blocked';external_interruption=$false}
$values=@([bool](& $predicate))
$workpointSummary.external_interruption=$true;$values+=([bool](& $predicate))
$workpointSummary.external_interruption=$false;$workpointSummary.scientific_status='success';$values+=([bool](& $predicate))
$workpointSummary.scientific_status='checkpoint'
foreach($invalid in @($null,'false',0)){
  $workpointSummary.external_interruption=$invalid;$values+=([bool](& $predicate))
}
$workpointSummary.Remove('external_interruption');$values+=([bool](& $predicate))
$values|ConvertTo-Json -Compress
''')
        output=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(probe),'-Source',
            str(owner._condition_resource())],cwd=self.root,capture_output=True,text=True,check=True,timeout=30)
        self.assertEqual(json.loads(output.stdout),[True,False,False,False,False,False,False])

    def parent(self,*,external=True,project='multi_reflection_tof',scientific_status='checkpoint',bound=True,outcome=None):
        child=self.root/'child';child.mkdir()
        run_id='20261203_150001__sim__simion__workpoint'
        summary=child/'summary.json'
        summary.write_text(json.dumps(dict(self.raw,status='interrupted' if external else 'success',
            run_id=run_id,scientific_status=scientific_status,external_interruption=external,
            workflow_outcome=outcome or ('execution_failed_recovery_pending' if external else 'workpoint_incomplete_downstream_blocked'))))
        manifest=dict(project=project,mode='downstream_fixed_grid_workpoint_iteration',run_id=run_id,
            status='interrupted' if external else 'success',outputs=[file_record(summary,'required_evidence')] if bound else [])
        path=child/'run_manifest.json';path.write_text(json.dumps(manifest))
        receipt=dict(status='interrupted' if external else 'success',run_directory=str(child),manifest=file_record(path,'required_evidence'))
        handoff=self.session.input_dir/'condition_workpoint_handoff.json'
        handoff.write_text(json.dumps(dict(role='mrtof_native_condition_workpoint_handoff',
            workpoint_arguments={'RunId':run_id},coverageManifest='coverage',continuationManifest='continuation')))
        self.session.run_config.write_text(json.dumps({'inputs':{'condition_workpoint_handoff':str(handoff)}}))
        @contextmanager
        def guard(store,record):
            self.assertEqual(record,receipt['manifest'])
            with guarded_input_records((record,)):
                def hold(records,**_):
                    for record in records:
                        self.assertIn(record,manifest['outputs'])
                        with guarded_input_records((record,)):pass
                yield manifest,hold
        warning=dict(status='success',workflow_outcome='warning_n1_workpoint_not_qualified__continue_parameter_scan')
        with patch.object(owner,'_invoke_powershell',side_effect=lambda *a,**k:dict(status='success') if k['operation_id']=='condition_action' else warning) as invocation,\
             patch.object(owner,'_run_store_child',return_value=receipt) as child_call,\
             patch('msplatform.execution.native_source_guard.guard_ready_store_evidence',side_effect=guard),\
             patch('msplatform.execution.native_source_guard.guard_stopped_store_evidence',side_effect=guard):
            result=owner._condition_action(self.session,context=SimpleNamespace(),artifact_store=object(),
                script=self.script,arguments={},limits={},source_records=[],policy={},retention={},
                committed_new_bytes=1,phased_prism=False)
        return result,invocation,child_call,handoff

    def test_external_parent_stops_before_followup_and_keeps_original_bound_handoff(self):
        result,invocation,child,handoff=self.parent()
        self.assertEqual(result['status'],'interrupted')
        self.assertEqual(result['summary']['scientific_status'],'interrupted')
        self.assertEqual(invocation.call_count,1)
        self.assertEqual(child.call_count,1)
        record=json.loads(handoff.read_text())['workpoint_manifest']
        self.assertEqual(record,result['summary']['workpoint_manifest'])
        self.assertEqual(json.loads(self.session.run_config.read_text())['inputs']['condition_workpoint_handoff'],str(handoff))
        from msplatform.execution.manifest_publication import build_run_manifest
        from msplatform.execution.retention import retention_api
        config=json.loads(self.session.run_config.read_text())
        config.update(schema_version=2,run_id='20261203_150000__sim__simion__condition',
            project='multi_reflection_tof',mode='mr_condition',
            artifact_retention={'policy_version':1,'class':'compact'})
        self.session.run_config.write_text(json.dumps(config))
        manifest=build_run_manifest(self.session.run_config,'interrupted',retention_api=retention_api)
        bound=manifest['inputs']['condition_workpoint_handoff']
        self.assertEqual((bound['path'],bound['bytes'],bound['sha256']),
            (str(handoff),file_record(handoff)['bytes'],file_record(handoff)['sha256']))
        self.assertEqual(list(manifest['inputs']),['condition_workpoint_handoff'])

    def test_nonexternal_parent_uses_warning_without_launching_evaluation(self):
        result,_,child,_=self.parent(external=False)
        self.assertEqual(result['status'],'success')
        self.assertTrue(result['summary']['workflow_outcome'].startswith('warning_'))
        self.assertEqual(child.call_count,1)

    def test_wrong_bound_source_scientific_status_or_missing_summary_prevents_followup(self):
        for options in ({'project':'foreign'},{'scientific_status':'success'},{'bound':False},
                        {'external':False,'outcome':'execution_failed_recovery_pending'}):
            with self.subTest(options=options):
                child=self.root/'child'
                if child.exists():
                    for item in child.iterdir():item.unlink()
                    child.rmdir()
                with self.assertRaises(ValueError):self.parent(**options)


if __name__=='__main__':unittest.main()
