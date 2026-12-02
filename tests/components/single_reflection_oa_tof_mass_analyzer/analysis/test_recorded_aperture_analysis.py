"""Ordinary aperture reports from explicitly guarded archive fixtures; no native evidence."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from msplatform.applications.oa_recorded_aperture import compare_recorded_pre_pulse_apertures,compare_recorded_full_flight_apertures
from msplatform.io.manifest_records import file_record
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis import test_analyze_ideal_acceptance_aperture_campaign as pre_fixture
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis import test_analyze_ideal_acceptance_aperture_full_flight as full_fixture


class RecordedApertureAnalysisTests(unittest.TestCase):
    def prepare(self,root,full):
        fixture=full_fixture.IdealAcceptanceApertureFullFlightTest() if full else pre_fixture.IdealAcceptanceApertureCampaignTest()
        if full:campaign,runs=fixture._prepare(root)
        else:
            campaign=fixture._campaign(root);runs=root/'runs'
            for row in json.loads(campaign.read_text(encoding='utf-8'))['experiments']['rows']:fixture._arm(runs,row)
        rows=json.loads(campaign.read_text(encoding='utf-8'))['experiments']['rows']
        return fixture,campaign,{row['run_id']:runs/row['run_id']/'run_manifest.json' for row in rows}

    def compare(self,campaign,manifests,full):
        operation=compare_recorded_full_flight_apertures if full else compare_recorded_pre_pulse_apertures
        return operation(campaign=file_record(campaign),**{('parent_manifests' if full else 'screen_manifests'):{key:file_record(path) for key,path in manifests.items()}})

    def test_both_clis_write_named_distinct_reports_and_preserve_every_source(self):
        names=[]
        for full in (False,True):
            with self.subTest(full=full),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);sources=root/'sources';sources.mkdir()
                _,campaign,manifests=self.prepare(sources,full)
                phase='full-flight' if full else 'pre-pulse'
                name='ideal_acceptance_300mm_aperture_'+('full_flight' if full else 'pre_pulse')+'_comparison.json';names.append(name)
                output=root/'reports'/name
                args=[sys.executable,'-m','msplatform.cli','oa-recorded-aperture-'+phase,'--campaign',str(campaign),
                    *['--source-manifest='+key+'='+str(path) for key,path in manifests.items()], '--output',str(output)]
                before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                result=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                report=json.loads(output.read_text(encoding='utf-8'))
                self.assertEqual(report['schema_version'],2);self.assertEqual(len(report['arms']),8)
                self.assertEqual(report['analysis_scope'],'REAL_FIELD_EXPLORATORY_ONLY' if full else 'DETECTOR_BLIND_SOURCE_ONLY')
                self.assertEqual(set(report['source_manifests']),set(manifests))
                self.assertEqual(before,{p:p.read_bytes() for p in before})
                self.assertEqual({p for p in root.rglob('*') if p.is_file()}-set(before),{output})
                protected=[next(iter(manifests.values())).parent]
                if full:protected.append(Path(next(iter(report['child_manifests'].values()))['path']).parent)
                for source in protected:
                    args[-1]=str(source/'new_report.json')
                    rejected=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
                    self.assertNotEqual(rejected.returncode,0);self.assertFalse((source/'new_report.json').exists())
        self.assertNotEqual(*names)

    def test_parent_child_and_native_input_binding_failures_do_not_rewrite_sources(self):
        for arm in ('child_digest','parent_alias','child_input_alias','initial_state_tamper','missing_child'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);_,campaign,manifests=self.prepare(root,True)
                parent_path=next(iter(manifests.values()));parent=json.loads(parent_path.read_text(encoding='utf-8'))
                child_path=Path(parent['inputs']['single_flight_transport_manifest']['path'])
                if arm=='child_digest':parent['inputs']['single_flight_transport_manifest']['sha256']='0'*64
                elif arm=='parent_alias':
                    cfg_path=parent_path.parent/'run_config.json';cfg=json.loads(cfg_path.read_text(encoding='utf-8'))
                    cfg['inputs']['single_flight_transport_manifest']=r'C:\tmp\ms\unproved_parent\run_manifest.json'
                    cfg_path.write_text(json.dumps(cfg),encoding='utf-8');parent['run_config']=file_record(cfg_path)
                elif arm=='child_input_alias':
                    child=json.loads(child_path.read_text(encoding='utf-8'));cfg_path=child_path.parent/'run_config.json'
                    cfg=json.loads(cfg_path.read_text(encoding='utf-8'));cfg['inputs']['initial_global_state']=r'C:\tmp\ms\unproved_native\inputs\single_flight_initial_global_state.csv'
                    cfg_path.write_text(json.dumps(cfg),encoding='utf-8');child['run_config']=file_record(cfg_path)
                    child_path.write_text(json.dumps(child),encoding='utf-8');parent['inputs']['single_flight_transport_manifest']=file_record(child_path)
                elif arm=='initial_state_tamper':(child_path.parent/'inputs/single_flight_initial_global_state.csv').write_text('changed bytes',encoding='utf-8')
                else:child_path.unlink()
                if arm in ('child_digest','parent_alias','child_input_alias'):parent_path.write_text(json.dumps(parent),encoding='utf-8')
                before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                with self.assertRaises((ValueError,AssertionError,OSError)):
                    self.compare(campaign,manifests,True)
                self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_absent_peak_remains_explicitly_not_computed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);fixture,campaign,manifests=self.prepare(root,True)
            parent=next(iter(manifests.values())).parent
            child=Path(json.loads((parent/'run_manifest.json').read_text(encoding='utf-8'))['inputs']['single_flight_transport_manifest']['path']).parent
            path=child/'summary.json';summary=json.loads(path.read_text(encoding='utf-8'));summary.pop('pulse_effective_peak')
            path.write_text(json.dumps(summary),encoding='utf-8');fixture._seal_pair(parent)
            report=self.compare(campaign,manifests,True)
            self.assertEqual(report['arms'][0]['detector_peak'],{'status':'NOT_COMPUTED','reason':'no_detector_peak'})
            self.assertEqual(report['arms'][0]['mother_cohort']['detector_hit_count'],3000)

    def test_exact_archived_campaign_and_member_versions_and_missing_sources_fail(self):
        for full in (False,True):
            with self.subTest(full=full),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);_,campaign,manifests=self.prepare(root,full)
                original=json.loads(campaign.read_text(encoding='utf-8'))
                for change in ({'schema_version':8},{'role':'current_campaign'},{'campaign_id':'unregistered_campaign'}):
                    campaign.write_text(json.dumps(dict(original,**change)),encoding='utf-8')
                    with self.assertRaises(ValueError):self.compare(campaign,manifests,full)
                campaign.write_text(json.dumps(original),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'exact eight'):
                    self.compare(campaign,dict(list(manifests.items())[:-1]),full)
                manifest=next(iter(manifests.values()));d=json.loads(manifest.read_text(encoding='utf-8'));d['status']='failed'
                manifest.write_text(json.dumps(d),encoding='utf-8')
                with self.assertRaises(ValueError):self.compare(campaign,manifests,full)

    def test_old_executables_are_absent_and_current_read_imports_are_cold(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('analyze_ideal_acceptance_aperture_campaign','analyze_ideal_acceptance_aperture_full_flight','publish_ideal_acceptance_aperture_comparison'):
                retired=subprocess.run([sys.executable,'-m','msplatform.workflows.oa_tof_design.'+name],cwd=root,
                    capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertNotEqual(retired.returncode,0)
            source=Path(__file__).resolve().parents[4]/'src'
            code="import sys; sys.path.insert(0,"+repr(str(source))+"); import msplatform.applications.oa_recorded_aperture; assert not [n for n in sys.modules if n.startswith(('msplatform.adapters.','msplatform.backends.','msplatform.workflows.'))]"
            imported=subprocess.run([sys.executable,'-I','-c',code],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(imported.returncode,0,imported.stdout+imported.stderr)

    def test_current_member_versions_and_publication_journals_are_not_archive_aliases(self):
        for arm in ('current_design','current_geometry','receipt_version','parent_journal','screen_journal'):
            full=arm in ('current_design','current_geometry','parent_journal')
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);fixture,campaign,manifests=self.prepare(root,full)
                first=next(iter(manifests.values())).parent
                if arm in ('parent_journal','screen_journal'):
                    (first/'.run_terminal_publication.json').write_text('{}',encoding='utf-8')
                elif full:
                    child=Path(json.loads((first/'run_manifest.json').read_text(encoding='utf-8'))['inputs']['single_flight_transport_manifest']['path']).parent
                    path=child/'inputs'/('three_zone_t5_candidate_resolved.json' if arm=='current_design' else 'oatof_resolved_geometry.json')
                    value=json.loads(path.read_text(encoding='utf-8'));value['schema_version']=2
                    if arm=='current_design':value['role']='oa_tof_three_zone_resolved_design'
                    path.write_text(json.dumps(value),encoding='utf-8');fixture._seal_pair(first)
                else:
                    path=first/'results/pre_pulse_time_series_screening_receipt.json'
                    value=json.loads(path.read_text(encoding='utf-8'));value['schema_version']=2
                    path.write_text(json.dumps(value),encoding='utf-8');fixture._seal(first)
                before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                with self.assertRaises(ValueError):self.compare(campaign,manifests,full)
                self.assertEqual(before,{p:p.read_bytes() for p in before})


if __name__=='__main__':unittest.main()
