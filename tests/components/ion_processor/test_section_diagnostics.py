"""Independent plane-intersection checks for auxiliary-electrode axial views."""
import unittest
import os
from pathlib import Path
import shutil
import subprocess
import sys
from msplatform.components.ion_processor.section_geometry import (
    section, subtract, parts, section_centroid, world_bounds,
)
from msplatform.analysis.ip_section_diagnostics import SectionDiagnostics


def wedge():
    """Triangular yz prism with exact area 2 mm² and longitudinal length 10 mm."""
    return dict(shape='convex_polyhedron', vertices_mm=[
        [x,y,z] for x in (0,10) for y,z in ((0,0),(2,0),(0,2))])


def area(points):
    points=list(points)
    return abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points,points[1:]+points[:1]))/2)


class EquatorialSectionTests(unittest.TestCase):
    def test_auxiliary_box_preserves_axial_length_and_transverse_width(self):
        shape=dict(shape='box',min_mm=[168.75,-.15,1.4],max_mm=[171.25,.15,1.6])
        self.assertEqual(section(shape,'top',9.8,9.8),('rect',(168.75,-1.6,171.25,-1.4)))
        self.assertIsNone(section(shape,'top',10.1,9.8))

    def test_cylinder_longitudinal_section_uses_correct_radial_center(self):
        shape=dict(shape='cylinder_x',x_min_mm=0,x_max_mm=29,center_y_mm=0,center_z_mm=2.6,radius_mm=.6)
        kind,bounds=section(shape,'top',9.8,9.8)
        self.assertEqual(kind,'rect')
        for actual,expected in zip(bounds,(0,-3.2,29,-2)):
            self.assertAlmostEqual(actual,expected)


    def test_aperture_subtraction_keeps_only_the_surrounding_metal(self):
        rectangles = subtract((0, 0, 10, 10), (3, 2, 7, 8))
        self.assertEqual(sum((c-a)*(d-b) for a,b,c,d in rectangles), 76)
        for x,y,expected in ((1,5,True),(5,1,True),(5,9,True),(9,5,True),(5,5,False)):
            self.assertEqual(any(a <= x <= c and b <= y <= d for a,b,c,d in rectangles), expected)
        self.assertEqual(subtract((0,0,1,1),(2,2,3,3)),[(0,0,1,1)])
        self.assertEqual(subtract((0,0,1,1),(-1,-1,2,2)),[])

    def test_longitudinal_cutout_removes_aperture_from_frozen_csg(self):
        electrode = dict(solids=[dict(shape='box',min_mm=[0,-2,-2],max_mm=[10,2,2])],
                         cutouts=[dict(shape='box',min_mm=[3,-1,-3],max_mm=[7,1,3])])
        rectangles = [bounds for kind,bounds in parts(electrode,'long',0,9.8) if kind == 'rect']
        self.assertAlmostEqual(sum((c-a)*(d-b) for a,b,c,d in rectangles), 32)
        self.assertFalse(any(a <= 5 <= c and b <= 9.8 <= d for a,b,c,d in rectangles))

    def test_wedge_sections_use_actual_sloped_faces(self):
        shape=wedge()
        kind,polygon=section(shape,'cross',5,9.8)
        self.assertEqual(kind,'polygon')
        self.assertEqual(len(polygon),3)
        self.assertAlmostEqual(area(polygon),2)
        center=section_centroid(kind,polygon)
        self.assertAlmostEqual(center[0],-2/3)
        self.assertAlmostEqual(center[1],9.8-2/3)
        self.assertIsNone(section(shape,'cross',11,9.8))
        self.assertAlmostEqual(area(section(shape,'top',9.3,9.8)[1]),15)
        low,high=world_bounds(shape,9.8)
        self.assertEqual(low,[-2,0,7.800000000000001])
        self.assertEqual(high,[0,10,9.8])

    def test_wedge_rectangular_cut_retains_exact_metal_area(self):
        electrode=dict(electrode_id=9,solids=[wedge()],cutouts=[
            dict(shape='box',min_mm=[0,0,0],max_mm=[10,.5,2])])
        pieces=parts(electrode,'cross',5,9.8)
        self.assertTrue(all(kind=='polygon' for kind,p in pieces))
        self.assertAlmostEqual(sum(area(p) for kind,p in pieces),1.125)
        self.assertTrue(all(section_centroid(kind,p)[1] <= 9.3 for kind,p in pieces))

    def test_polygon_render_and_field_outlines_are_headless_and_not_bounds(self):
        from matplotlib import pyplot as plt
        from matplotlib.patches import Polygon
        from msplatform.visualization.ip_field_diagnostics import add_electrode_outlines
        from msplatform.applications.ip_diagnostics import resolve_field_outlines
        electrode=dict(electrode_id=9,solids=[wedge()],cutouts=[])
        from msplatform.components.ion_processor import section_geometry
        context=SectionDiagnostics();context.geometry=section_geometry;context.ELECTRODES=[electrode];context.origin_z_mm=9.8
        figure,axes=plt.subplots(1,3)
        context.draw_geometry(axes[0],'cross',5)
        context.draw_e9_projection(axes[1])
        add_electrode_outlines(axes[2],resolve_field_outlines(dict(electrodes=[electrode]),5))
        for ax in axes:
            self.assertTrue(all(isinstance(p,Polygon) for p in ax.patches))
            self.assertGreater(len(ax.patches),0)
        self.assertAlmostEqual(area(axes[0].patches[0].get_xy()),2)
        self.assertAlmostEqual(area(axes[2].patches[0].get_xy()),2)
        figure.canvas.draw()
        plt.close(figure)

    def test_polygon_cut_outlines_rotate_vertices_not_bounding_rectangles(self):
        from matplotlib import pyplot as plt
        from msplatform.visualization.ip_field_diagnostics import add_electrode_outlines
        from msplatform.applications.ip_diagnostics import resolve_field_outlines
        config=dict(coordinate_transform=dict(schema_version=1,role='rigid_transform',
            from_frame_id='dual_pressure_ion_processor_local_v1',to_frame_id='fixture_world',
            rotation=[[0,0,-1],[1,0,0],[0,-1,0]],translation_mm=[0,0,9.8]))
        electrode=dict(electrode_id=9,solids=[wedge()],cutouts=[
            dict(shape='box',min_mm=[0,0,0],max_mm=[10,.5,2])])
        figure,ax=plt.subplots()
        add_electrode_outlines(ax,resolve_field_outlines(dict(electrodes=[electrode]),5,config))
        self.assertAlmostEqual(sum(area(p.get_xy()) for p in ax.patches),1.125)
        self.assertEqual(len(ax.texts),len(ax.patches))
        figure.canvas.draw();plt.close(figure)

