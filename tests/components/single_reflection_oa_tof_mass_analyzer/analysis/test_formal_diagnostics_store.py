"""Read-only comparisons of manifest-bound inert exported data, never native replay."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

from msplatform.adapters.simion.native_completion import retention_api
from msplatform.compute.oa_cross_solver_reanalysis import OaCrossSolverReanalysisRequest, reanalyze_oa_cross_solver
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.results.paired_source_mapping import write_paired_source_mapping
from msplatform.storage import ArtifactStore

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
ROOT = Path(__file__).resolve().parents[4]


def exported_data_fixture(root, *, formal=False):
    """Use explicit synthetic recorded rows to exercise real current serialization/math."""
    flight=root/'20260729_112246__sim__cross__fixture'
    (flight/'logs').mkdir(parents=True)
    trace=flight/'logs/simion_stdout.log'
    trace.write_text(''.join(f'TRACE: {pid},{time},0,0,{z},0,0,1,3,fly\n' for pid in (18,52,97)
        for time,z in ((1,10),(2,700),(3,10),(4,-10)))+''.join(
        f'TRACE: detector_crossing ion={pid} t=5 x=0 y=0 z=0 r=0 zmax=700\n' for pid in (18,52,97)),encoding='utf8')
    def config(directory,mode,inputs):
        path=directory/'run_config.json'
        path.write_text(json.dumps(dict(schema_version=2,run_id=directory.name,project=PROJECT,mode=mode,
            inputs={name:str(value) for name,value in inputs.items()},
            artifact_retention=dict(policy_version=1,**{'class':'compact'},reason=None))),encoding='utf8')
        return path
    publish_run_manifest(config(flight,'formal',{}),'success',output_paths=[trace],retention_api=retention_api)
    contract=root/'resolved_geometry.json'
    contract.write_bytes((ROOT/'src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json').read_bytes())
    geometry=json.loads(contract.read_text())['geometry_mm']
    source=json.loads(contract.read_text())['particle_source']
    diagnostic=root/'20261129_120000__analysis__cross__fixture'
    data=diagnostic/'results';data.mkdir(parents=True)
    rows=[('accelerator_source',1,source['center_z_mm']),('accelerator_full',1,geometry['accelerator_repeller_z']+.3),('reflectron',1,geometry['L_flight']+.5)]
    for label in ('comsol','simion'):
        (data/(label+'_axis_field.csv')).write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n'+''.join(
            f'{region},{index},0,0,{z},10\n' for region,index,z in rows),encoding='utf8')
        (data/(label+'_accelerator_vector_field.csv')).write_text('particle_id,time_us,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n'+''.join(
            f'{pid},1,0,0,10,1,2,3\n' for pid in (18,52,97)),encoding='utf8')
    (data/'comsol_selected_trajectories.csv').write_text('particle_id,time_us,x_mm,y_mm,z_mm\n'+''.join(
        f'{pid},{time},0,0,{z}\n' for pid in (18,52,97) for time,z in ((0,-10),(1,10),(2,700),(3,10),(4,-10),(5,0))),encoding='utf8')
    pairing=data/'particle_pairing';pairing.mkdir()
    observations=pd.DataFrame(dict(particle_id=[18,52,97],initial_x_mm=[0.,0.,0.],initial_y_mm=[0.,0.,0.],
        initial_z_mm=[-10.,-9.,-11.],initial_energy_eV=[5.,5.,5.],COMSOL_tof_us=[5.,5.01,5.02],
        SIMION_tof_us=[5.,5.01,5.02],SIMION_minus_COMSOL_tof_ns=[0.,0.,0.]))
    if formal:
        observations.to_csv(pairing/'source_mapping_particles.csv', index=False)
    else:
        reference=write_paired_source_mapping(pairing,observations,left_label='COMSOL',right_label='SIMION',
            provenance=dict(sample_relationship='paired_fixed_particles',scope='synthetic recorded observation fixture'))
        (pairing/'comparison_metrics.json').write_text(json.dumps(dict(source_mapping_product=reference)),encoding='utf8')
    summary=diagnostic/'summary.json'
    summary.write_text(json.dumps(dict(schema_version=1,role=('oatof_formal_cross_solver_diagnostics_summary' if formal else 'oatof_recorded_release_cross_solver_diagnostics_summary'),
        status='success',particle_ids=[18,52,97],solver_rerun=False,
        **({'source_formal_run_id':flight.name,'formal_modified':False} if formal else
           {'source_recorded_release_run_id':flight.name,'recorded_release_modified':False}))),encoding='utf8')
    inputs=(dict(formal_source_manifest=flight/'run_manifest.json',formal_simion_trace_log=trace,resolved_geometry=contract) if formal else
            dict(manifest=flight/'run_manifest.json',trace=trace,resolved=contract))
    outputs=[summary,*[path for path in data.rglob('*') if path.is_file()]]
    mode = 'formal_cross_solver_diagnostics' if formal else 'recorded_release_cross_solver_diagnostics'
    config_path=config(diagnostic,mode,inputs)
    if formal:
        payload=json.loads(config_path.read_text()); payload['parameters']={'particle_ids':[18,52,97],'solver_rerun':False}
        config_path.write_text(json.dumps(payload),encoding='utf8')
    publish_run_manifest(config_path,'success',output_paths=outputs,retention_api=retention_api)
    return OaCrossSolverReanalysisRequest(file_record(diagnostic/'run_manifest.json'),file_record(flight/'run_manifest.json'),(18,52,97)),diagnostic,flight,contract


class FormalSourceBoundaryTests(unittest.TestCase):
    def test_foreign_stage_fails_before_claim_or_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'output')
            foreign = ArtifactStore(root / 'foreign')
            archive = root / 'archive' / 'assets' / 'native_stage' / 'run_manifest.json'
            # A nested archive-shaped directory must not hide its enclosing writable Store.
            manifest = foreign.root / 'assets' / 'native_stage' / 'nested' / 'assets' / 'native_stage' / 'run_manifest.json'
            for source in (archive, manifest):
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text('{}', encoding='utf-8')
            request = OaCrossSolverReanalysisRequest(file_record(archive), file_record(manifest), (1,))
            for marker_present in (True, False):
                if not marker_present:
                    (foreign.root / '.msplatform-store').unlink()
                    self.assertTrue((foreign.root / 'catalog.sqlite').is_file())
                with (self.subTest(marker_present=marker_present),
                      mock.patch.object(ArtifactStore, '__init__', side_effect=AssertionError('opened input Store')),
                      mock.patch.object(ArtifactStore, 'claim_verified') as claim,
                      mock.patch.object(ArtifactStore, 'begin_run') as publish,
                      mock.patch.object(ArtifactStore, 'reserve') as reserve,
                      self.assertRaisesRegex(ValueError, 'different ArtifactStore')):
                    reanalyze_oa_cross_solver(request, artifact_store=store, budget_bytes=1)
                claim.assert_not_called()
                publish.assert_not_called()
                reserve.assert_not_called()
            self.assertFalse((root / 'archive' / '.msplatform-store').exists())

    def test_shared_guard_routes_owned_and_unmarked_without_reopening(self):
        from msplatform.execution.native_source_guard import guard_supplied_native_stage_manifests

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'store')
            owned = store.root / 'assets' / 'native_stage' / 'run_manifest.json'
            archived = root / 'archive' / 'assets' / 'native_stage' / 'run_manifest.json'
            for path in (owned, archived):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{}', encoding='utf-8')
            owned_record, archive_record = file_record(owned), file_record(archived)
            with mock.patch('msplatform.execution.native_source_guard.guard_store_manifests') as claim:
                with guard_supplied_native_stage_manifests(store, (archive_record, owned_record)):
                    claim.assert_called_once_with(store, [owned_record])
                    claim.return_value.__exit__.assert_not_called()
                claim.return_value.__exit__.assert_called_once()
            self.assertFalse((root / 'archive' / '.msplatform-store').exists())


@unittest.skipUnless(__import__('os').name=='nt','Windows immutable historical input guards')
class FormalDiagnosticsStoreTests(unittest.TestCase):
    def test_exported_data_comparison_publication_preserves_sources_without_native(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            request,diagnostic,flight,contract=exported_data_fixture(root)
            before={path:path.read_bytes() for path in root.rglob('*') if path.is_file()}
            store=ArtifactStore(root/'store',high_water_bytes=100_000_000,low_water_bytes=80_000_000,safety_bytes=0)
            copied=shutil.copyfile
            protected=[]
            def copy_while_guarded(source,target,*args,**kwargs):
                if Path(source) in (contract,flight/'logs/simion_stdout.log'):
                    with self.assertRaises(PermissionError):Path(source).unlink()
                    protected.append(Path(source).name)
                return copied(source,target,*args,**kwargs)
            with mock.patch.object(RunSession,'run_process') as native, \
                    mock.patch('msplatform.applications.oa_cross_solver_reanalysis.shutil.copyfile',side_effect=copy_while_guarded):
                result=reanalyze_oa_cross_solver(request,artifact_store=store,budget_bytes=25_000_000)
            native.assert_not_called()
            self.assertEqual(set(protected),{'resolved_geometry.json','simion_stdout.log'})
            run=Path(result['store_run_path'])
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            self.assertFalse(json.loads((run/'summary.json').read_text())['native_execution'])
            axis=json.loads((run/'results/axis_field/axis_field_metrics.json').read_text())
            self.assertEqual(axis['status'],'PASS')
            self.assertEqual(axis['regions']['accelerator_source']['rms_difference_V_per_m'],0.)
            vector=json.loads((run/'results/accelerator_vector_field/accelerator_vector_field_metrics.json').read_text())
            self.assertEqual(vector['sample_points'],3)
            self.assertFalse((run/'results/accelerator_vector_field/accelerator_vector_field_comparison.csv').exists())
            self.assertTrue((run/'results/accelerator_vector_field/accelerator_vector_field_comparison.parquet').is_file())
            for name in ('axis_field/axis_field_comparison.png','accelerator_vector_field/accelerator_vector_field_comparison.png',
                         'selected_trajectories/representative_trajectory_comparison.png'):
                self.assertGreater((run/'results'/name).stat().st_size,1000)
            trajectory=json.loads((run/'results/selected_trajectories/trajectory_metrics.json').read_text())
            self.assertEqual(set(trajectory['particles']),{'18','52','97'})
            self.assertFalse(any(path.suffix in ('.iob','.mph','.pa0') for path in run.rglob('*')))

    def test_formal_history_is_read_only_and_rejects_bad_authority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            request,diagnostic,flight,contract=exported_data_fixture(root/'first',formal=True)
            other,*_=exported_data_fixture(root/'second',formal=True)
            source=diagnostic/'results/particle_pairing/source_mapping_particles.csv'
            before=source.read_bytes()
            store=ArtifactStore(root/'store')
            with mock.patch.object(RunSession,'run_process') as native:
                from msplatform.execution.native_source_guard import guard_historical_run
                from msplatform.results.oa_cross_solver_history import select_exported_history
                with guard_historical_run(request.diagnostic_manifest, expected_project=PROJECT, expected_mode='formal_cross_solver_diagnostics') as diagnostic_run, guard_historical_run(request.flight_manifest, expected_project=PROJECT, expected_mode='formal') as flight_run:
                    records, reference=select_exported_history(diagnostic_run,flight_run,flight_manifest=request.flight_manifest,particle_ids=request.particle_ids)
                    self.assertEqual(reference['format'],'historical_formal_source_mapping_csv_v1')
                    self.assertEqual(Path(records['particle_pairing/source_mapping_particles.csv']['path']),source)
                self.assertEqual(source.read_bytes(),before)
                for invalid in (OaCrossSolverReanalysisRequest(request.diagnostic_manifest,other.flight_manifest,request.particle_ids),
                                OaCrossSolverReanalysisRequest(request.diagnostic_manifest,request.flight_manifest,(19,))):
                    with self.assertRaises(ValueError):
                        reanalyze_oa_cross_solver(invalid,artifact_store=store,budget_bytes=25_000_000)
                source.write_text('tampered',encoding='utf8')
                with self.assertRaises((ValueError,OSError)):
                    reanalyze_oa_cross_solver(request,artifact_store=store,budget_bytes=25_000_000)
                native.assert_not_called()

    def test_unrelated_sealed_flight_is_not_used_as_a_trace_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            request,*_=exported_data_fixture(root/'first')
            other,*_=exported_data_fixture(root/'second')
            wrong=OaCrossSolverReanalysisRequest(request.diagnostic_manifest,other.flight_manifest,request.particle_ids)
            store=ArtifactStore(root/'store')
            with mock.patch.object(RunSession,'run_process') as native,self.assertRaisesRegex(ValueError,'supplied original flight'):
                reanalyze_oa_cross_solver(wrong,artifact_store=store,budget_bytes=25_000_000)
            native.assert_not_called()
            with store._db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0],0)

    def test_missing_trace_or_changed_contract_fails_closed_without_replay(self):
        for problem in ('missing_trace','changed_contract','changed_export'):
            with self.subTest(problem=problem),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                request,diagnostic,flight,contract=exported_data_fixture(root)
                if problem=='missing_trace':(flight/'logs/simion_stdout.log').unlink()
                elif problem=='changed_contract':contract.write_text('{}')
                else:(diagnostic/'results/comsol_axis_field.csv').write_text('changed')
                store=ArtifactStore(root/'store')
                with mock.patch.object(RunSession,'run_process') as native,self.assertRaises((ValueError,AssertionError,OSError)):
                    reanalyze_oa_cross_solver(request,artifact_store=store,budget_bytes=25_000_000)
                native.assert_not_called()
                with store._db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0],0)

    def test_request_has_no_old_root_selector_and_native_entries_are_absent(self):
        with tempfile.TemporaryDirectory() as external:
            retired = subprocess.run([sys.executable, '-I', '-m', 'msplatform.workflows.oa_recorded_release_diagnostics', '--help'],
                cwd=external, timeout=15, capture_output=True, text=True, check=False)
            self.assertNotEqual(retired.returncode, 0)
            self.assertIn('No module named', retired.stderr)
        self.assertFalse((ROOT/'src/msplatform/workflows/resources/run_cross_solver_diagnostics.ps1').exists())
        with tempfile.TemporaryDirectory() as temporary:
            request,*_=exported_data_fixture(Path(temporary))
            for ids in ((True,),(),(18,18),(-1,)):
                with self.assertRaises(ValueError):
                    OaCrossSolverReanalysisRequest(request.diagnostic_manifest,request.flight_manifest,ids)


if __name__=='__main__':unittest.main()
