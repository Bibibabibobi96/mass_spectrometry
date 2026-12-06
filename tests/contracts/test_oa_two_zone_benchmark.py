"""Bounded real two-zone math, immutable T1 admission and one Store product owner."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import sys
import subprocess
import pyarrow.parquet as pq
from msplatform.applications.oa_three_zone_oracle import evaluate_three_zone_oracle
from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
from msplatform.applications import oa_two_zone_benchmark as benchmark
from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest,load_benchmark_input
from msplatform.assembly.models.oa_tof.two_zone_benchmark import compare_two_zone
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products, read_ideal_evaluation_products
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

FIXTURES=Path(__file__).parents[1]/'components/single_reflection_oa_tof_mass_analyzer/analysis/test_support'


def _frozen_numeric_cases():
    from msplatform.assembly.models.oa_tof.three_zone_numerics import ThreeZoneNumerics,_evaluate_outer
    from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource
    from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry,InnerSolution,PhysicsGateLimits
    frozen=json.loads((FIXTURES/'three_zone_numeric_parity_witness_v1.json').read_text())
    encoded=json.dumps(frozen,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if sha256(encoded).hexdigest() != '689e790723287a7617c45aa08a88526a0864d86806a947d287b99d8063920e9c':
        raise AssertionError('frozen pre-cut witness identity differs')
    source={key:value for key,value in frozen['source'].items() if key!='charge_sign'}
    context=ThreeZoneNumerics(source=AffineSource.from_velocity(**source),
        reflectron=ReflectronGeometry(**frozen['reflectron']),mass_to_charge_th=source['mass_to_charge_th'],
        nominal_energy_per_charge_v=frozen['nominal_energy_per_charge_v'],
        physics_limits=PhysicsGateLimits(**frozen['physics_limits']),root_policy=frozen['root_policy'],
        scientific_gates=frozen['scientific_gates'],sampling_policy=frozen['sampling_policy'],
        theory_domain=frozen['theory_domain'],ranking_policy=frozen['ranking_policy'],
        branch_reference_id=frozen['root_policy']['three_zone_branch_reference_fixture_id'],
        branch_reference_inner=InnerSolution(**frozen['branch_reference_inner']))
    for case in frozen['cases']:
        expected=case['expected_record']
        actual=_evaluate_outer(context,case['outer'],three_zone=case['three_zone'],row_id=expected['row_id'])
        yield frozen, case['three_zone'], expected, actual


def _reference_openblas_core(package):
    """Observe the linked wheel library, never load a second OpenBLAS."""
    import ctypes

    libdir=Path(package.__file__).resolve().parent.with_name(package.__name__+'.libs')
    cores=[]
    for path in libdir.glob('*openblas*'):
        try:
            if sys.platform == 'win32':
                handle=ctypes.windll.kernel32.GetModuleHandleW
                handle.argtypes=[ctypes.c_wchar_p]
                handle.restype=ctypes.c_void_p
                if not (loaded := handle(str(path))):
                    continue
                lib=ctypes.CDLL(str(path),handle=loaded)
            else:
                lib=ctypes.CDLL(str(path),mode=os.RTLD_NOLOAD|os.RTLD_NOW)
        except OSError:
            continue
        for symbol in ('scipy_openblas_get_corename64_', 'scipy_openblas_get_corename',
                       'openblas_get_corename64_', 'openblas_get_corename'):
            if (read_core := getattr(lib,symbol,None)) is not None:
                read_core.restype=ctypes.c_char_p
                cores.append(read_core().decode('ascii'))
                break
    return cores


def _run_numeric_reference():
    import numpy as np
    import scipy
    import scipy.linalg

    np.linalg.solve([[2.]], [4.])
    scipy.linalg.solve([[2.]], [4.])
    if (np.__version__,scipy.__version__) != ('2.4.6','1.17.1'):
        raise AssertionError('OA exact reference requires the locked NumPy/SciPy pair')
    for package in (np,scipy):
        if (cores := _reference_openblas_core(package)) != ['Haswell']:
            raise AssertionError(f'{package.__name__} OA reference kernel not admitted: {cores}')
    verifier=unittest.TestCase()
    for _, three_zone, expected, actual in _frozen_numeric_cases():
        verifier.assertEqual(actual.record,expected,f'three_zone={three_zone}')
        verifier.assertTrue(actual.eligible)


class OaTwoZoneBenchmarkTests(unittest.TestCase):
    def setUp(self):
        blocked=patch('msplatform.execution.run_session.RunSession.run_process',side_effect=AssertionError('software math only'))
        blocked.start();self.addCleanup(blocked.stop)

    def store(self,root):
        return ArtifactStore(root,safety_bytes=0,high_water_bytes=100_000_000,low_water_bytes=80_000_000)

    def oracle(self,store,source=FIXTURES/'three_zone_oracle_numerical_fixture_v1.json'):
        return evaluate_three_zone_oracle(OaThreeZoneOracleRequest(source),artifact_store=store)

    def test_complete_comparison_is_cold_and_keeps_real_oracle_and_input_held(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store')
            oracle_input=root/'oracle.json';source=root/'benchmark.json'
            shutil.copyfile(FIXTURES/'three_zone_oracle_numerical_fixture_v1.json',oracle_input)
            shutil.copyfile(FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json',source)
            parent=self.oracle(store,oracle_input);self.assertEqual(parent['scientific_status'],'PASS')
            original=benchmark.compare_two_zone
            parent_report=Path(parent['report_path']);before={path:path.read_bytes() for path in (oracle_input,source,parent_report)}
            observed=[]
            def compute(*args,**kwargs):
                if sys.platform=='win32':
                    for path in (source,parent_report):
                        with self.assertRaises(PermissionError):path.write_bytes(b'cannot mutate held evidence')
                outcome=original(*args,**kwargs);observed.extend(outcome.rows);return outcome
            with patch.object(benchmark,'compare_two_zone',side_effect=compute):
                result=benchmark.evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(source,parent['run_id']),artifact_store=store)
            self.assertTrue(result['comparison_complete']);self.assertFalse(result['target_met'])
            self.assertEqual(result['scientific_assessment'],'TWO_ZONE_TARGET_NOT_MET_IN_FROZEN_DOMAIN_BRANCH')
            cold=ArtifactStore(store.root).inspect_run(result['run_id'])
            report=json.loads((cold/'results/benchmark_report.json').read_text())
            tables=read_ideal_evaluation_products(cold/'results',report['products'])
            self.assertEqual((tables['rows'].num_rows,tables['root_audits'].num_rows),(2,2))
            self.assertEqual(report['coverage']['accepted_unique_root_rows'],2)
            self.assertAlmostEqual(report['mass_to_charge_th'],100.00000013971305)
            rows=tables['rows'].to_pylist(); roots=tables['root_audits'].to_pylist()
            for actual,expected in zip(rows,observed,strict=True):
                self.assertEqual(actual['metrics'],expected.record['metrics'])
                selected=next(item for item in roots if item['root_id']==actual['selected_root_id'])
                self.assertEqual(selected['inner'],expected.record['inner'])
                self.assertEqual(selected['post_root_audit']['post_root_passed'],expected.record['post_root_audit']['workflow_post_root_passed'])
            self.assertEqual(set(path.name for path in (cold/'results').iterdir()),{'benchmark_report.json','rows.parquet','root_audits.parquet'})
            self.assertNotIn('rows',set(report)-{'coverage'})
            self.assertNotIn('stage_id',report);self.assertNotIn('campaign_id',report)
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            oracle_input.unlink();source.unlink()
            self.assertEqual(ArtifactStore(store.root).inspect_run(result['run_id']),cold)
            self.assertEqual(ArtifactStore(store.root).inspect_run(parent['run_id']),Path(parent['published_run']))

    def test_original_100_and_explicit_524_failed_oracles_block_before_any_benchmark_owner(self):
        for mass in (100.,524.):
            with self.subTest(mass=mass),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);store=self.store(root/'store')
                oracle_doc=json.loads((FIXTURES/'three_zone_oracle_input_v1.json').read_text())
                oracle_doc['source']['mass_to_charge_th']=mass
                source_doc=json.loads((FIXTURES/'two_zone_benchmark_reference_input_v1.json').read_text())
                source_doc['source']=oracle_doc['source']
                oracle_path=root/'oracle.json';source=root/'benchmark.json'
                oracle_path.write_text(json.dumps(oracle_doc));source.write_text(json.dumps(source_doc))
                parent=self.oracle(store,oracle_path);self.assertEqual(parent['scientific_status'],'FAIL')
                with patch.object(store,'begin_run',side_effect=AssertionError('no new benchmark owner')), \
                     patch.object(benchmark,'compare_two_zone',side_effect=AssertionError('no root evaluation')):
                    with self.assertRaisesRegex(ValueError,'genuine PASS oracle'):
                        benchmark.evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(source,parent['run_id']),artifact_store=store)

    def test_other_store_or_other_physical_source_cannot_supply_oracle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');foreign=self.store(root/'foreign')
            parent=self.oracle(foreign)
            request=OaTwoZoneBenchmarkRequest(FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json',parent['run_id'])
            with patch.object(store,'begin_run',side_effect=AssertionError('no owner')):
                with self.assertRaisesRegex(ValueError,'selected ArtifactStore'):
                    benchmark.evaluate_two_zone_benchmark(request,artifact_store=store)
            source=root/'other_source.json';document=json.loads((FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json').read_text())
            document['source']['mass_to_charge_th']=524.;source.write_text(json.dumps(document))
            with patch.object(foreign,'begin_run',side_effect=AssertionError('no owner')):
                with self.assertRaisesRegex(ValueError,'identities differ'):
                    benchmark.evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(source,parent['run_id']),artifact_store=foreign)

    def test_false_pass_claim_in_an_adversarial_fixture_is_recomputed_and_rejected(self):
        # This deliberately poisoned SOFTWARE fixture is never a scientific
        # positive. Ordinary Store byte closure alone cannot prove an oracle.
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store')
            failed=self.oracle(store,FIXTURES/'three_zone_oracle_input_v1.json')
            original=Path(failed['published_run']);run_id,work=store.begin_run()
            with store.run_writer(run_id):
                store.mark_running(run_id)
                for path in original.iterdir():
                    if path.name=='run_manifest.json':continue
                    if path.is_dir():shutil.copytree(path,work/path.name)
                    else:shutil.copyfile(path,work/path.name)
                (work/'negative_fixture_only.txt').write_text('Adversarial false PASS claim; must never authorize scientific work.')
                path=work/'results/oracle_report.json';report=json.loads(path.read_text())
                report.update(status='PASS',scientific_assessment='THEORY_ORACLE_SUPPORTED')
                for key in ('fixture_passed','derivative_fixture_passed','eta_zero_passed','focus_translation_policy_passed'):report['facts'][key]=True
                path.write_text(json.dumps(report));store.publish_run(work,run_id=run_id)
            with patch.object(store,'begin_run',side_effect=AssertionError('no new benchmark owner')), \
                 patch.object(benchmark,'compare_two_zone',side_effect=AssertionError('no root evaluation')):
                with self.assertRaisesRegex(ValueError,'PASS claim does not match'):
                    benchmark.evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(FIXTURES/'two_zone_benchmark_reference_input_v1.json',run_id),artifact_store=store)

    def test_typed_products_reject_units_identity_and_payload_drift(self):
        source=FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json';document,context,rows=load_benchmark_input(source)
        outcome=compare_two_zone(context,rows,sufficiency_limits=document['sufficiency_limits'])
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);references=write_ideal_evaluation_products(root,outcome.rows,ranked_rows=outcome.ranked,
                input_sha256=file_record(source)['sha256'],accelerator_zones_by_row={row.record['row_id']:2 for row in outcome.rows})
            read_ideal_evaluation_products(root,references)
            mixed={key:dict(value) for key,value in references.items()};mixed['root_audits']['input_sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'identities differ'):read_ideal_evaluation_products(root,mixed)
            path=root/'rows.parquet';table=pq.read_table(path);metadata=json.loads(table.schema.metadata[b'msplatform'])
            metadata['units']['geometry']='m';pq.write_table(table.replace_schema_metadata({b'msplatform':json.dumps(metadata).encode()}),path)
            rebound={key:dict(value) for key,value in references.items()};rebound['rows'].update(file_record(path,recorded_path=Path(path.name)))
            with self.assertRaisesRegex(ValueError,'units'):read_ideal_evaluation_products(root,rebound)
            with self.assertRaises((ValueError,AssertionError)):read_ideal_evaluation_products(root,references)

    def test_shared_two_and_three_zone_math_matches_frozen_pre_cut_records(self):
        from numpy._core._multiarray_umath import __cpu_features__
        from sysconfig import get_platform

        if get_platform() not in ('win-amd64','linux-x86_64'):
            self.skipTest('exact Haswell reference outside its governed x64 platforms; default math tested separately')
        self.assertTrue(all(__cpu_features__.get(key,False) for key in
            ('SSSE3','SSE41','SSE42','POPCNT','AVX','AVX2','FMA3','F16C','BMI','BMI2')),
            'OA exact reference not admitted: required Haswell/OS feature support is absent')
        root=Path(__file__).resolve().parents[2]
        child=f"""
