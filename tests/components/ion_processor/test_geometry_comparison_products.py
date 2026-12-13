"""One current Store publication and seven typed geometry populations; inert recorded rows."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import csv
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.applications import ip_geometry_comparison as app
from msplatform.applications.ip_recorded_comparison import load_recorded_case, prepare_spatial_crossings
from msplatform.analysis.ip_extraction_comparison import prepare_statistics
from msplatform.io.manifest_records import file_record
from msplatform.results import ip_geometry_comparison as product
from msplatform.storage import ArtifactStore
from tests.components.ion_processor import test_ip_geometry_comparison as fixture


class GeometryProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary=tempfile.TemporaryDirectory(prefix='ip-geometry-products-')
        cls.root=Path(cls.temporary.name)
        cls.request=fixture.comparison_inputs(cls.root/'original')
        cls.before={p:p.read_bytes() for p in (cls.root/'original').rglob('*') if p.is_file()}
        cls.store=ArtifactStore(cls.root/'store')
        cls.result=app.compare_ion_processor_geometry(cls.request,artifact_store=cls.store,budget_bytes=64*1024**2)
        cls.published=Path(cls.result['store_run_path'])

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_published_complete_tables_keep_original_values_and_one_summary(self):
        cases=[load_recorded_case(Path(c.source_manifest['path']).parent,c.label,include_samples=True,
            include_raw_event_evidence=True) for c in self.request.cases]
        stats,intervals,common=prepare_statistics(cases,allow_empty_common=True)
        app.science.extend_statistics(cases,stats,common)
        planes=list(self.request.extraction_planes_z_mm)
        spatial=[{**c,'states':prepare_spatial_crossings(c,planes),'stages':[f'z_{z:g}_mm' for z in planes]} for c in cases]
        plane_stats,_,_=prepare_statistics(spatial,allow_empty_common=True)
        app.science.extend_statistics(spatial,plane_stats,common)
        census,losses=app.evidence.loss_evidence(cases)
        expected=dict(stage_particles=[r for c in cases for r in c['states']],stage_statistics=stats,
            stage_variance_budget=intervals,plane_particles=[r for c in spatial for r in c['states']],
            plane_statistics=plane_stats,mother_census=census,all_losses=losses)
        for name,rows in expected.items():
            table=product.read_geometry_comparison_table(self.result['summary'],name,store_run_id=self.result['store_run_id'])
            if name in {'mother_census','all_losses'}:
                rows=[{k:None if v=='' else float(v) if k not in product._STRINGS|product._INTS|{'extracted'}
                    and isinstance(v,str) else v for k,v in row.items()} for row in rows]
            self.assertEqual(table.to_pylist(),rows,name)
            if 'particle_id' in table.column_names:
                self.assertEqual(table.schema.field('particle_id').type,pa.int64())
        report=self.published/'results/geometry_comparison'
        self.assertEqual({p.stem for p in report.glob('*.parquet')},set(product.TABLES))
        self.assertFalse(list(report.glob('*.csv')))
        self.assertFalse((report/'comparison_summary.json').exists())
        self.assertEqual(len(list(self.published.rglob('summary.json'))),1)
        self.assertEqual(self.result['exit_statistics'],dict(table='stage_statistics',selection={'stage':'exit_z0'}))
        self.assertEqual(self.store.run_status(self.result['store_run_id'])['execution_status'],'succeeded')
        self.assertEqual(self.before,{p:p.read_bytes() for p in self.before})

    def test_rehashed_forged_table_metadata_and_path_are_refused(self):
        for arm in ('version','units','population','selection','path','summary_population'):
            with self.subTest(arm=arm):
                copied=self.root/arm/self.published.name
                shutil.copytree(self.published,copied)
                summary_path=copied/'summary.json';summary=json.loads(summary_path.read_text())
                ref=summary['tables']['stage_particles'];path=copied/ref['file']['path']
                if arm=='path':
                    ref['file']['path']='../outside.parquet'
                elif arm=='summary_population':
                    summary['mother_count']=True
                else:
                    table=pq.read_table(path);metadata=json.loads(table.schema.metadata[b'msplatform'])
                    if arm=='version':metadata['schema_version']=True
                    elif arm=='units':metadata['units']['vx_mm_us']='m/s'
                    elif arm=='population':metadata['context']['mother_count']=True
                    else:metadata['selection']='only survivors'
                    pq.write_table(table.replace_schema_metadata({b'msplatform':json.dumps(metadata,sort_keys=True).encode()}),path)
                    ref['file']=file_record(path,'required_evidence',recorded_path=path.relative_to(copied).as_posix())
                summary_path.write_text(json.dumps(summary),encoding='utf-8')
                manifest_path=copied/'run_manifest.json';manifest=json.loads(manifest_path.read_text())
                for item in (summary_path,path):
                    record=file_record(item)
                    manifest['files'][item.relative_to(copied).as_posix()]={k:record[k] for k in ('bytes','sha256')}
                manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
                with self.assertRaises(ValueError):
                    product.read_geometry_comparison_table(file_record(summary_path),'stage_particles',store_run_id=self.result['store_run_id'])

    def test_streamed_batches_keep_schema_values_and_global_identity(self):
        with product.open_geometry_comparison_table(self.result['summary'],'stage_particles',batch_size=2,store_run_id=self.result['store_run_id']) as (schema,batches):
            parts=list(batches)
        self.assertGreater(len(parts),1)
        self.assertTrue(all(batch.num_rows<=2 for batch in parts))

        self.assertNotEqual(self.published.name, self.result["store_run_id"])
        with self.assertRaisesRegex(ValueError, "Store identity differs"):
            with product.open_geometry_comparison_table(self.result["summary"], "stage_particles",
                                                        batch_size=2, store_run_id="0" * 32):
                pass
        self.assertEqual(pa.Table.from_batches(parts,schema=schema),
                         product.read_geometry_comparison_table(self.result['summary'],'stage_particles',store_run_id=self.result['store_run_id']))
        copied=self.root/'duplicate'/self.published.name
        shutil.copytree(self.published,copied)
        summary_path=copied/'summary.json';summary=json.loads(summary_path.read_text())
        ref=summary['tables']['stage_particles'];path=copied/ref['file']['path']
        table=pq.read_table(path);rows=table.to_pylist();rows[-1]=dict(rows[0])
        pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),path)
        ref['file']=file_record(path,'required_evidence',recorded_path=path.relative_to(copied).as_posix())
        summary_path.write_text(json.dumps(summary),encoding='utf-8')
        manifest_path=copied/'run_manifest.json';manifest=json.loads(manifest_path.read_text())
        for item in (summary_path,path):
            record=file_record(item)
            manifest['files'][item.relative_to(copied).as_posix()]={k:record[k] for k in ('bytes','sha256')}
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'duplicate scientific identity'):
            with product.open_geometry_comparison_table(file_record(summary_path),'stage_particles',batch_size=2,store_run_id=self.result['store_run_id']) as (_,batches):
                # Even early consumers must validate the later batches before publication.
                next(batches)
        for invalid in (True,0,-1,1.0):
            with self.assertRaises(ValueError):
                with product.open_geometry_comparison_table(self.result['summary'],'stage_particles',batch_size=invalid,store_run_id=self.result['store_run_id']):
                    pass

    def test_public_csv_export_uses_selected_store_and_preserves_published_geometry(self):
        from msplatform.cli import main

        summary = self.published / 'summary.json'
        before = {path: path.read_bytes() for path in self.published.rglob('*') if path.is_file()}
        base = ['results', 'export-csv', '--kind', 'ip-geometry-comparison', '--reference', str(summary),
                '--artifact-root', str(self.store.root)]
        output = self.root / 'geometry-export.csv'
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(main([*base, '--table', 'plane_particles', '--output', str(output)]), 0)
            for name, target in [('plane_particles', output), ('unknown', self.root / 'unknown.csv'),
                                 ('plane_particles', self.published / 'outside-table.csv')]:
                with self.subTest(table=name, target=target), self.assertRaises(SystemExit) as failure:
                    main([*base, '--table', name, '--output', str(target)])
                self.assertEqual(failure.exception.code, 2)
        table = product.read_geometry_comparison_table(self.result['summary'], 'plane_particles',store_run_id=self.result['store_run_id'])
        with output.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[0], table.column_names)
        self.assertEqual(rows[1:], [[str(row[name]) if row[name] is not None else ''
                                     for name in table.column_names] for row in table.to_pylist()])
        self.assertFalse((self.root / 'unknown.csv').exists())
        self.assertEqual(before, {path: path.read_bytes() for path in self.published.rglob('*') if path.is_file()})

    def test_unknown_reference_budget_and_old_output_selector_fail_without_source_writes(self):
        bad=replace(self.request,cases=(replace(self.request.cases[0],source_manifest=dict(
            self.request.cases[0].source_manifest,sha256='0'*64)),self.request.cases[1]))
        with self.assertRaises(ValueError):
            app.compare_ion_processor_geometry(bad,artifact_store=self.store,budget_bytes=64*1024**2)
        for budget in (True,0,-1,1.0):
            with self.assertRaises(ValueError):
                app.compare_ion_processor_geometry(self.request,artifact_store=self.store,budget_bytes=budget)
        with self.assertRaises(TypeError):
            app.compare_ion_processor_geometry(self.request,artifact_store=self.store,budget_bytes=64*1024**2,
                output_directory=Path(self.request.cases[0].source_manifest['path']).parent)
        with self.assertRaises(ValueError):
            product.read_geometry_comparison_table(self.result['summary'],'not_a_table',store_run_id=self.result['store_run_id'])
        self.assertEqual(self.before,{p:p.read_bytes() for p in self.before})
