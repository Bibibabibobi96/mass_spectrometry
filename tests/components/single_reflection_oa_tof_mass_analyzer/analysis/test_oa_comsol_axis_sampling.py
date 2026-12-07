"""Read-only COMSOL OA axis admission tests; no native execution."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock
from msplatform.adapters.comsol import oa_axis_sampling as subject
from msplatform.applications import oa_saved_axis_field as application
import ast
from msplatform.io.manifest_records import file_record

class SavedAxisAdmissionTests(unittest.TestCase):
    def test_exact_flight_model_and_archive_and_mismatches(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); flight=root/'flight.json';formal=root/'asset_manifest.json';diagnostic=root/'diagnostic.json';model=root/'model.mph';geometry=root/'geometry.json'
            for path in (flight,formal,diagnostic,model,geometry):path.write_text(path.name)
            f, a, d, m, g = (file_record(p) for p in (flight,formal,diagnostic,model,geometry))
            previous=dict(m,path=str(root/'old-model.mph'))
            oldflight=SimpleNamespace(manifest={'inputs':{'candidate_mph':previous}},config={'inputs':{'candidate_mph':previous['path']}})
            recorded=SimpleNamespace(manifest={'inputs':{'formal_source_manifest':f,'formal_comsol_model':m}},config={'inputs':{'formal_source_manifest':f['path'],'formal_comsol_model':m['path']}},input=lambda name:g)
            @contextmanager
            def historical(record,**kwargs): yield oldflight if record['path']==f['path'] else recorded
            @contextmanager
            def assets(*args,**kwargs):yield {},{'comsol_model':model}
            with mock.patch.object(application,'guard_historical_run',historical),mock.patch.object(application,'guard_formal_v1',assets):
                with application.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d) as result:self.assertEqual((result[0]['sha256'],result[1]),(m['sha256'],g))
                previous['sha256']='0'*64
                with self.assertRaisesRegex(ValueError,'model identity'):
                    with application.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d):pass
                previous['sha256']=m['sha256'];recorded.config['inputs']['formal_source_manifest']=str(root/'other.json')
                with self.assertRaisesRegex(ValueError,'input/config'):
                    with application.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d):pass

    def test_real_historical_manifest_hash_rejected(self):
        root=Path(r'C:\Users\Liao\mass_spectrometry\artifacts\projects\single_reflection_oa_tof_mass_analyzer')
        flight=root/'runs/20260729_112246__sim__cross__vnext-n1000-r2/run_manifest.json'
        formal=root/'formal/asset_manifest.json'
        diagnostic=root/'runs/20260801_011500__analysis__cross__formal-diagnostics/run_manifest.json'
        if not all(path.is_file() for path in (flight,formal,diagnostic)): self.skipTest('historical witness unavailable')
        f,a,d=map(file_record,(flight,formal,diagnostic))
        with self.assertRaises((ValueError,AssertionError,OSError)):
            with application.guard_saved_axis_sources(flight_manifest=dict(f,sha256='0'*64),formal_manifest=a,diagnostic_manifest=d):pass

    def test_application_keeps_comsol_source_guard_until_publication(self):
        from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); formal=root/'asset_manifest.json';flight=root/'run_manifest.json';diag=root/'other'/'run_manifest.json'
            diag.parent.mkdir()
            for path in (formal,flight,diag):path.write_text('{}')
            a,f,d=map(file_record,(formal,flight,diag));held=[]; events=[]
            @contextmanager
            def source(**kwargs):
                held.append(True)
                try: yield {'path':'model'}, {'path':'geometry'}
                finally: held.pop();events.append('released')
            @contextmanager
            def owner(*args,**kwargs):
                self.assertTrue(held);yield {'parent_run_id':'parent'}
                self.assertTrue(held);events.append('published')
            def stage(*args,**kwargs):
                self.assertTrue(held)
                sample=kwargs['action'].keywords['sample']
                self.assertEqual(sample.keywords['model'],{'path':'model'})
                self.assertEqual(sample.keywords['geometry'],{'path':'geometry'})
                return {'status':'success','manifest':{}}
            policy={'limits':{'transient_run_directory_bytes':1},'artifact_retention':{}}
            launcher = root / 'inert-comsol-launcher.exe'
            matlab = root / 'matlab' / 'bin' / 'matlab.exe'
            matlab.parent.mkdir(parents=True)
            for executable in (launcher, matlab):
                executable.write_bytes(b'Not invoked: tool admission fixture')
            context = SimpleNamespace(tools={'comsol_launcher': launcher, 'matlab_root': matlab.parent.parent})
            with mock.patch.object(application,'guard_saved_axis_sources',source),mock.patch.object(application,'read_stage_policy',return_value=(policy,a)),mock.patch.object(application,'standalone_native_store',owner),mock.patch.object(application,'run_managed_stage',stage):
                application.sample_saved_axis_field(OaSavedAxisFieldRequest('comsol',a,f,d),context=context,artifact_store=object())
            self.assertEqual(events,['published','released'])

    def test_vector_sample_guard_rejects_bad_hash_without_dispatch(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'samples.csv';path.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,1,1,2,3\n')
            record=file_record(path); session=mock.Mock()
            with mock.patch.object(subject,'_execute_sampler') as execute:
                bad=dict(record,sha256='0'*64)
                with self.assertRaises((ValueError,AssertionError,OSError)):
                    subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=bad,limits={},output=path.with_name('raw.csv'))
                execute.assert_not_called()
                execute.return_value={'csv':'result'}
                value=subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=record,limits={},output=path.with_name('raw.csv'))
                self.assertEqual(value['source_simion_samples'],record)
                args=execute.call_args.kwargs
                self.assertEqual(args['operation'],subject.VECTOR_OPERATION)
                self.assertEqual(args['extra_records'],(record,))
                self.assertEqual(args['extra_settings']['OATOF_ACCELERATOR_SAMPLE_CSV'],str(path))
        tree=ast.parse(Path(subject.__file__).read_text(encoding='utf8'))
        self.assertFalse(any(isinstance(n,ast.ImportFrom) and (n.module or '').startswith('msplatform.execution') for n in ast.walk(tree)))

if __name__=='__main__':unittest.main()
