"""Synthetic integration checks; no solver or physical qualification."""
import json
import unittest
from unittest.mock import patch
from matplotlib import pyplot as plt
from msplatform.applications import ip_diagnostics as d
from msplatform.analysis import ip_diagnostics as kernel
from msplatform.components.ion_processor.diagnostic_geometry import bounding_projection, display_bounds
from tests.components.ion_processor import test_diagnostics as fixtures

class DefaultDiagnosticsIntegrationTests(unittest.TestCase):
    sample_record=fixtures.DiagnosticsTests.sample_record
    write_csv=fixtures.DiagnosticsTests.write_csv
    write_canonical_events=fixtures.DiagnosticsTests.write_canonical_events
    def setUp(self):
        fixtures.DiagnosticsTests.setUp(self)
        (self.run/'inputs/source_context.json').write_text('{"sha":"synthetic"}',encoding='utf-8')
        self.output=self.run/'preview'
    def sections(self,run,out, *, snapshot_table=None, canonical_state=None):
        self.assertEqual(snapshot_table,out/'diagnostics_summary.json')
        self.assertTrue((out/'diagnostic_snapshots.parquet').is_file())
        for role in ('structure_sections','timed_clouds_sections','extraction_clouds_sections'):
            for ext in ('png','svg','metadata.json'):(out/f'{role}.{ext}').write_text('{}',encoding='utf-8')
    def packet(self,run,out, *, canonical_state=None, mother_particle_ids=None, historical_sample_record=None):
        for ext in ('png','svg','metadata.json'):(out/f'post_extraction_packet.{ext}').write_text('{}',encoding='utf-8')
        (out/'post_extraction_statistics.json').write_text(json.dumps({'status':'diagnostic_only','packet_status':'no_extracted_ions'}),encoding='utf-8')
        for name in ('plane','common_time'):(out/f'post_extraction_{name}_states.parquet').write_text('particle_id\n',encoding='utf-8')
        return {'status':'diagnostic_only','packet_status':'no_extracted_ions'}
    def test_one_entry_and_physical_status(self):
        measured=self.run/'results/summary.json';measured.write_text('{"functional_status":"functional_incomplete"}',encoding='utf-8');before=measured.read_bytes()
        with patch.object(d,'build_figures',return_value={}) as build,patch.object(d,'export_sections',side_effect=self.sections) as sections,patch.object(d,'export_post_extraction',side_effect=self.packet) as packet:
            result=d.export_diagnostics(self.run,self.output,historical_sample_record=self.sample_record())
            sections.assert_called_once_with(self.run,self.output,snapshot_table=self.output/'diagnostics_summary.json',canonical_state=None);packet.assert_called_once_with(self.run,self.output,canonical_state=None,mother_particle_ids=[1, 2, 3],historical_sample_record=self.sample_record())
            self.assertFalse(build.call_args.kwargs['include_projected_geometry'])
            self.assertEqual(result['post_extraction_status'],'no_extracted_ions');self.assertEqual(measured.read_bytes(),before)
            with self.assertRaises(FileExistsError):d.export_diagnostics(self.run,self.output,historical_sample_record=self.sample_record())
    def test_missing_mandatory_output_fails(self):
        with patch.object(d,'build_figures',return_value={}),patch.object(d,'export_sections'),patch.object(d,'export_post_extraction'):
            with self.assertRaisesRegex(ValueError,'mandatory default diagnostic output missing'):d.export_diagnostics(self.run,self.output,historical_sample_record=self.sample_record())
    def test_no_old_geometry_in_default_statistics(self):
        data=d.prepare_data(self.run,historical_sample_record=self.sample_record());snapshots=[];counts=[]
        for label,time in data['snapshots']:
            count,states=d.census(data,time);counts.append(count);snapshots.extend(dict(snapshot=label,**state) for state in states)
        with patch.object(kernel,'add_geometry',side_effect=AssertionError('obsolete geometry')):
            figures=d.build_figures(data,snapshots,counts,projection=bounding_projection(data["config"]),bounds=display_bounds(data),include_projected_geometry=False)
        self.assertEqual(set(figures),{'stage_phase_space','cooling_stage_energy','population_evolution'})
        for fig in figures.values():plt.close(fig)
if __name__=='__main__':unittest.main()
