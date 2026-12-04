"""OA ideal-source paired canonical particle data; no vendor execution."""
import ast,json,tempfile,unittest
from pathlib import Path
import numpy as np
import pyarrow as pa
from msplatform.applications.oa_ideal_case import _run_case,build_case_plan,_settings
from msplatform.applications.oa_ideal_replay import _verify_legacy_source,_ideal_case_scientific_projection,_ast_identity
from msplatform.assembly.models.oa_tof.ideal_source_working_points import _working_points
from msplatform.assembly.models.oa_tof.ideal_source_comparison import NumericalSourceSpec,build_numerical_source,propagate_ideal_source
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_ideal_source import open_ideal_case_table

ROOT=Path(__file__).resolve().parents[4]
CONFIG=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'

class IdealPairedParticlesTests(unittest.TestCase):
    def test_real_two_cases_keep_each_source_and_arm_value(self):
        config=json.loads((CONFIG/'experiments/ideal_source_comparison.json').read_text());config['sampling']={'particle_count':100,'replicate_count':1}
        settings=_settings(CONFIG/'analysis_contract.json');points=_working_points(config);plan=build_case_plan(config,73)
        for case in (plan[0],next(row for row in plan if row['stage']=='width_scan')):
            with self.subTest(stage=case['stage']),tempfile.TemporaryDirectory() as temp:
                root=Path(temp);report=_run_case(case,config,points,settings,root);path=root/(case['case_id']+'.json');path.write_text(json.dumps(report),encoding='utf8')
                source=build_numerical_source(NumericalSourceSpec(**config['source']),particle_count=100,seed=case['seed'],full_width_mm=case['full_width_mm'],residual_sigma_m_per_s=case['residual_sigma_m_per_s'])
                with open_ideal_case_table(file_record(path),batch_size=17) as (schema,batches):
                    batches=list(batches);self.assertGreater(len(batches),1);table=pa.Table.from_batches(batches,schema=schema)
                self.assertEqual(table['particle_id'].to_pylist(),list(range(1,101)))
                np.testing.assert_array_equal(table['source_x_mm'].to_numpy(),source.source_x_mm)
                np.testing.assert_array_equal(table['source_velocity_m_per_s'].to_numpy(),source.velocity_z_m_per_s)
                for name in report['arms']:
                    expected=propagate_ideal_source(source,points[name],settings=settings)
                    self.assertEqual(table[name+'__classification'].to_pylist(),expected.classification.tolist())
                    self.assertEqual(table[name+'__tof_us'].to_pylist(),[float(x) if np.isfinite(x) else None for x in expected.tof_us])
                self.assertFalse(list(root.glob('*.csv')))
                original=path.read_bytes();data=root/report['particles']['path'];data.write_bytes(data.read_bytes()+b'tamper')
                with self.assertRaises((ValueError,AssertionError,OSError)):
                    with open_ideal_case_table(file_record(path),batch_size=17):self.fail('tamper accepted')
                self.assertEqual(path.read_bytes(),original)

    def test_real_slope_case_preserves_residual_and_arm_values(self):
        from msplatform.applications.oa_ideal_slope import _record_case,_source,_arms
        config=json.loads((CONFIG/'experiments/ideal_source_affine_slope_scan.json').read_text());config['sampling']={'particle_count':100,'replicate_count':1}
        slope=float(config['source_slopes_m_per_s_per_mm'][0]);settings=_settings(CONFIG/'analysis_contract.json')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);report=_record_case(config,slope,73,root,settings=settings)
            path=root/f'slope_{slope:g}__seed73.json';path.write_text(json.dumps(report),encoding='utf8')
            source=build_numerical_source(_source(config,slope),particle_count=100,seed=73,full_width_mm=config['full_width_mm'],residual_sigma_m_per_s=config['residual_sigma_m_per_s'])
            with open_ideal_case_table(file_record(path),batch_size=19) as (schema,batches):table=pa.Table.from_batches(list(batches),schema=schema)
            np.testing.assert_array_equal(table['source_residual_m_per_s'].to_numpy(),source.residual_m_per_s)
            for name,point in _arms(config,slope).items():
                expected=propagate_ideal_source(source,point,settings=settings)
                self.assertEqual(table[name+'__classification'].to_pylist(),expected.classification.tolist())
                self.assertEqual(table[name+'__tof_us'].to_pylist(),[float(x) if np.isfinite(x) else None for x in expected.tof_us])
            self.assertFalse(list(root.glob('*.csv')))

    def test_unreached_particle_tof_remains_null_and_bad_mother_ids_refused(self):
        from msplatform.results.oa_ideal_source import write_ideal_table
        rows=[(1,0.,0.,'detector_arrival',71.,'lost',None),(2,.1,.2,'lost',None,'detector_arrival',72.)]
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);case={'case_id':'residual_scan__0001','stage':'residual_scan'}
            table=root/(case['case_id']+'__particles.parquet');write_ideal_table(table,'paired-residual',rows)
            report={'case':case,'arms':{name:{'mother_particle_count':2,'detector_arrival_count':1,'full_cohort_reachable':False,'axial_model_reachability_fraction':0.5,'classification_counts':{'detector_arrival':1,'lost':1}} for name in ('three_zone_uncorrelated_setting','three_zone_matched')},'particles':{'path':table.name,'bytes':table.stat().st_size,'sha256':file_record(table)['sha256'],'format':'paired-residual','rows':2}}
            path=root/(case['case_id']+'.json');path.write_text(json.dumps(report),encoding='utf8')
            with open_ideal_case_table(file_record(path),batch_size=1) as (schema,batches):
                values=pa.Table.from_batches(list(batches),schema=schema).to_pylist()
            self.assertIsNone(values[0]['three_zone_matched__tof_us'])
            self.assertIsNone(values[1]['three_zone_uncorrelated_setting__tof_us'])
            table.unlink();write_ideal_table(table,'paired-residual',[(2,*rows[0][1:]),(3,*rows[1][1:])])
            report['particles'].update(bytes=table.stat().st_size,sha256=file_record(table)['sha256']);path.write_text(json.dumps(report),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'mother IDs'):
                with open_ideal_case_table(file_record(path),batch_size=1):self.fail('invalid IDs accepted')

    def test_legacy_producer_science_is_exact_and_writer_changes_fail_closed(self):
        old=(ROOT/'tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_support/legacy_ideal_source_producer.py').read_text()
        current=(ROOT/'src/msplatform/applications/oa_ideal_case.py').read_text();_verify_legacy_source(old)
        get=lambda text: next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name=='_run_case')
        original=_ideal_case_scientific_projection(get(old),current=False)
        self.assertEqual(_ast_identity(original),_ast_identity(_ideal_case_scientific_projection(get(current),current=True)))
        with self.assertRaises(ValueError):
            _ideal_case_scientific_projection(get(current.replace('write_ideal_table(parquet_path, table_name, rows)','write_ideal_table(parquet_path, table_name, ())')),current=True)
        modified=current.replace('particle_count=config["sampling"]["particle_count"]','particle_count=3')
        self.assertNotEqual(_ast_identity(original),_ast_identity(_ideal_case_scientific_projection(get(modified),current=True)))
