from __future__ import annotations

import unittest
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import pandas as pd

from msplatform.analysis.oa_cross_solver import region_metrics
from msplatform.applications.oa_cross_solver_reanalysis import (
    DEFAULT_CONTRACT, compare_field_profiles, compare_particle_trajectories,
)
from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
from msplatform.results.oa_export_comparison import AXIS_KIND, TRAJECTORY_KIND, read_report_comparison_table, open_report_comparison_batches
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.analysis.field_comparison import (
    merge_complete_samples,
    normalized_rms_difference_pct,
)


class FieldComparisonContractTest(unittest.TestCase):
    def test_retired_comparison_modules_have_no_import_or_executable_entry(self):
        for leaf in ('compare_field_profiles', 'compare_particle_trajectories'):
            retired = 'msplatform.workflows.oa_tof_design.' + leaf
            try:
                self.assertIsNone(importlib.util.find_spec(retired))
            except ModuleNotFoundError as error:
                self.assertTrue(retired.startswith(error.name + '.'))
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                    cwd=root, capture_output=True, timeout=20, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"No module named", result.stderr)
                self.assertEqual(list(root.iterdir()), [])

    def test_axis_output_hardlink_cannot_overwrite_a_guarded_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            left, right, contract = root/'left.csv', root/'right.csv', root/'geometry.json'
            for path in (left, right, contract):
                path.write_bytes(b'original input')
            output = root/'output'; output.mkdir()
            (output/'axis_field_metrics.json').hardlink_to(left)
            before = {path: path.read_bytes() for path in (left, right, contract)}
            with self.assertRaises(TypeError):
                compare_field_profiles(left, right, output=output, contract_path=contract)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            self.assertFalse((output/'axis_field_comparison.csv').exists())

    def test_analysis_clis_round_trip_decimal_identity_and_complete_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            c, s = root/'comsol.csv', root/'simion.csv'
            header = 'region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'
            c.write_text(header + ''.join(
                f'{region},{i},89.94434260835371,201.4266955495302,{i},{-2*i},2000\n'
                for region in ('accelerator_source', 'accelerator_full', 'reflectron') for i in range(5)), encoding='utf-8')
            s.write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n' + ''.join(
                f'{region},{i},89.944342608353708,201.42669554953019,{i},2000\n'
                for region in ('accelerator_source', 'accelerator_full', 'reflectron') for i in range(5)), encoding='utf-8')
            out = root/'profiles'
            result = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-axis-field-compare',
                '--comsol', str(c), '--simion', str(s), '--artifact-root', str(out), '--reserve-bytes', '16777216',
                '--contract', str(DEFAULT_CONTRACT)], cwd=root,
                capture_output=True, text=True, encoding='utf-8', timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            publication=json.loads(result.stdout)
            report_path=Path(publication['reports']['axis_field'])
            self.assertEqual(json.loads(report_path.read_text())['status'], 'PASS')
            merged = read_report_comparison_table(report_path,expected_kind=AXIS_KIND).to_pandas()
            self.assertEqual(set(merged.x_mm), {float('89.94434260835371')})
            self.assertEqual(set(merged.y_mm), {float('201.4266955495302')})
            self.assertTrue((report_path.parent/'axis_field_comparison.png').is_file())
            self.assertFalse((report_path.parent/'axis_field_comparison.csv').exists())
            exported=root/'axis-export.csv'
            command=[sys.executable,'-I','-B','-m','msplatform.cli','results','export-csv',
                '--kind','oa-axis-field','--reference',str(report_path),'--artifact-root',str(out),'--output',str(exported)]
            csv_result=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=60,check=False)
            self.assertEqual(csv_result.returncode,0,csv_result.stdout+csv_result.stderr)
            pd.testing.assert_frame_equal(pd.read_csv(exported,float_precision='round_trip'),merged,check_dtype=False)
            exported_before=exported.read_bytes()
            repeated=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=60,check=False)
            self.assertNotEqual(repeated.returncode,0);self.assertEqual(exported_before,exported.read_bytes())
            wrong_kind=list(command);wrong_kind[wrong_kind.index('oa-axis-field')]='oa-trajectory-samples'
            wrong_kind[-1]=str(root/'wrong-kind.csv')
            refused=subprocess.run(wrong_kind,cwd=root,capture_output=True,text=True,timeout=60,check=False)
            self.assertNotEqual(refused.returncode,0);self.assertFalse((root/'wrong-kind.csv').exists())
            old_output=root/'old-output';old_output.mkdir()
            old_csv=old_output/'axis_field_comparison.csv';old_csv.write_bytes(b'original old direct output')
            rejected=subprocess.run([sys.executable,'-I','-B','-m','msplatform.cli','oa-axis-field-compare',
                '--comsol',str(c),'--simion',str(s),'--output',str(old_output),'--contract',str(DEFAULT_CONTRACT),
                '--artifact-root',str(root/'rejected-store'),'--reserve-bytes','16777216'],
                cwd=root,capture_output=True,text=True,timeout=30,check=False)
            self.assertNotEqual(rejected.returncode,0)
            self.assertEqual(old_csv.read_bytes(),b'original old direct output')
            self.assertEqual(list(old_output.iterdir()),[old_csv])
            self.assertFalse((root/'rejected-store').exists())

    def test_axis_store_keeps_exact_math_and_rejects_invalid_hash_before_new_run(self):
        from msplatform.analysis.oa_cross_solver import compute_axis_field_comparison
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left,right,contract=root/'left.csv',root/'right.csv',root/'contract.json'
            frame=pd.DataFrame({'region':[r for r in ('accelerator_source','accelerator_full','reflectron') for _ in range(5)],
                'sample_index':list(range(5))*3,'x_mm':np.full(15,89.94434260835371),
                'y_mm':np.full(15,201.4266955495302),'z_mm':list(range(5))*3,'Ez_V_per_m':np.full(15,2000.)})
            frame.to_csv(left,index=False);frame.to_csv(right,index=False)
            contract.write_bytes(DEFAULT_CONTRACT.read_bytes())
            before={p:p.read_bytes() for p in (left,right,contract)}
            store=ArtifactStore(root/'store');request=OaAxisFieldComparisonRequest(*(file_record(p) for p in (left,right,contract)))
            with patch.object(store,'begin_run',side_effect=AssertionError('invalid hash must precede Store work')):
                broken=OaAxisFieldComparisonRequest(dict(request.comsol,sha256='0'*64),request.simion,request.contract)
                with self.assertRaises((ValueError,AssertionError)):
                    compare_field_profiles(broken,artifact_store=store,budget_bytes=16777216)
            expected,metrics=compute_axis_field_comparison(frame,frame,json.loads(contract.read_text())['geometry_mm'])
            result=compare_field_profiles(request,artifact_store=store,budget_bytes=16777216)
            report=Path(result['reports']['axis_field']);actual=read_report_comparison_table(report,expected_kind=AXIS_KIND).to_pandas()
            pd.testing.assert_frame_equal(actual,expected,check_dtype=False)
            self.assertEqual(json.loads(report.read_text())['regions'],metrics)
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            with self.assertRaises(ValueError):
                read_report_comparison_table(report,expected_kind=TRAJECTORY_KIND)
            with open_report_comparison_batches(report,expected_kind=AXIS_KIND) as (schema,batches):
                self.assertEqual(schema.names,list(expected));self.assertEqual(sum(batch.num_rows for batch in batches),15)
            self.assertFalse(list(Path(result['store_run_path']).glob('results/**/*.csv')))
            self.assertEqual(ArtifactStore(store.root).inspect_run(result['store_run_id']),Path(result['store_run_path']))
            # Detached adversarial data copy exercises typed read semantics;
            # it is never published as a new calculation or native authority.
            import shutil
            import pyarrow.parquet as pq
            detached=root/'invalid-codec';detached.mkdir()
            copied=detached/report.name;copied.write_bytes(report.read_bytes())
            product=detached/'axis_field_comparison.parquet'
            shutil.copyfile(report.parent/product.name,product)
            document=json.loads(copied.read_text())
            document['source_inputs']['comsol_axis_field.csv']['sha256']='0'*64
            copied.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError,'source identities differ'):
                read_report_comparison_table(copied,expected_kind=AXIS_KIND)
            copied.write_bytes(report.read_bytes());document=json.loads(copied.read_text())
            table=pq.read_table(product);metadata=json.loads(table.schema.metadata[b'msplatform'])
            metadata['units']['x_mm']='m'
            pq.write_table(table.replace_schema_metadata({b'msplatform':json.dumps(metadata).encode()}),product)
            document['comparison_product'].update(file_record(product,recorded_path=Path(product.name)))
            copied.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError,'metadata, units'):
                read_report_comparison_table(copied,expected_kind=AXIS_KIND)

    def test_independent_trajectory_uses_exact_paired_ids_and_one_typed_sample_product(self):
        from msplatform.results.paired_source_mapping import write_paired_source_mapping
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);particle=9007199254740993
            observations=pd.DataFrame(dict(particle_id=[particle],initial_x_mm=[0.],initial_y_mm=[0.],
                initial_z_mm=[0.],initial_energy_eV=[5.],COMSOL_tof_us=[5.],SIMION_tof_us=[5.],SIMION_minus_COMSOL_tof_ns=[0.]))
            reference=write_paired_source_mapping(root,observations,left_label='COMSOL',right_label='SIMION',
                provenance={'sample_relationship':'paired_fixed_particles'})
            arrivals=root/'arrivals.json';arrivals.write_text(json.dumps({'source_mapping_product':reference}))
            trajectory,log,contract=root/'trajectory.csv',root/'trace.log',root/'geometry.json'
            trajectory.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n'+''.join(
                f'{particle},{t},0,0,{z}\n' for t,z in ((0,0),(1,10),(2,100),(3,200),(4,100),(5,0))))
            log.write_text('\n'.join(f'TRACE: {particle},{t},0,0,{z},0,0,1,3,fly' for t,z in ((1,10),(2,100),(3,200),(4,100)))+
                f'\nTRACE: detector_crossing ion={particle} t=5 x=0 y=0 z=0 r=0 zmax=200\n')
            contract.write_text(json.dumps({'geometry_mm':{'accelerator_grid2_z':10.,'L_flight':100.,'detector_z':0.}}))
            before={p:p.read_bytes() for p in (trajectory,log,contract,arrivals,root/reference['path'])}
            request=OaTrajectoryComparisonRequest(*(file_record(p) for p in (trajectory,log,contract,arrivals)),(particle,))
            store=ArtifactStore(root/'store')
            result=compare_particle_trajectories(request,artifact_store=store,budget_bytes=16777216)
            path=Path(result['reports']['selected_trajectories']);report=json.loads(path.read_text())
            table=read_report_comparison_table(path,expected_kind=TRAJECTORY_KIND)
            self.assertEqual(set(table['particle_id'].to_pylist()),{particle})
            self.assertEqual(table.num_rows,6);self.assertEqual(report['particles'][str(particle)]['arrival_difference_ns'],0.)
            self.assertFalse((path.parent/'trajectory_comparison_samples.csv').exists())
            self.assertTrue((path.parent/'representative_trajectory_comparison.png').is_file())
            exported=root/'trajectory-export.csv'
            exported_result=subprocess.run([sys.executable,'-I','-B','-m','msplatform.cli','results','export-csv',
                '--kind','oa-trajectory-samples','--reference',str(path),'--artifact-root',str(store.root),
                '--output',str(exported)],cwd=root,capture_output=True,text=True,timeout=60,check=False)
            self.assertEqual(exported_result.returncode,0,exported_result.stdout+exported_result.stderr)
            rows=pd.read_csv(exported,dtype={'particle_id':'int64'},float_precision='round_trip')
            self.assertEqual(set(rows['particle_id']),{particle});self.assertEqual(len(rows),table.num_rows)
            alias=root/'raw-report-alias.csv';alias.hardlink_to(arrivals)
            rejected=subprocess.run([sys.executable,'-I','-B','-m','msplatform.cli','results','export-csv',
                '--kind','oa-trajectory-samples','--reference',str(path),'--artifact-root',str(store.root),
                '--output',str(alias)],cwd=root,capture_output=True,text=True,timeout=60,check=False)
            self.assertNotEqual(rejected.returncode,0);self.assertEqual(alias.read_bytes(),before[arrivals])
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            broken=OaTrajectoryComparisonRequest(request.comsol,request.simion,request.contract,
                dict(request.arrivals_report,sha256='0'*64),(particle,))
            with patch.object(store,'begin_run',side_effect=AssertionError('no invalid source publication')):
                with self.assertRaises((ValueError,AssertionError)):
                    compare_particle_trajectories(broken,artifact_store=store,budget_bytes=16777216)

    def test_merge_rejects_missing_sample_on_either_side(self) -> None:
        left = pd.DataFrame({"sample_id": [1, 2], "value": [10.0, 20.0]})
        right = pd.DataFrame({"sample_id": [1], "value": [10.0]})

        with self.assertRaisesRegex(ValueError, "sample coverage differs"):
            merge_complete_samples(
                left,
                right,
                keys=["sample_id"],
                left_label="COMSOL",
                right_label="SIMION",
            )

    def test_merge_rejects_duplicate_keys(self) -> None:
        left = pd.DataFrame({"sample_id": [1, 1], "value": [10.0, 20.0]})
        right = pd.DataFrame({"sample_id": [1], "value": [10.0]})

        with self.assertRaisesRegex(ValueError, "duplicate sample keys"):
            merge_complete_samples(
                left,
                right,
                keys=["sample_id"],
                left_label="COMSOL",
                right_label="SIMION",
            )

    def test_near_zero_reference_does_not_create_infinite_ratio(self) -> None:
        ratio = normalized_rms_difference_pct(
            np.zeros(3),
            np.asarray([0.0, 1.0e-12, -1.0e-12]),
        )
        self.assertIsNone(ratio["relative_to_reference_rms_pct"])
        self.assertTrue(np.isfinite(ratio["symmetric_scale_pct"]))

    def test_region_metrics_reports_near_zero_samples_without_inf(self) -> None:
        frame = pd.DataFrame(
            {
                "COMSOL_Ez_V_per_m": [0.0, 1.0, 1000.0],
                "SIMION_Ez_V_per_m": [1.0, 2.0, 1001.0],
            }
        )

        metrics = region_metrics(frame)

        self.assertGreater(metrics["near_zero_reference_points"], 0)
        self.assertTrue(np.isfinite(metrics["symmetric_normalized_rms_difference_pct"]))


if __name__ == "__main__":
    unittest.main()