class FrozenSectionGeometryTests(unittest.TestCase):
    def test_actual_ip_prepare_freezes_sections_and_missing_owner_fails_cold(self):
        from tests.components.ion_processor.test_functional import FunctionalContractTests, PROJECT
        from msplatform.applications import ip_native_preparation as functional
        from msplatform.execution.inputs import python_import_roots
        fixture = FunctionalContractTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        project, vendor = fixture.make_prepare_fixture()
        shutil.copyfile(PROJECT / "config/coordinate_transform.json", project / "config/coordinate_transform.json")
        functional.prepare(fixture.run, project, vendor, configuration_directory=project / "config")
        closure = fixture.run / "inputs/code"
        owner = closure / "src/msplatform/components/ion_processor/section_geometry.py"
        from msplatform.components.ion_processor import section_geometry
        self.assertEqual(owner.read_bytes(), Path(section_geometry.__file__).read_bytes())
        from msplatform.visualization import ip_field_diagnostics as field_figures
        visual=closure/'src/msplatform/visualization/ip_field_diagnostics.py'
        self.assertEqual(visual.read_bytes(),Path(field_figures.__file__).read_bytes())
        import json
        frozen_inputs=json.loads((fixture.run/'run_config.json').read_text())['inputs']
        self.assertIn(str(visual),frozen_inputs.values())
        from msplatform.analysis import ip_section_diagnostics as renderer
        self.assertFalse(hasattr(renderer, 'parts'))
        self.assertFalse(hasattr(renderer, 'section'))
        code = """from pathlib import Path
import sys
from msplatform.components.ion_processor import section_geometry as s
assert Path(s.__file__).resolve().is_relative_to(Path.cwd())
assert 'matplotlib' not in sys.modules
from msplatform.visualization import ip_field_diagnostics as field_figures
assert Path(field_figures.__file__).resolve().is_relative_to(Path.cwd())
assert s.subtract((0,0,10,10),(3,2,7,8)) == [(0,0,3,10),(7,0,10,10),(3,0,7,2),(3,8,7,10)]
"""
        environment = {**os.environ, 'PYTHONPATH': os.pathsep.join(python_import_roots(closure)),
                       'PYTHONNOUSERSITE': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
        result = subprocess.run([sys.executable,'-B','-s','-c',code],cwd=closure,env=environment,
                                capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        saved = owner.with_suffix('.required-source-held')
        owner.rename(saved)
        try:
            negative = subprocess.run([sys.executable,'-B','-s','-c',code],cwd=closure,env=environment,
                                     capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
            self.assertNotEqual(negative.returncode,0)
            self.assertIn('section_geometry',negative.stderr)
        finally:
            saved.rename(owner)


if __name__=='__main__':unittest.main()


class CanonicalSectionEventTests(unittest.TestCase):
    def test_terminal_grouping_current_and_precise_history_without_raw_inputs(self):
        from msplatform.applications.ip_diagnostics import export_sections
        import csv
        import json
        import tempfile
        from unittest.mock import patch
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        from msplatform.results.ip_particle_state import write_particle_state, read_particle_state
        for historical in (False, True):
            with self.subTest(historical=historical), tempfile.TemporaryDirectory() as temporary:
                run = Path(temporary)
                for name in ('inputs', 'results'):
                    (run / name).mkdir()
                config = dict(particle_state_format='ip_event_parquet_v1',
                    coordinate_transform=dict(translation_mm=[0, 0, 9.8], to_frame_id='test_world'),
                    baseline=dict(geometry={}), native_projection=dict(electrodes=[]),
                    source=dict(species=dict(mass_amu=524), particle_count=2))
                model = run / 'inputs/resolved_model.json'
                model.write_text(json.dumps(config))
                (run / 'inputs/diagnostics.json').write_text('{}')
                rows = []
                for particle, reason in ((1, 'acceptance_surface'), (2, 'timeout')):
                    row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                    row.update(particle_id=particle, event='terminal', status='unknown', terminal_reason=reason)
                    rows.append(row)
                product = write_particle_state(run, rows, config)
                if historical:
                    rows = read_particle_state(product, config=config); product.unlink()
                    product = run / 'results/particle_state.csv'
                    with product.open('w', newline='') as stream:
                        writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
                        writer.writeheader(); writer.writerows(rows)
                    config.pop('particle_state_format'); model.write_text(json.dumps(config))
                (run / 'results/diagnostic_snapshots.csv').write_text('particle_id,snapshot,status\n1,capture,alive\n2,capture,alive\n')
                context = SectionDiagnostics()
                with patch('msplatform.applications.ip_diagnostics.render_sections', side_effect=lambda output, **data: context.export(output, **data)), patch.object(context, 'atlas'), patch.object(context, 'clouds'), patch.object(context, 'extraction'):
                    export_sections(run, run / 'results', run / 'results/diagnostic_snapshots.csv')
                self.assertEqual(context.RETAINED_IDS, {2})
                consumed = {Path(record['path']).name for record in context.SOURCE_RECORDS}
                self.assertIn(product.name, consumed)
                self.assertNotIn('events.csv', consumed)
                self.assertNotIn('samples.csv', consumed)
                before = product.read_bytes()
                product.unlink()
                with self.assertRaises(ValueError):
                    export_sections(run, run / 'results', run / 'results/diagnostic_snapshots.csv')
                product.write_bytes(b'corrupt')
                with self.assertRaises(Exception):
                    export_sections(run, run / 'results', run / 'results/diagnostic_snapshots.csv')
                product.write_bytes(before)


class AdmittedSectionSourceTests(unittest.TestCase):
    def test_typed_snapshots_hash_failure_and_existing_metadata_leave_no_output(self):
        import json
        import tempfile
        from unittest.mock import patch
        from msplatform.applications.ip_diagnostics import export_sections
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        from msplatform.results.ip_particle_state import write_particle_state
        from msplatform.results.ip_diagnostics import write_diagnostic_tables, SNAPSHOTS, KIND
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run/'inputs').mkdir(); (run/'results').mkdir()
            config = dict(particle_state_format='ip_event_parquet_v1',
                coordinate_transform=dict(translation_mm=[0,0,9.8],to_frame_id='world'),
                baseline=dict(geometry={},clock=dict(frame_id='world')),
                native_projection=dict(electrodes=[]),source=dict(species=dict(mass_amu=524),particle_count=1))
            (run/'inputs/resolved_model.json').write_text(json.dumps(config))
            (run/'inputs/diagnostics.json').write_text('{}')
            state = dict.fromkeys(PARTICLE_STATE_COLUMNS,0.)
            state.update(particle_id=1,event='terminal',status='unknown',terminal_reason='timeout')
            write_particle_state(run,[state],config)
            row = dict.fromkeys(SNAPSHOTS,None)
            row.update(snapshot='capture',particle_id=1,t_us=0.,status='lost',reason='timeout',electrode_id='0')
            tables, context = write_diagnostic_tables(run/'results',dict(snapshots=[row],census=[]),
                dict(sources={1},snapshots=[('capture',0.)],config=config))
            summary = run/'results/diagnostics_summary.json'
            summary.write_text(json.dumps(dict(schema_version=2,kind=KIND,role='ion_processor_diagnostics_summary',
                source_particle_count=1,tables=tables,table_context=context)))
            output=run/'figures'
            table=run/'results/diagnostic_snapshots.parquet'
            def observe_guard(*args, **kwargs):
                if os.name == 'nt':
                    with self.assertRaises(PermissionError):
                        with table.open('r+b'):
                            pass
            with patch('msplatform.applications.ip_diagnostics.render_sections', side_effect=observe_guard) as render:
                export_sections(run,output)
                self.assertEqual(render.call_args.kwargs['snapshots'],[row])
                self.assertEqual(render.call_args.kwargs['retained_ids'],{1})
                from hashlib import sha256
                self.assertEqual(render.call_args.kwargs['snapshot_record']['sha256'], sha256(table.read_bytes()).hexdigest())
                for record in render.call_args.kwargs['source_records']:
                    self.assertEqual(record['sha256'], sha256(Path(record['path']).read_bytes()).hexdigest())
            original=table.read_bytes();table.write_bytes(original+b'bad')
            with patch('msplatform.applications.ip_diagnostics.render_sections') as render:
                with self.assertRaises((ValueError,RuntimeError)):
                    export_sections(run,output)
                render.assert_not_called()
            self.assertFalse(output.exists())
            table.write_bytes(original)
            output.mkdir(); marker=output/'structure_sections.metadata.json';marker.write_bytes(b'keep')
            with patch('msplatform.applications.ip_diagnostics.render_sections') as render:
                with self.assertRaises(FileExistsError): export_sections(run,output)
                render.assert_not_called()
            self.assertEqual(marker.read_bytes(),b'keep')
            self.assertEqual(list(output.iterdir()),[marker])
