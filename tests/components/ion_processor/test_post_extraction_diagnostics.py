"""Lightweight regression of automatic observation time and honest empty diagnostics."""
import itertools
import csv
import json
import shutil
from pathlib import Path
import tempfile
import unittest

from msplatform.applications import ip_post_extraction_diagnostics as m
from msplatform.analysis import ip_post_extraction_diagnostics as pure
from msplatform.results.ip_post_extraction import read_ip_post_extraction_table
from msplatform.io.manifest_records import file_record

def row(pid,t):
    return dict(particle_id=pid,t_us=t,x_mm=.1*pid,y_mm=170,z_mm=1-t,vx_mm_us=0,vy_mm_us=0,vz_mm_us=-1)

class AutomaticTimeTests(unittest.TestCase):
    def fixture(self,spacing=.005,shift=0):
        tracks={p:{t+shift:row(p,t+shift) for t in (.995-spacing,.995)} for p in (1,2)}
        crossings={1:row(1,1+shift),2:row(2,1.003+shift)}
        return tracks,crossings
    def test_time_translation(self):
        a=pure.common_packet(*self.fixture(),.02)
        b=pure.common_packet(*self.fixture(shift=200),.02)
        self.assertEqual(len(a[0]),2);self.assertEqual(len(b[0]),2)
        self.assertAlmostEqual(b[1]-a[1],200,places=10)
        self.assertEqual(a[2],'available');self.assertEqual(b[2],'available')
    def test_cadence_changes_observation_time(self):
        a=pure.common_packet(*self.fixture(spacing=.005),.02)
        b=pure.common_packet(*self.fixture(spacing=.002),.02)
        self.assertAlmostEqual(a[3]['first_arrival_margin_us'],.0025)
        self.assertAlmostEqual(b[3]['first_arrival_margin_us'],.001)
        self.assertNotEqual(a[1],b[1])
    def test_missing_records_are_explicit(self):
        result=pure.common_packet({1:{}},{1:row(1,1)},.02)
        self.assertFalse(result[0]);self.assertIsNone(result[1]);self.assertIn('No valid',result[2])
    def test_wide_gap_refuses_fabricated_packet(self):
        result=pure.common_packet(*self.fixture(spacing=.5),.02)
        self.assertFalse(result[0]);self.assertNotEqual(result[2],'available')
    def test_exports_preserve_sources_and_return_written_statistics(self):
        for extracted, historical in itertools.product((False, True), repeat=2):
            with self.subTest(extracted=extracted, historical=historical):
                with tempfile.TemporaryDirectory(prefix='packet_empty_',) as temporary:
                    run=Path(temporary)/'run';out=Path(temporary)/'out'
                    for name in ('inputs','simion','results'):(run/name).mkdir(parents=True)
                    config = {'particle_state_format': 'ip_event_parquet_v1',
                              'source': {'species': {'mass_amu': 524}, 'particle_count': 1},
                              'native_timing': {'pulse_start_us': 0}, 'baseline': {'geometry': {'lp_center_mm': 170}}}
                    (run/'inputs/resolved_model.json').write_text(json.dumps(config))
                    (run/'inputs/diagnostics.json').write_text('{"max_extraction_bracket_us":0.02}')
                    fields=['event','particle_id','reason','t_us',*m.VARS]
                    with (run/'simion/events.csv').open('w',newline='') as stream:
                        w=csv.DictWriter(stream,fieldnames=fields);w.writeheader()
                        events=[('source','none',0),('terminal','timeout',20)]
                        if extracted:events=[('source','none',0),('extraction_exit','acceptance_surface',1),('terminal','acceptance_surface',1)]
                        for event,reason,t in events:
                            w.writerow(dict(event=event,reason=reason,**row(1,t)))
                    with (run/'simion/samples.csv').open('w',newline='') as stream:
                        w=csv.DictWriter(stream,fieldnames=['particle_id','t_us',*m.VARS]);w.writeheader()
                        w.writerows([row(1,.99),row(1,.995)])
                    from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
                    from msplatform.results.ip_particle_state import write_particle_state, read_particle_state
                    canonical = []
                    for event, reason, t in events:
                        observation = row(1, t)
                        state = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                        state.update(particle_id=1, event=event, status='alive', terminal_reason=reason, time_us=t,
                                     axial_z_mm=observation['x_mm'], transverse_x_mm=observation['z_mm'],
                                     transverse_y_mm=observation['y_mm'], velocity_axial_m_s=0.,
                                     velocity_x_m_s=-1000., velocity_y_m_s=0.)
                        canonical.append(state)
                    product = write_particle_state(run, canonical, config)
                    if historical:
                        rows = read_particle_state(product, config=config)
                        product.unlink()
                        product = run/'results/particle_state.csv'
                        with product.open('w', newline='') as stream:
                            writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
                            writer.writeheader(); writer.writerows(rows)
                        config.pop('particle_state_format')
                        (run/'inputs/resolved_model.json').write_text(json.dumps(config))
                    # No panel may depend on the no-longer-consumed synthetic raw events.
                    (run/'simion/events.csv').unlink()

                    saved_product = product.read_bytes()
                    product.unlink()
                    with self.assertRaises(ValueError):
                        m.export_post_extraction(run, out)
                    product.write_bytes(b'corrupt')
                    with self.assertRaises(Exception):
                        m.export_post_extraction(run, out)
                    product.write_bytes(saved_product)
                    sources={p:p.read_bytes() for p in run.rglob("*") if p.is_file()}
                    result=m.export_post_extraction(run,out)
                    self.assertEqual(sources,{p:p.read_bytes() for p in run.rglob("*") if p.is_file()})
                    self.assertEqual(result,json.loads((out/"post_extraction_statistics.json").read_text()))
                    self.assertEqual(result['source_run'],str(run.resolve()))
                    self.assertEqual(result['packet_status'],'available' if extracted else 'no_extracted_ions')
                    self.assertEqual(len(list(out.iterdir())),6)
                    if extracted:
                        self.assertAlmostEqual(result['observed_crossing']['vz_mm_us']['mean'], -1.)
                        self.assertAlmostEqual(result['observed_crossing']['z_mm']['mean'], 0.)
                        self.assertAlmostEqual(result['observed_crossing']['y_mm']['mean'], 170.)
                    for name in ('common_time_states','plane_states'):
                        current=read_ip_post_extraction_table(file_record(out/'post_extraction_statistics.json'),name)
                        self.assertEqual(current.num_rows,int(extracted))
                        self.assertFalse((out/('post_extraction_'+name+'.csv')).exists())
                    metadata=json.loads((out/'post_extraction_packet.metadata.json').read_text())
                    self.assertEqual(metadata['cohort']['extracted_count'],int(extracted))
                    consumed = {Path(record['path']).name for record in metadata['source_records']}
                    self.assertIn(product.name, consumed)
                    self.assertIn('samples.csv', consumed)
                    self.assertNotIn('events.csv', consumed)
                    self.assertEqual(metadata['producer']['path'],str(m.PRODUCER_SOURCE_PATH))
                    self.assertEqual(metadata['producer']['sha256'],m.PRODUCER_SOURCE_SHA256)
                    if extracted and not historical:
                        from msplatform.io.ip_sample_table import FORMAT, NAME, publish_samples
                        from unittest.mock import patch

                        sample = run / 'results' / NAME
                        with (run / 'simion/samples.csv').open(newline='', encoding='utf-8') as stream:
                            publish_samples(sample, (m.numeric(raw) for raw in csv.DictReader(stream)))
                        typed_record = {**file_record(sample), 'format': FORMAT}
                        typed_out = Path(temporary) / 'typed-out'
                        with patch.object(m, 'native_data_directory', side_effect=AssertionError('legacy selection')):
                            typed = m.export_post_extraction(run, typed_out, sample_record=typed_record)
                            with self.assertRaisesRegex(ValueError, 'format differs'):
                                m.export_post_extraction(run, Path(temporary) / 'invalid-typed',
                                                         sample_record={**typed_record, 'format': 'csv'})
                            self.assertFalse((Path(temporary) / 'invalid-typed').exists())
                        self.assertEqual(typed['sample_rows_read'], result['sample_csv_rows_read'])
                        self.assertNotIn('sample_csv_rows_read', typed)
                        for name in ('common_time_states', 'plane_states'):
                            old_table = read_ip_post_extraction_table(file_record(out/'post_extraction_statistics.json'), name)
                            new_table = read_ip_post_extraction_table(file_record(typed_out/'post_extraction_statistics.json'), name)
                            self.assertEqual(new_table.to_pylist(), old_table.to_pylist())
                        typed_meta = json.loads((typed_out/'post_extraction_packet.metadata.json').read_text())
                        self.assertEqual(typed_meta['sample_format'], FORMAT)
                        self.assertEqual([r for r in typed_meta['source_records'] if Path(r['path']).name == NAME],
                                         [{'path': str(sample.resolve()), 'sha256': typed_record['sha256'].lower()}])
                        self.assertNotIn('samples.csv', {Path(r['path']).name for r in typed_meta['source_records']})
                        replay=Path(temporary)/'replay';shutil.copytree(run,replay)
                        origin=Path(temporary)/'origin'/'simion';origin.mkdir(parents=True)
                        samples=origin/'samples.csv';shutil.copyfile(run/'simion/samples.csv',samples)
                        events=origin/'events.csv';events.write_text('fixture,not consumed\n',encoding='utf-8')
                        plan=dict(role='simion_whole_unit_replay_plan',status='ready',
                                  reusable_unit_count=1,replay_unit_count=0,
                                  units=[dict(key='complete_population',action='reuse',terminal_outputs=[file_record(events),file_record(samples)])])
                        plan_path=replay/'inputs/simion_whole_unit_replay_plan.json'
                        plan_path.write_text(json.dumps(plan),encoding='utf-8')
                        (replay/'simion/samples.csv').write_text('stale partial output\n',encoding='utf-8')
                        actual_table=m.table
                        def held_table(path):
                            self.assertEqual(path,samples)
                            with self.assertRaises(PermissionError):path.unlink()
                            yield from actual_table(path)
                        replay_out=Path(temporary)/'replay-out'
                        with patch.object(m,'table',side_effect=held_table):
                            replay_result=m.export_post_extraction(replay,replay_out)
                        self.assertEqual(replay_result,dict(result,source_run=str(replay.resolve())))
                        replay_config=replay/'inputs/resolved_model.json'
                        saved_config=replay_config.read_bytes()
                        injected=json.loads(saved_config);injected['injected_source']={'mother_particle_count':2}
                        replay_config.write_text(json.dumps(injected),encoding='utf-8')
                        full=m.export_post_extraction(replay,Path(temporary)/'mother-out',mother_particle_ids=[1,99])
                        self.assertEqual(full['mother_particle_count'],2)
                        self.assertEqual(full['not_admitted_particle_ids'],[99])
                        with self.assertRaisesRegex(ValueError,'mother cohort'):
                            m.export_post_extraction(replay,Path(temporary)/'bad-mother-out',mother_particle_ids=[1,1])
                        with self.assertRaisesRegex(ValueError,'mother cohort count'):
                            m.export_post_extraction(replay,Path(temporary)/'short-mother-out',mother_particle_ids=[1])
                        unavailable=m.export_post_extraction(replay,Path(temporary)/'unknown-mother-out')
                        self.assertIsNone(unavailable['mother_particle_count'])
                        self.assertEqual(unavailable['mother_scope'],'unavailable_upstream_mother_not_supplied')
                        replay_config.write_bytes(saved_config)
                        for name in ('post_extraction_plane_states.parquet','post_extraction_common_time_states.parquet'):
                            self.assertEqual((replay_out/name).read_bytes(),(out/name).read_bytes())
                        replay_meta=json.loads((replay_out/'post_extraction_packet.metadata.json').read_text())
                        sample_records=[record for record in replay_meta['source_records'] if Path(record['path']).name=='samples.csv']
                        self.assertEqual(len(sample_records),1)
                        self.assertEqual(Path(sample_records[0]['path']),samples)
                        self.assertEqual(sample_records[0]['sha256'].upper(),file_record(samples)['sha256'])
                        original=samples.read_bytes();samples.write_bytes(original.replace(b'0.995',b'0.994'))
                        with self.assertRaises(ValueError):
                            m.export_post_extraction(replay,Path(temporary)/'tampered-out')
                        samples.write_bytes(original);samples.unlink()
                        with self.assertRaises(FileNotFoundError):
                            m.export_post_extraction(replay,Path(temporary)/'missing-out')
                        samples.write_bytes(original);plan['replay_unit_count']=1
                        plan_path.write_text(json.dumps(plan),encoding='utf-8')
                        with self.assertRaisesRegex(ValueError,'complete population'):
                            m.export_post_extraction(replay,Path(temporary)/'partial-out')
                    with self.assertRaises(FileExistsError):m.export_post_extraction(run,out)

if __name__=='__main__':unittest.main(verbosity=2)
