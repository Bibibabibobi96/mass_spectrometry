"""Historical measured-flight identity requires actual stopped writer evidence."""
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution.owner import run_managed_stage
from msplatform.results.historical_joint_source import guard_historical_measured_flight, guard_historical_joint_component
from msplatform.io.manifest_records import file_record
from tests.contracts import test_execution_runtime


def _inert_flight(session):
    session.run_process('fixture',executable=Path(sys.executable),arguments=['-c','pass'],role='GATE',stage='software_tests',limits=None)
    output=session.declare_file(session.result_dir/'evidence.json','required_evidence')
    output.write_text('{}',encoding='utf-8')
    return dict(status='success',summary={'fixture':'INERT_ONLY'},output_paths=[str(output)],
        required_output_paths=[str(output)],retention_preserve_paths=[],manifest_extra_fields={})


def _recorded_wire_fixture(root, current_manifest, *, project, mode):
    """New test-only old-wire metadata, retaining actual current process proof."""
    from msplatform.io.manifest_records import record_path
    manifest=json.loads(record_path(current_manifest).read_text(encoding='utf-8-sig'))
    completion_records=[record for record in manifest['outputs']
                        if Path(record['path']).name=='execution_completion.json']
    if len(completion_records)!=1:raise ValueError('fixture requires actual owner completion')
    actual=json.loads(record_path(completion_records[0]).read_text(encoding='utf-8-sig'))
    writer=actual['writer_completion']
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=tuple(item['operation_id'] for item in writer['operations']),
        operations=writer['operations'],resource_releases=writer['resource_releases'],
        powershell_owner=True,require_process_identity=True)
    root.mkdir();(root/'inputs').mkdir();(root/'results').mkdir()
    def write(name,value):
        path=root/name;path.write_text(json.dumps(value),encoding='utf-8')
        return file_record(path,'required_evidence')
    request=write('inputs/execution_request.json',dict(schema_version=1,role='run_artifact_workflow_request',
        package=dict(project=project,mode=mode,run_id=root.name)))
    config=write('run_config.json',dict(project=project,mode=mode,run_id=root.name,
        inputs={'execution_request':request['path']}))
    summary=write('summary.json',dict(status='success',writers_stopped=True))
    completion=write('results/execution_completion.json',dict(schema_version=1,
        role='run_artifact_workflow_completion',project=project,run_id=root.name,status='success',
        run_config=config,execution_request=request,writer_completion=writer))
    evidence=write('results/evidence.json',{'fixture':'explicit recorded wire; actual Python process proof'})
    return write('run_manifest.json',dict(schema_version=2,role='simulation_run_manifest',
        project=project,mode=mode,run_id=root.name,status='success',run_config=config,
        inputs={'execution_request':request},outputs=[summary,completion,evidence]))


@unittest.skipUnless(os.name=='nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),'shared Windows host ledger required')
class HistoricalFlightGuardTests(unittest.TestCase):
    def test_real_owner_writer_proof_and_exact_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);helper=test_execution_runtime.NormalOwnerTests();policy=root/'capacity.json'
            policy.write_text(json.dumps(helper._policy()),encoding='utf-8')
            context=replace(helper._context(root),capacity_policy_path=policy,
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
            context.workspace.mkdir(parents=True)
            args=helper._arguments(root,_inert_flight)
            args.update(descriptor={'project':'instrument_assembly','mode':'prepared_joint','software':[]},
                run_id='20261127_170000__test__python__measured',expected_operation_ids=('fixture',),
                operation_dependencies={},action_record=file_record(Path(__file__),'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            result=run_managed_stage(context,**args)
            original={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            recorded=_recorded_wire_fixture(root/'recorded-flight',result['manifest'],
                project='instrument_assembly',mode='prepared_joint')
            with guard_historical_measured_flight(recorded, writer_validator=validate_writer_completion) as source:
                record=source.output('results/evidence.json')
                with self.assertRaises(PermissionError): Path(record['path']).unlink()
                with self.assertRaises(ValueError): source.output('results/not-listed.json')
            self.assertEqual(original,{p:p.read_bytes() for p in original})
            bad=dict(recorded,sha256='0'*64)
            with self.assertRaises(ValueError):
                with guard_historical_measured_flight(bad, writer_validator=validate_writer_completion): pass

    def test_real_component_owner_proof_and_wrong_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); helper = test_execution_runtime.NormalOwnerTests(); policy = root / 'capacity.json'
            policy.write_text(json.dumps(helper._policy()), encoding='utf-8')
            context = replace(helper._context(root), capacity_policy_path=policy,
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
            context.workspace.mkdir(parents=True)
            args = helper._arguments(root, _inert_flight)
            args.update(descriptor={'project':'dual_pressure_rectilinear_ion_processor',
                'mode':'native_electrode_functional','software':[]},
                run_id='20261127_170001__test__python__component', expected_operation_ids=('fixture',),
                operation_dependencies={}, action_record=file_record(Path(__file__), 'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            result = run_managed_stage(context, **args)
            original={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            recorded=_recorded_wire_fixture(root/'recorded-component',result['manifest'],
                project='dual_pressure_rectilinear_ion_processor',mode='native_electrode_functional')
            with guard_historical_joint_component(recorded, writer_validator=validate_writer_completion) as source:
                record = source.output('results/evidence.json')
                with self.assertRaises(PermissionError): Path(record['path']).unlink()
            self.assertEqual(original,{p:p.read_bytes() for p in original})
            with self.assertRaises(ValueError):
                with guard_historical_measured_flight(recorded, writer_validator=validate_writer_completion): pass
