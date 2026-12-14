"""Recorded peak-comparison products and Store publication."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from msplatform.applications.oa_peak_analysis import calculate_peak_comparison
from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
from msplatform.results.oa_peak_comparison_tables import read_comparison_table, read_report_comparison_table
from msplatform.storage.store import ArtifactStore


class PeakComparisonStoreTests(unittest.TestCase):
    def test_paired_store_products_and_tamper(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'left.csv';right=root/'right.csv'
            n=31; z=np.linspace(1,2,n)
            frame=pd.DataFrame({'Ion':np.arange(1,n+1,dtype=np.int64),'TofUs':72+0.02*z**2,
                'XMm':48+z*.01,'YMm':z*.01,'X0Mm':z*.1,'Y0Mm':z*.2,'Z0Mm':z,'EnergyEv':5+z*.1})
            frame.to_csv(left,index=False);other=frame.copy();other['XMm']+=0.1;other.to_csv(right,index=False)
            before=(left.read_bytes(),right.read_bytes())
            store=ArtifactStore(root/'store')
            result=calculate_peak_comparison(OaPeakComparisonRequest(left,right,524.,paired_particle_ids_required=True),artifact_store=store,budget_bytes=20_000_000)
            run=Path(result['store_run_path']);report=json.loads((run/'comparison_metrics.json').read_text(encoding='utf-8'))
            request=json.loads((run/'request.json').read_text(encoding='utf-8'))
            self.assertEqual(request['role'],'oa_recorded_peak_comparison_request')
            self.assertEqual(report['role'],'oa_recorded_peak_comparison')
            self.assertEqual(request['left']['bytes'],len(before[0]))
            self.assertEqual(request['right']['bytes'],len(before[1]))
            self.assertEqual(request['nominal_mass_Da'],524.)
            self.assertTrue(request['paired_particle_ids_required'])
            self.assertTrue(any(record['path'].endswith('oa_peak_analysis.py') for record in request['code']))
            self.assertTrue(all(record['sha256'] and record['bytes'] for record in request['code']))
            self.assertEqual(store.run_status(result['store_run_id'])['execution_status'],'succeeded')
            for field,product in [('comparison_spectra_product','spectra'),('detector_landing_product','landing'),('source_mapping_fits_product','fits')]:
                table=read_comparison_table(run,report[field],product=product)
                self.assertGreater(table.num_rows,0)
            self.assertFalse(any(run.glob('*.csv')))
            self.assertEqual(store.inspect_run(result['store_run_id']),run)
            spectrum=read_report_comparison_table(run/'comparison_metrics.json',product='spectra')
            self.assertEqual(spectrum.num_rows,report['comparison_spectra_product']['rows'])
            self.assertEqual(spectrum.column_names,['standardized_grid','left_density','right_density','left_intensity_normalized','right_intensity_normalized'])
            from msplatform.applications.oa_peak_analysis import load_contract, read_particle_table
            from msplatform.analysis.single_reflection_peak_analysis import compare_peak_frames
            lf,li=read_particle_table(left);rf,ri=read_particle_table(right)
            arrays=compare_peak_frames(lf,rf,524.,load_contract()[1],left_import=li,right_import=ri,left_label='left',right_label='right',paired_particle_ids_required=True)[5]
            for column,key in [('standardized_grid','standardized_grid'),('left_density','left_density'),('right_density','right_density'),('left_intensity_normalized','left_density_normalized'),('right_intensity_normalized','right_density_normalized')]:
                np.testing.assert_array_equal(spectrum[column].to_numpy(),arrays[key])
            landing=read_comparison_table(run,report['detector_landing_product'],product='landing')
            np.testing.assert_allclose(landing['paired_landing_distance_mm'].to_numpy(),0.1,atol=1e-12)
            fits=read_comparison_table(run,report['source_mapping_fits_product'],product='fits')
            np.testing.assert_allclose(fits['right_minus_left_fit_tof_ns'].to_numpy(),0,atol=1e-8)
            self.assertEqual(before,(left.read_bytes(),right.read_bytes()))
            target=run/report['comparison_spectra_product']['path'];raw=target.read_bytes();target.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
            with self.assertRaises((ValueError,AssertionError)):
                read_comparison_table(run,report['comparison_spectra_product'],product='spectra')

    def test_paired_mapping_never_borrows_a_conflicting_or_unrecorded_source(self):
        from msplatform.analysis.single_reflection_peak_analysis import SOURCE_COLUMNS, compare_peak_frames
        from msplatform.applications.oa_peak_analysis import load_contract

        z = np.arange(-2., 3.)
        left = pd.DataFrame(dict(particle_id=[1, 2, 3, 4, 5], tof_us=72 + .001*z + .0001*z**2,
                                 initial_x_mm=.1*z, initial_y_mm=.2*z, initial_z_mm=z, initial_energy_eV=5+.1*z))
        original_id_import = {"particle_id_generated": False}
        settings = load_contract()[1]

        def compare(right, *, paired=True):
            result = compare_peak_frames(left, right, 524., settings, left_import=original_id_import,
                right_import=original_id_import, left_label="left", right_label="right",
                paired_particle_ids_required=paired)
            return result[4], result[8]

        self.assertIsNotNone(compare(left)[1])
        for column in sorted(SOURCE_COLUMNS):
            changed = left.copy()
            changed[column] = changed[column].to_numpy()[::-1]
            with self.subTest(column=column), self.assertRaisesRegex(ValueError, column):
                compare(changed)
        mismatch = left.drop(columns="initial_energy_eV").assign(initial_z_mm=z[::-1])
        with self.assertRaisesRegex(ValueError, "initial_z_mm"):
            compare(mismatch)
        self.assertEqual(compare(mismatch, paired=False)[0]["sample_relationship"], "independent_runs")
        for partial in (left.drop(columns="initial_z_mm"), left.assign(initial_z_mm=np.nan)):
            paired, source = compare(partial)
            self.assertIn("paired_tof_difference", paired)
            self.assertNotIn("source_mapping", paired)
            self.assertIsNone(source)

    def test_request_rejects_bad_pairing(self):
        with self.assertRaises(ValueError):
            OaPeakComparisonRequest(Path('a'),Path('b'),524.,bootstrap_resamples=1)

    def test_independent_landing_keeps_labels_and_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);left=root/'left.csv';right=root/'right.csv'
            frame=pd.DataFrame({'Ion':[1,2,3,4], 'TofUs':[71.9,72,72.1,72.2], 'XMm':[48,49,50,51], 'YMm':[1,2,3,4]})
            frame.to_csv(left,index=False);frame.to_csv(right,index=False)
            published=calculate_peak_comparison(OaPeakComparisonRequest(left,right,524.),artifact_store=ArtifactStore(root/'store'),budget_bytes=20_000_000)
            run=Path(published['store_run_path']);result=json.loads((run/'comparison_metrics.json').read_text())
            table=read_comparison_table(run,result['detector_landing_product'],product='landing')
            self.assertEqual(table.column_names,['particle_id','detector_x_mm','detector_y_mm','solver'])
            self.assertEqual(table['solver'].to_pylist(),['left']*4+['right']*4)
            self.assertFalse((run/'detector_landing_particles.csv').exists())

    def test_output_hardlink_alias_rejected_before_any_write(self):
        from msplatform.applications.oa_peak_analysis import _write_peak_comparison
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'raw.csv';source.write_bytes(b'original')
            output=root/'output';output.mkdir();(output/'comparison_spectra.parquet').hardlink_to(source)
            with self.assertRaisesRegex(ValueError,'aliases'):
                _write_peak_comparison(source,source,output,524.)
            self.assertEqual(source.read_bytes(),b'original')

    def test_stream_landing_multibatch_and_tamper(self):
        from msplatform.results.oa_peak_comparison_tables import write_comparison_table, open_report_comparison_table
        from msplatform.io.manifest_records import file_record
        import pyarrow as pa
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            frame=pd.DataFrame({'particle_id':np.arange(1,10,dtype=np.int64),
                'detector_x_mm':np.arange(9,dtype=float),'detector_y_mm':np.arange(9,dtype=float),
                'solver':['left']*4+['right']*5})
            ref=write_comparison_table(root,'landing',frame,left_label='left',right_label='right',paired=False)
            report=root/'comparison_metrics.json';report.write_text(json.dumps({'detector_landing_product':ref}),encoding='utf-8')
            with open_report_comparison_table(report,product='landing',batch_size=2) as (schema,batches):
                values=list(batches)
                self.assertEqual([x.num_rows for x in values],[2,2,2,2,1])
                self.assertEqual(pa.Table.from_batches(values,schema=schema)['solver'].to_pylist(),frame['solver'].tolist())
                if __import__('os').name == 'nt':
                    with self.assertRaises(PermissionError):
                        (root/ref['path']).unlink()
            table=pq.read_table(root/ref['path'])
            bad=table.set_column(3,table.schema.field(3),pa.array(['left']*8+['alien']))
            pq.write_table(bad,root/ref['path'])
            fixed=dict(file_record(root/ref['path'],recorded_path=Path(ref['path'])),**{k:v for k,v in ref.items() if k not in ('path','exists','bytes','sha256')})
            report.write_text(json.dumps({'detector_landing_product':fixed}),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'solver labels'):
                with open_report_comparison_table(report,product='landing',batch_size=2) as (_,batches):
                    next(batches)  # context exit must validate the unread tail
            raw=(root/ref['path']).read_bytes();(root/ref['path']).write_bytes(raw[:-1]+bytes([raw[-1]^1]))
            with self.assertRaises((ValueError,AssertionError)):
                with open_report_comparison_table(report,product='landing',batch_size=2):
                    pass
