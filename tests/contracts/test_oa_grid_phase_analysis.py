"""Recorded five-case phase/crop science, source pairing and current typed output."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from msplatform.applications.oa_accelerator_field import _write_grid_phase as analyze_grid_phase, calculate_grid_phase
from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
from msplatform.storage import ArtifactStore
from msplatform.results.oa_grid_phase import read_grid_phase_cases
from msplatform.applications.results_export import export_csv
from msplatform.analysis.oa_grid_phase import analyze_grid_phase_frames


class OaGridPhaseTests(unittest.TestCase):
    def inputs(self, root, count=100):
        z = np.linspace(-1., 1., count)
        particles = pd.DataFrame(dict(Ion=np.arange(1,count+1), X0Mm=.1*z, Y0Mm=.2*z,
            Z0Mm=z, EnergyEv=5.+.3*z, TofUs=72.+.002*z*z+.0001*z))
        field_z = np.linspace(.2,19.6,1941)
        cases = []
        values = [('formal_crop_p0000',0.,0.,.0002), ('expanded_p0000',0.,.2,0.),
                  ('expanded_p0125',.0125,.2,.0001), ('expanded_p0250',.025,.2,.0002),
                  ('expanded_p0375',.0375,.2,.0003)]
        for name, phase, margin, delta in values:
            particle_path, field_path = root/(name+'_particles.csv'), root/(name+'_field.csv')
            particles.assign(TofUs=particles.TofUs+delta).to_csv(particle_path,index=False)
            pd.DataFrame(dict(z_mm=field_z,Ez_V_per_m=(1000.+field_z)*(1.+phase*.001))).to_csv(field_path,index=False)
            cases.append(dict(name=name,phase_mm=phase,back_margin_mm=margin,front_margin_mm=margin,
                              particle_csv=str(particle_path),field_csv=str(field_path)))
        # Version 1 is the historical path-only representation; it declares no source hashes.
        manifest=root/'manifest.json'
        manifest.write_text(json.dumps(dict(schema_version=1,ideal_grid_model='simion_one_row_zero_width_native_transmission',cases=cases)),encoding='utf-8')
        return manifest

    def test_five_cases_exact_pair_deltas_and_one_canonical_table(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); manifest=self.inputs(root)
            originals={path:path.read_bytes() for path in root.iterdir()}
            report=analyze_grid_phase(manifest,output_dir=root/'out')
            self.assertEqual(report['schema_version'],2)
            self.assertNotIn('cases',report)
            self.assertEqual(report['design']['fixed_particles'],100)
            self.assertAlmostEqual(report['aggregate']['phase_mean_tof_span_ns'],.3,places=8)
            self.assertAlmostEqual(report['aggregate']['crop_control_mean_tof_delta_ns_formal_minus_expanded'],.2,places=8)
            table=read_grid_phase_cases(root/'out',report['case_product']).to_pandas().set_index('name')
            self.assertEqual(len(table),5)
            self.assertAlmostEqual(table.loc['expanded_p0125','paired_tof_delta_rms_ns_vs_expanded_p0000'],.1,places=8)
            self.assertEqual(table.loc['expanded_p0000','source_field_relative_rms_vs_expanded_p0000'],0.)
            self.assertEqual(set(path.name for path in (root/'out').iterdir()),
                {'accelerator_grid_phase_cases.parquet','accelerator_grid_phase_metrics.json','accelerator_grid_phase_diagnostics.png'})
            self.assertEqual(originals,{path:path.read_bytes() for path in originals})

    def test_store_publication_cold_read_reference_and_bad_source(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root,12)
            before={p:p.read_bytes() for p in root.iterdir()}
            store=ArtifactStore(root/'store',safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)
            first=calculate_grid_phase(OaGridPhaseRequest(manifest),artifact_store=store,budget_bytes=16000000)
            published=store.inspect_run(first['store_run_id'])
            self.assertEqual(published,Path(first['store_run_path']))
            report=Path(first['report']['path']);self.assertTrue(report.is_file())
            self.assertEqual(file_record(report)['sha256'],first['report']['sha256'])
            cold=read_grid_phase_cases(report.parent,json.loads(report.read_text())['case_product'])
            self.assertEqual(cold.num_rows,5)
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            second=calculate_grid_phase(OaGridPhaseRequest(manifest,report),artifact_store=store,budget_bytes=16000000)
            self.assertEqual(first['aggregate'],second['aggregate'])
            foreign=root/'foreign';foreign.mkdir();foreign_report=foreign/report.name;foreign_report.write_bytes(report.read_bytes())
            with self.assertRaises(ValueError):
                calculate_grid_phase(OaGridPhaseRequest(manifest,foreign_report),artifact_store=store,budget_bytes=16000000)
            alias=json.loads(manifest.read_text());alias['cases'][0]['field_csv']=alias['cases'][0]['particle_csv']
            bad=root/'alias.json';bad.write_text(json.dumps(alias))
            with self.assertRaises(ValueError):
                calculate_grid_phase(OaGridPhaseRequest(bad),artifact_store=store,budget_bytes=16000000)
            self.assertFalse((root/'out').exists())

    def test_store_preserves_failure_and_inputs_when_plot_fails(self):
        import msplatform.visualization.oa_cross_solver as plots
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root,12)
            before={p:p.read_bytes() for p in root.iterdir()}
            store=ArtifactStore(root/'store',safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)
            with patch.object(plots,'plot_grid_phase',side_effect=RuntimeError('plot failed')):
                with self.assertRaisesRegex(RuntimeError,'plot failed') as failure:
                    calculate_grid_phase(OaGridPhaseRequest(manifest),artifact_store=store,budget_bytes=16000000)
            run_id=next(note.removeprefix('Store run_id: ') for note in failure.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertEqual(store.run_status(run_id)['execution_status'],'failed')
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            self.assertFalse((root/'out').exists())

    def test_log_census_and_historical_table_produce_same_phase_metrics(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); historical=self.inputs(root,12)
            document=json.loads(historical.read_text()); current=dict(schema_version=2,
                ideal_grid_model=document['ideal_grid_model'],detector_radius_mm=40.0,cases=[])
            for case in document['cases']:
                rows=pd.read_csv(case['particle_csv']);ion=root/(case['name']+'.ion');log=root/(case['name']+'.log')
                ion.write_text(''.join(f"0,524,1,{r.X0Mm:.17g},{r.Y0Mm:.17g},{r.Z0Mm:.17g},0,0,{r.EnergyEv:.17g},1,0\n" for r in rows.itertuples()),encoding='ascii')
                log.write_text(''.join(f"TRACE: detector_crossing ion={int(r.Ion)} t={r.TofUs:.17g} x=0 y=0 z=0 r=0 zmax=4\n" for r in rows.itertuples()),encoding='utf8')
                current['cases'].append(dict(name=case['name'],phase_mm=case['phase_mm'],back_margin_mm=case['back_margin_mm'],front_margin_mm=case['front_margin_mm'],
                    log=file_record(log),ion=file_record(ion),field=file_record(Path(case['field_csv']))))
            current_path=root/'current.json';current_path.write_text(json.dumps(current),encoding='utf8')
            original={path:path.read_bytes() for path in root.iterdir()}
            old=analyze_grid_phase(historical,output_dir=root/'old')
            new=analyze_grid_phase(current_path,output_dir=root/'new')
            self.assertEqual(old['design'],new['design'])
            for key in old['aggregate']:
                self.assertAlmostEqual(old['aggregate'][key],new['aggregate'][key],places=9)
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            store=ArtifactStore(root/'store',safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)
            saved=calculate_grid_phase(OaGridPhaseRequest(current_path),artifact_store=store,budget_bytes=16000000)
            self.assertEqual(new['aggregate'],saved['aggregate'])
            target=Path(current['cases'][0]['log']['path']);target.write_bytes(target.read_bytes()+b'tamper')
            with self.assertRaises((ValueError,AssertionError)):
                calculate_grid_phase(OaGridPhaseRequest(current_path),artifact_store=store,budget_bytes=16000000)
            self.assertFalse((root/'refused').exists())

    def test_current_reference_robustness_and_smaller_explicit_cohort(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); manifest=self.inputs(root,31)
            first=analyze_grid_phase(manifest,output_dir=root/'first')
            second=analyze_grid_phase(manifest,output_dir=root/'second',
                robustness_reference=root/'first/accelerator_grid_phase_metrics.json')
            self.assertEqual(second['design']['fixed_particles'],31)
            self.assertEqual(second['robustness_vs_reference']['mean_tof_span_absolute_difference_ns'],0.)
            self.assertEqual(first['aggregate'],second['aggregate'])
            path=root/'first/accelerator_grid_phase_cases.parquet'; path.write_bytes(path.read_bytes()+b'drift')
            with self.assertRaises((AssertionError,ValueError)):
                analyze_grid_phase(manifest,output_dir=root/'refused',
                    robustness_reference=root/'first/accelerator_grid_phase_metrics.json')
            self.assertFalse((root/'refused').exists())

    def test_changed_source_duplicate_case_and_field_coordinates_refuse_before_output(self):
        for mode in ('source','case','field','ions'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary); manifest=self.inputs(root)
                data=json.loads(manifest.read_text());case=data['cases'][-1]
                if mode=='case':
                    data['cases'][-1]=data['cases'][0];manifest.write_text(json.dumps(data))
                elif mode=='field':
                    path=Path(case['field_csv']);frame=pd.read_csv(path);frame.loc[0,'z_mm']+=.01;frame.to_csv(path,index=False)
                else:
                    path=Path(case['particle_csv']);frame=pd.read_csv(path)
                    frame.loc[0,'X0Mm' if mode=='source' else 'Ion']+=.1 if mode=='source' else 1000
                    frame.to_csv(path,index=False)
                with self.assertRaises(ValueError):
                    analyze_grid_phase(manifest,output_dir=root/'out')
                self.assertFalse((root/'out').exists())

    def test_old_reference_and_input_hardlink_cannot_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root)
            old=root/'old.json';old.write_text(json.dumps({'status':'PASS','aggregate':{},'design':{}}))
            with self.assertRaisesRegex(ValueError,'current successful'):
                analyze_grid_phase(manifest,output_dir=root/'out',robustness_reference=old)
            self.assertFalse((root/'out').exists())
            (root/'out').mkdir(); alias=root/'out/accelerator_grid_phase_cases.parquet'
            alias.hardlink_to(manifest);original=manifest.read_bytes()
            with self.assertRaisesRegex(ValueError,'aliases'):
                analyze_grid_phase(manifest,output_dir=root/'out')
            self.assertEqual(manifest.read_bytes(),original)
            self.assertEqual(list((root/'out').iterdir()),[alias])

    def test_selected_manifest_and_all_payloads_remain_held_through_plotting(self):
        from msplatform.visualization import oa_cross_solver as plots
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root)
            sources=[manifest,*[Path(case[key]) for case in json.loads(manifest.read_text())['cases']
                                for key in ('particle_csv','field_csv')]]
            before={path:path.read_bytes() for path in sources}
            original=plots.plot_grid_phase
            def observed(*args,**kwargs):
                if sys.platform=='win32':
                    for path in sources:
                        with self.assertRaises(PermissionError):
                            path.write_bytes(b'cannot mutate held input')
                return original(*args,**kwargs)
            with patch.object(plots,'plot_grid_phase',side_effect=observed):
                analyze_grid_phase(manifest,output_dir=root/'out')
            self.assertEqual(before,{path:path.read_bytes() for path in sources})

    def test_public_cli_outside_checkout_and_retired_entry_absent(self):
        old='msplatform.workflows.oa_tof_design.analyze_accelerator_grid_phase'
        try:
            self.assertIsNone(importlib.util.find_spec(old))
        except ModuleNotFoundError as error:
            self.assertTrue(old.startswith(error.name + '.'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root)
            command=[sys.executable,'-I','-B','-m','msplatform.cli','oa-grid-phase',
                '--manifest',str(manifest),'--artifact-root',str(root/'store'),'--reserve-bytes','16000000']
            result=subprocess.run(command,cwd=root,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            receipt=json.loads(result.stdout)
            self.assertEqual(json.loads(Path(receipt['report']['path']).read_text())['schema_version'],2)
            self.assertEqual(ArtifactStore(root/'store').inspect_run(receipt['store_run_id']),Path(receipt['store_run_path']))
            rejected=subprocess.run([*command,'--output-dir',str(root/'out')],cwd=root,capture_output=True,timeout=30)
            self.assertNotEqual(rejected.returncode,0)
            self.assertIn(b'unrecognized arguments',rejected.stderr)
            self.assertFalse((root/'out').exists())
            result=subprocess.run([sys.executable,'-I','-B','-m',old],cwd=root,capture_output=True,timeout=20)
            self.assertNotEqual(result.returncode,0)

    def test_external_csv_matches_original_scientific_summary_and_public_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);manifest=self.inputs(root)
            recorded=json.loads(manifest.read_text())
            particles={case['name']:pd.read_csv(case['particle_csv']).sort_values('Ion').reset_index(drop=True)
                       for case in recorded['cases']}
            fields={case['name']:pd.read_csv(case['field_csv']) for case in recorded['cases']}
            summary,_=analyze_grid_phase_frames(recorded,particles,fields)
            analyze_grid_phase(manifest,output_dir=root/'out')
            source_report=root/'out/accelerator_grid_phase_metrics.json'
            original=summary.to_csv(index=False,lineterminator="\r\n").encode()
            export_source=Path(export_csv("oa-grid-phase-cases",source_report,root/'direct.csv')["path"])
            self.assertEqual(export_source.read_bytes(),original)
            table=root/'out/accelerator_grid_phase_cases.parquet'
            before={path:path.read_bytes() for path in (manifest,source_report,table)}
            command=[sys.executable,'-I','-B','-m','msplatform.cli','results','export-csv',
                     '--kind','oa-grid-phase-cases','--reference',str(source_report)]
            result=subprocess.run([*command,'--output',str(root/'public.csv')],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((root/'public.csv').read_bytes(),original)
            alias=root/'alias.csv';alias.hardlink_to(table)
            for output in (root/'out/forbidden.csv',alias):
                result=subprocess.run([*command,'--output',str(output)],cwd=root,capture_output=True,timeout=30)
                self.assertNotEqual(result.returncode,0)
            self.assertFalse((root/'out/forbidden.csv').exists())
            self.assertEqual(before,{path:path.read_bytes() for path in before})
