"""Frozen packet science, typed empty populations and bounded current reads."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
import zlib

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.applications import ip_post_extraction_diagnostics as application
from msplatform.io.manifest_records import file_record
from msplatform.results import ip_post_extraction as product
from tests.components.ion_processor import test_diagnostics as fixtures
from tests.components.ion_processor.test_support.exporters_witness import decode_ip_exporters_witness


def packet_fixture(root: Path, case="packet_extracted"):
    """Keep old five-file witness unchanged; build a separate current event control."""
    witness_path=Path(__file__).parent/'fixtures/ip_exporters_old_witness.json'
    witness=decode_ip_exporters_witness(witness_path.read_bytes())[case]
    source=root/'original'
    for relative,record in witness['inputs'].items():
        raw=zlib.decompress(base64.b64decode(record['zlib_base64'],validate=True))
        assert len(raw)==record['size'] and hashlib.sha256(raw).hexdigest()==record['sha256']
        path=source/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
    before={path:path.read_bytes() for path in source.rglob('*') if path.is_file()}
    control=root/'current-control';shutil.copytree(source,control)
    with (control/'simion/events.csv').open(newline='') as stream:
        events=list(csv.DictReader(stream))
    config_path=control/'inputs/resolved_model.json';config=json.loads(config_path.read_text())
    config['particle_state_format']='ip_event_parquet_v1'
    config['source']['particle_count']=len({int(row['particle_id']) for row in events if row['event']=='source'})
    config_path.write_text(json.dumps(config),encoding='utf-8')
    (control/'results/particle_state.csv').unlink()
    fixtures.DiagnosticsTests.write_canonical_events(SimpleNamespace(run=control),events)
    return source,control/'results/particle_state.parquet',witness,before


class PostExtractionProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='ip-packet-products-');cls.root=Path(cls.temp.name)
        cls.cases={}
        for case in ('packet_empty','packet_extracted'):
            source,canonical,witness,before=packet_fixture(cls.root/case,case)
            output=cls.root/case/'current-report'
            result=application.export_post_extraction(source,output,canonical_state=canonical)
            cls.cases[case]=(source,output,witness,before,result)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_original_csv_numeric_values_statistics_png_and_raw_bytes(self):
        for case,(source,output,witness,before,result) in self.cases.items():
            with self.subTest(case=case):
                for key,value in witness['outcome'].items():
                    if key!='source_run':self.assertEqual(result[key],value,key)
                for name in product.TABLES:
                    table=product.read_ip_post_extraction_table(file_record(output/'post_extraction_statistics.json'),name)
                    self.assertEqual(table.schema.field('particle_id').type,pa.int64())
                    self.assertEqual(table.num_rows,int(case=='packet_extracted'))
                    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=table.column_names)
                    writer.writeheader();writer.writerows(table.to_pylist())
                    self.assertEqual(hashlib.sha256(stream.getvalue().encode()).hexdigest(),
                        witness['output_sha256']['post_extraction_'+name+'.csv'])
                    self.assertFalse((output/('post_extraction_'+name+'.csv')).exists())
                self.assertEqual(hashlib.sha256((output/'post_extraction_packet.png').read_bytes()).hexdigest(),
                                 witness['output_sha256']['post_extraction_packet.png'])
                metadata=json.loads((output/'post_extraction_packet.metadata.json').read_text())
                self.assertNotIn('observed_crossing',metadata['cohort'])
                self.assertNotIn('tables',metadata['cohort'])
                self.assertEqual(metadata['statistics'],file_record(output/'post_extraction_statistics.json',recorded_path='post_extraction_statistics.json'))
                self.assertEqual(before,{path:path.read_bytes() for path in before})

    def test_multiple_batches_true_int64_and_empty_schema(self):
        _,original,_,_,stats=self.cases['packet_extracted']
        reference=file_record(original/'post_extraction_statistics.json')
        tables={name:product.read_ip_post_extraction_table(reference,name).to_pylist() for name in product.TABLES}
        ids=[1,2**53+1]
        for name,rows in tables.items():
            tables[name]=[dict(rows[0],particle_id=pid) for pid in ids]
        config=dict(baseline={});contract=dict(max_extraction_bracket_us=.02)
        output=self.root/'sparse';output.mkdir()
        refs,context=product.write_post_extraction_tables(output,plane_states=tables['plane_states'],
            common_time_states=tables['common_time_states'],config=config,contract=contract,sources=ids,extracted=ids,statistics=stats)
        current=dict(stats,source_count=2,extracted_count=2,tables=refs,table_context=context)
        path=output/'post_extraction_statistics.json';path.write_text(json.dumps(current),encoding='utf-8')
        with product.open_ip_post_extraction_table(file_record(path),'common_time_states',batch_size=1) as (schema,batches):
            batches=list(batches)
        self.assertEqual(len(batches),2)
        self.assertEqual(pa.Table.from_batches(batches,schema=schema)['particle_id'].to_pylist(),ids)
        _,empty,_,_,_=self.cases['packet_empty']
        with product.open_ip_post_extraction_table(file_record(empty/'post_extraction_statistics.json'),'common_time_states',batch_size=1) as (schema,batches):
            self.assertEqual(list(batches),[])
            self.assertEqual(schema.field('upper_is_acceptance').type,pa.bool_())
        # A duplicate in the second batch must fail even when the consumer stops early.
        selected=current['tables']['common_time_states'];target=output/selected['file']['path']
        data=pq.read_table(target);rows=data.to_pylist();rows[-1]=dict(rows[0])
        pq.write_table(pa.Table.from_pylist(rows,schema=data.schema),target)
        selected['file']=file_record(target,recorded_path=target.name)
        path.write_text(json.dumps(current),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'duplicate/foreign'):
            with product.open_ip_post_extraction_table(file_record(path),'common_time_states',batch_size=1) as (_,batches):next(batches)

    def test_forged_rehashed_semantics_paths_and_source_identity_refuse(self):
        _,original,_,_,_=self.cases['packet_extracted']
        for arm in ('version','units','clock','population','time','path'):
            with self.subTest(arm=arm):
                output=self.root/arm;shutil.copytree(original,output)
                path=output/'post_extraction_statistics.json';stats=json.loads(path.read_text())
                ref=stats['tables']['common_time_states'];target=output/ref['file']['path']
                data=pq.read_table(target);metadata=json.loads(data.schema.metadata[b'msplatform'])
                if arm=='version':metadata['schema_version']=True
                elif arm=='units':metadata['units']['vz_mm_us']='m/s'
                elif arm=='clock':metadata['time_basis']='particle_age_us'
                elif arm=='population':metadata['context']['extracted_ids']=[True]
                elif arm=='time':metadata['context']['packet_time_us']+=1
                else:ref['file']['path']='../outside.parquet'
                if arm!='path':
                    pq.write_table(data.replace_schema_metadata({b'msplatform':json.dumps(metadata,sort_keys=True).encode()}),target)
                    ref['file']=file_record(target,recorded_path=target.name)
                path.write_text(json.dumps(stats),encoding='utf-8')
                with self.assertRaises(ValueError):product.read_ip_post_extraction_table(file_record(path),'common_time_states')
        reference=file_record(original/'post_extraction_statistics.json')
        with self.assertRaises(ValueError):product.read_ip_post_extraction_table(dict(reference,sha256='0'*64),'plane_states')
        for invalid in (True,0,-1,1.0):
            with self.assertRaises(ValueError):
                with product.open_ip_post_extraction_table(reference,'plane_states',batch_size=invalid):pass
        source,_,_,_,_=self.cases['packet_extracted']
        alias=self.root/'source-output-alias';alias.mkdir()
        canonical=alias/'post_extraction_plane_states.parquet'
        shutil.copyfile(self.root/'packet_extracted/current-control/results/particle_state.parquet',canonical)
        before=canonical.read_bytes()
        with self.assertRaises(FileExistsError):
            application.export_post_extraction(source,alias,canonical_state=canonical)
        self.assertEqual(canonical.read_bytes(),before)

    def test_extracted_cohort_without_measured_cadence_keeps_null_time_and_empty_packet(self):
        source,_,_,_,_=self.cases['packet_extracted']
        sparse=self.root/'missing-cadence';shutil.copytree(source,sparse)
        samples=sparse/'simion/samples.csv'
        with samples.open(newline='') as stream:
            reader=csv.DictReader(stream);fields=reader.fieldnames;rows=list(reader)
        with samples.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerow(rows[0])
        before={path:path.read_bytes() for path in sparse.rglob('*') if path.is_file()}
        output=self.root/'unavailable-report'
        canonical=self.root/'packet_extracted/current-control/results/particle_state.parquet'
        result=application.export_post_extraction(sparse,output,canonical_state=canonical)
        self.assertIsNone(result['packet_time_us'])
        self.assertEqual(result['common_time_packet'],{})
        self.assertEqual(result['packet_status'],'No valid recorded sampling intervals')
        reference=file_record(output/'post_extraction_statistics.json')
        self.assertEqual(product.read_ip_post_extraction_table(reference,'plane_states').num_rows,1)
        self.assertEqual(product.read_ip_post_extraction_table(reference,'common_time_states').num_rows,0)
        self.assertEqual(before,{path:path.read_bytes() for path in before})

    def test_explicit_csv_export_from_published_store_uses_same_tables_and_guards(self):
        from msplatform.execution.owner import store_growth_accountant
        from msplatform.applications.results_export import export_csv
        from msplatform.storage import ArtifactStore
        _,original,witness,_,_=self.cases['packet_extracted']
        store=ArtifactStore(self.root/'export-store')
        run_id,work=store.begin_run()
        # Transport-only Store fixture around this test's actual producer output;
        # production publication remains with the ordinary IP app/native owner.
        with store.run_writer(run_id),store.reserve(4*1024**2) as reservation:
            store.mark_running(run_id)
            shutil.copytree(original,work,dirs_exist_ok=True)
            store_growth_accountant(store,reservation,4*1024**2,work)(work)
            _,published=store.publish_run(work,run_id=run_id)
        reference=file_record(published/'post_extraction_statistics.json')
        before={path:path.read_bytes() for path in published.rglob('*') if path.is_file()}
        for name in product.TABLES:
            output=self.root/('explicit-'+name+'.csv')
            export_csv('ip-post-extraction',reference,output,table=name,artifact_root=store.root)
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(),
                witness['output_sha256']['post_extraction_'+name+'.csv'])
        with self.assertRaises(ValueError):
            export_csv('ip-post-extraction',reference,self.root/'wrong-table.csv',table='unknown',artifact_root=store.root)
        self.assertFalse((self.root/'wrong-table.csv').exists())
        with self.assertRaises(ValueError):
            export_csv('ip-post-extraction',reference,published/'source-alias.csv',table='plane_states',artifact_root=store.root)
        with self.assertRaises(ValueError):
            export_csv('ip-post-extraction',reference,self.root/'missing-owner.csv',table='plane_states')
        unregistered=published.with_name('run-unregistered')
        shutil.copytree(published,unregistered)
        rejected=self.root/'unregistered.csv'
        with self.assertRaisesRegex(ValueError, 'run identity differs'):
            export_csv('ip-post-extraction',unregistered/'post_extraction_statistics.json',
                       rejected,table='plane_states',artifact_root=store.root)
        self.assertFalse(rejected.exists())
        self.assertEqual(before,{path:path.read_bytes() for path in before})
