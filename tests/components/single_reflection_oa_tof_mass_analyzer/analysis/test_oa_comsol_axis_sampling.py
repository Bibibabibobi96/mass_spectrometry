"""Read-only COMSOL OA axis admission tests; no native execution."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock
from msplatform.adapters.comsol import oa_axis_sampling as subject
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
            with mock.patch.object(subject,'guard_historical_run',historical),mock.patch.object(subject,'guard_formal_v1',assets):
                with subject.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d) as result:self.assertEqual((result[0]['sha256'],result[1]),(m['sha256'],g))
                previous['sha256']='0'*64
                with self.assertRaisesRegex(ValueError,'model identity'):
                    with subject.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d):pass
                previous['sha256']=m['sha256'];recorded.config['inputs']['formal_source_manifest']=str(root/'other.json')
                with self.assertRaisesRegex(ValueError,'input/config'):
                    with subject.guard_saved_axis_sources(flight_manifest=f,formal_manifest=a,diagnostic_manifest=d):pass

    def test_vector_sample_guard_rejects_bad_hash_without_dispatch(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'samples.csv';path.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,1,1,2,3\n')
            record=file_record(path); session=mock.Mock()
            @contextmanager
            def source(**kwargs):yield {'path':'model'}, {'path':'geometry'}
            with mock.patch.object(subject,'guard_saved_axis_sources',source),mock.patch.object(subject,'_execute_sampler') as execute:
                bad=dict(record,sha256='0'*64)
                with self.assertRaises((ValueError,AssertionError,OSError)):
                    subject.execute_saved_vector_sampling(session,flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=bad,limits={})
                execute.assert_not_called()
                execute.return_value={'csv':'result'}
                value=subject.execute_saved_vector_sampling(session,flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=record,limits={})
                self.assertEqual(value['source_simion_samples'],record)
                args=execute.call_args.kwargs
                self.assertEqual(args['operation'],subject.VECTOR_OPERATION)
                self.assertEqual(args['extra_records'],(record,))
                self.assertEqual(args['extra_settings']['OATOF_ACCELERATOR_SAMPLE_CSV'],str(path))

if __name__=='__main__':unittest.main()
