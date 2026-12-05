"""Exact historical reader graph with inert wire metadata, never native qualification."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from msplatform.io.manifest_records import file_record
from msplatform.results.historical_joint_source import hold_historical_centroid_projection


def fixture(root,*,status='success',stopped=True,unbound=False):
    root.mkdir();(root/'results').mkdir();(root/'inputs').mkdir()
    def write(name,value):
        path=root/name;path.write_text(json.dumps(value),encoding='utf-8');return file_record(path,'required_evidence')
    canonical=root/'results/state.csv';canonical.write_text('unchanged inert canonical table bytes')
    state=file_record(canonical,'required_evidence')
    mother=write('results/mother.json',{'outputs':{'component_particle_state':state,'source_census':state}})
    source=write('results/probe.json',dict(role='mrtof_measured_exit_centroid_probe_source',
        inputs={'mother_source_receipt':mother},outputs={'component_particle_state':state}))
    contract=write('inputs/trajectory.json',{'original_scientific_author':True})
    binding=write('inputs/binding.json',{'sources':{'scalar_pa':'retained-not-opened.pa'}})
    preparation=write('results/preparation.json',dict(source_mode='centroid_probe',launched_particle_count=1,
        mother_particle_count=1,expected_particle_ids=[1],source_receipt=source,field_binding=binding,trajectory_contract=contract))
    log=root/'results/flight.log';log.write_text('INERT_ONLY: not a simulator execution')
    projection=write('results/controller_projection.json',dict(schema_version=1,
        role='mrtof_measured_exit_centroid_controller_projection',
        inputs={'preparation':preparation,'source_receipt':source,'log':file_record(log,'required_evidence')},
        observation={'events':[],'physical_potential_evaluated':False,'full_population_qualified':False},
        materialization={'source_projection':'measured_exit_centroid'}))
    audit=write('results/audit.json',{'inert_authored_target_evidence':True})
    target=write('results/target.json',{'inputs':{'mother_source_receipt':mother,'trajectory_contract':contract,'interface_energy_field_audit':audit}})
    request=write('inputs/execution_request.json',dict(schema_version=1,role='run_artifact_workflow_request',
        package={'project':'instrument_assembly','mode':'prepared_joint','run_id':root.name}))
    config=write('run_config.json',dict(project='instrument_assembly',mode='prepared_joint',run_id=root.name,
        inputs={'execution_request':request['path'],'trajectory_contract':contract['path'],'field_binding':binding['path']}))
    summary=write('summary.json',dict(status=status,writers_stopped=stopped))
    completion=write('results/execution_completion.json',dict(schema_version=1,role='run_artifact_workflow_completion',
        project='instrument_assembly',run_id=root.name,status=status,run_config=config,execution_request=request,
        writer_completion={'operations':[{'operation_id':'INERT_METADATA_ONLY'}],'resource_releases':[]}))
    outputs=[mother,source,preparation,projection,audit,target,state,file_record(log,'required_evidence'),summary,completion]
    if unbound:outputs.remove(source)
    manifest=write('run_manifest.json',dict(schema_version=2,role='simulation_run_manifest',project='instrument_assembly',
        mode='prepared_joint',run_id=root.name,status=status,run_config=config,
        inputs={'execution_request':request,'trajectory_contract':contract,'field_binding':binding},outputs=outputs))
    return manifest,target,contract,projection


class HistoricalCentroidProjectionTests(unittest.TestCase):
    def test_exact_record_graph_remains_unchanged_and_held_under_explicit_writer_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            records=fixture(Path(directory)/'inert-history');original={p:p.read_bytes() for p in Path(directory).rglob('*') if p.is_file()}
            # This injected callback tests the existing historical protocol
            # endpoint, not actual stopped-process/native evidence.
            policy=Mock()
            with hold_historical_centroid_projection(*records[:3],writer_validator=policy) as selected:
                self.assertEqual(selected['projection_record'],records[3])
                self.assertEqual(selected['projection']['materialization']['source_projection'],'measured_exit_centroid')
                if __import__('os').name=='nt':
                    for record in records:
                        with self.assertRaises(PermissionError):Path(record['path']).write_text('tamper')
            policy.assert_called_once();self.assertTrue(policy.call_args.kwargs['require_process_identity'])
            self.assertEqual(original,{p:p.read_bytes() for p in original})

    def test_missing_stop_proof_failed_source_wrong_hash_and_unbound_source_are_refused(self):
        for fault in ('writer','stopped','failed','sha','unbound'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as directory:
                records=list(fixture(Path(directory)/'inert-history',status='failed' if fault=='failed' else 'success',
                    stopped=fault!='stopped',unbound=fault=='unbound'))
                if fault=='sha':records[0]=dict(records[0],sha256='0'*64)
                policy=Mock(side_effect=ValueError('NO_ACTUAL_STOP_PROOF')) if fault=='writer' else Mock()
                with self.assertRaises(ValueError):
                    with hold_historical_centroid_projection(*records[:3],writer_validator=policy):pass

    def test_readonly_analysis_never_uses_inert_metadata_as_actual_writer_proof(self):
        from msplatform.applications.historical_centroid_analysis import analyze_historical_centroid_trial
        from msplatform.contracts.native_process_receipt import validate_writer_completion
        with tempfile.TemporaryDirectory() as directory:
            records=fixture(Path(directory)/'inert-history')
            with self.assertRaises((ValueError,KeyError)):
                with analyze_historical_centroid_trial(*records[:3], writer_validator=validate_writer_completion):pass

    def test_analysis_requires_explicit_writer_authority_before_reading(self):
        from msplatform.applications.historical_centroid_analysis import analyze_historical_centroid_trial
        with tempfile.TemporaryDirectory() as directory:
            records=fixture(Path(directory)/'inert-history')
            original={p:p.read_bytes() for p in Path(directory).rglob('*') if p.is_file()}
            with self.assertRaises(TypeError):
                analyze_historical_centroid_trial(*records[:3])
            policy=Mock(side_effect=ValueError('EXPLICIT_WRITER_REJECTED'))
            with self.assertRaisesRegex(ValueError,'EXPLICIT_WRITER_REJECTED'):
                with analyze_historical_centroid_trial(*records[:3],writer_validator=policy):pass
            policy.assert_called_once()
            self.assertTrue(policy.call_args.kwargs['require_process_identity'])
            self.assertEqual(original,{p:p.read_bytes() for p in original})

    def test_history_reader_does_not_own_reanalysis_or_launch_a_controller(self):
        from msplatform.applications import historical_centroid_analysis, mr_condition_execution
        from msplatform.results import historical_joint_source

        self.assertFalse(hasattr(historical_joint_source, "analyze_historical_centroid_trial"))
        self.assertFalse(hasattr(historical_joint_source, "load_measured_centroid_closure_target"))
        self.assertFalse(hasattr(historical_centroid_analysis, "main"))
        self.assertFalse(hasattr(mr_condition_execution, "analyze_historical_centroid_trial"))

    def test_changed_projection_reference_cannot_be_substituted_or_trigger_pa_io(self):
        with tempfile.TemporaryDirectory() as directory:
            records=list(fixture(Path(directory)/'inert-history'));record=records[3]
            document=json.loads(Path(record['path']).read_bytes());document['inputs']['source_receipt']['sha256']='0'*64
            Path(record['path']).write_text(json.dumps(document))
            # Even newly hashing the manifest cannot replace its original
            # bound projection bytes; the actual small record guard denies it.
            with self.assertRaises(ValueError):
                with hold_historical_centroid_projection(*records[:3],writer_validator=Mock()):pass
            self.assertFalse(any(Path(directory).rglob('*.pa')))


if __name__=='__main__':unittest.main()