from pathlib import Path
import sys
from unittest.mock import patch
root=Path(sys.argv[1]).resolve()
sys.path[:0]=[str(root/'src'),str(root)]
import msplatform
if Path(msplatform.__file__).resolve() != root/'src/msplatform/__init__.py':
    raise AssertionError('OA exact reference loaded msplatform from outside the selected source checkout')
from {__name__} import _run_numeric_reference
with patch('msplatform.execution.run_session.RunSession.run_process',side_effect=AssertionError('software math only')):
    _run_numeric_reference()
"""
        completed=subprocess.run([sys.executable,'-I','-B','-c',child,str(root)],cwd=root,
            env=dict(os.environ,OPENBLAS_CORETYPE='Haswell'),capture_output=True,text=True,timeout=30)
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)

    def test_default_math_keeps_frozen_branches_and_existing_scientific_gates(self):
        def discrete_shape(a,b):
            self.assertIs(type(a),type(b))
            if isinstance(b,dict):
                self.assertEqual(a.keys(),b.keys())
                for key in b: discrete_shape(a[key],b[key])
            elif isinstance(b,list):
                self.assertEqual(len(a),len(b))
                for av,bv in zip(a,b,strict=True): discrete_shape(av,bv)
            elif isinstance(b,float):
                self.assertTrue(math.isfinite(a))
            else:
                self.assertEqual(a,b)

        for frozen,three_zone,expected,actual in _frozen_numeric_cases():
            with self.subTest(three_zone=three_zone):
                record=actual.record
                discrete_shape(record,expected)
                self.assertTrue(actual.eligible)
                self.assertEqual(record['outer'],expected['outer'])
                policy=frozen['root_policy']
                limits=frozen['scientific_gates']
                for a,b in zip(record['branch_selection_audit']['accepted_root_summaries'],
                               expected['branch_selection_audit']['accepted_root_summaries'],strict=True):
                    self.assertLessEqual(math.dist(a['coordinates'],b['coordinates']),policy['root_cluster_scaled_distance'])
                    audit=a['post_root_audit']
                    self.assertTrue(audit['physics_gates_passed'])
                    self.assertTrue(audit['workflow_post_root_passed'])
                    for step in ('audit_h_5e_5','audit_h_1e_4'):
                        point=audit[step]
                        self.assertLessEqual(point['root_residual_infinity_norm'],limits['maximum_scaled_derivative_residual'])
                        self.assertLessEqual(point['condition_number'],limits['maximum_scaled_jacobian_condition'])
                        self.assertGreaterEqual(point['reciprocal_condition'],policy['minimum_reciprocal_condition'])
                    cap=policy['post_root_composite_audit']['maximum_cross_step_relative_change']
                    self.assertLessEqual(audit['maximum_jacobian_relative_variation'],cap)
                    self.assertLessEqual(audit['maximum_gamma3_relative_variation'],cap)

    def test_public_calculate_and_cli_publish_evidence_with_retired_benchmark_absent(self):
        from msplatform.compute.api import calculate
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');parent=self.oracle(store)
            source=FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json'
            result=calculate(OaTwoZoneBenchmarkRequest(source,parent['run_id']),artifact_store=store)
            self.assertTrue(result['comparison_complete']);self.assertFalse(result['target_met'])
            command=[sys.executable,'-I','-B','-m','msplatform.cli','oa-two-zone-benchmark',
                     '--input',str(source),'--oracle-run-id',parent['run_id'],'--artifact-root',str(store.root)]
            result=subprocess.run(command,cwd=root,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            report=json.loads(result.stdout)
            self.assertTrue(report['comparison_complete']);self.assertFalse(report['target_met'])
            self.assertEqual(ArtifactStore(store.root).inspect_run(report['run_id']),Path(report['published_run']))
            rejected=subprocess.run([*command,'--stage','T2'],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(rejected.returncode,2)
            for action in ('--plan','--execute'):
                retired='msplatform.workflows.oa_tof_design.run_theory'
                old=subprocess.run([sys.executable,'-I','-B','-m',retired,
                    str(root/'never_read_campaign.json'),action,'--stage','T2','--output-dir',str(root/'no_old_run')],
                    cwd=root,capture_output=True,timeout=30)
                self.assertNotEqual(old.returncode,0)
                missing=(f': No module named {retired}', *(
                    f'Error while finding module specification for {retired!r} '
                    f'(ModuleNotFoundError: No module named {name!r})'
                    for name in ('msplatform.workflows','msplatform.workflows.oa_tof_design',retired)
                ))
                stderr=old.stderr.decode('utf-8').strip()
                self.assertTrue(stderr.endswith(missing),stderr)
                self.assertFalse((root/'no_old_run').exists())
