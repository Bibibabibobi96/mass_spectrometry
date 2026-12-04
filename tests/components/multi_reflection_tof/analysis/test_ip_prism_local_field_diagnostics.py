"""Finite lens CSG/figure regressions; no solver, GUI or scientific PA input."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.visualization import ip_prism_distance_field as f
from msplatform.applications import ip_prism_distance_field as publication
from msplatform.applications.ip_prism_distance_field import _lens_slice_plans
from msplatform.components.ion_processor.assembly_geometry import transformed_shape_mask


def _case(name="lens_case"):
    spec = dict(name="Q1", center_mm=[0., .13, .13], length_mm=2., inscribed_radius_mm=1., rod_radius_mm=.5, voltage_v=30.)
    rods = []
    for i, (pair, x, y) in enumerate((("x", 1.5, .13), ("x", -1.5, .13), ("y", 0., 1.63), ("y", 0., -1.37))):
        rods.append(dict(namespace="quadrupole_lens", element_name="Q1", pair=pair, electrode_id=1000+i,
                         name=f"Q1_{pair}_{i}", voltage_v=30. if pair == "x" else -30., specification=spec,
                         solids=[dict(shape="cylinder3d", endpoints_mm=[[x, y, -.87], [x, y, 1.13]], radius_mm=.5)], cutouts=[]))
    geometry = dict(ion_processor_electrodes=[], lens_electrodes=rods, prism_ground_shields=[dict(body_sections=[], x=[0.,3.],
                        prism_clearance_polygon_yz_mm=[[-2.,-2.],[-2.,2.],[2.,2.],[2.,-2.]],
                        rectangular_slots_mm=[],extension_to_accelerator_exit=dict(resolved_end_z_mm=1.))],
                    prism_electrodes=[dict(parts=[dict(x=[2.5, 3.], polygon_yz_mm=[[-2., -2.], [-2., -1.], [-1., -1.]])])])
    prepared = dict(geometry=geometry, geometry_checks=dict(box_mm=[0., -3., -3., 3., 3., 3.], pitch_mm=[.25]*3,
                   grid_dimensions=[13, 25, 25], nominal_y_mm=.13), exit_z_mm=0., gap_mm=1., projected_near_z_mm=-1.)
    axis = [dict(z_mm=z, potential_v=0., ex_v_per_mm=0., ey_v_per_mm=0., ez_v_per_mm=0., electrode=0.) for z in (0., -1.)]
    return dict(case_id=name, distance_mm=52.828, prepared=prepared, axis=axis)


class LocalFieldLensTests(unittest.TestCase):
    def test_existing_off_axis_mask_contains_real_circular_rods_not_bounds(self):
        case = _case()
        image, extent = publication._section(case["prepared"]["geometry"], 1.5, [0., -3., -3., 3., 3., 3.], .25)
        self.assertIn(5, image)
        self.assertEqual(extent, [-3., 3., -3., 3.])
        rod = case["prepared"]["geometry"]["lens_electrodes"][0]["solids"][0]
        np.testing.assert_array_equal(transformed_shape_mask(rod, np.broadcast_arrays(1.9, np.array([.13, .53]), np.zeros(2))), [True, False])

    def test_three_lens_views_show_four_xy_and_both_longitudinal_pairs(self):
        from matplotlib import pyplot as plt
        case = _case()
        plans = _lens_slice_plans(case["prepared"])
        fig = f._lens_geometry_figure(publication._drawing_case(case), publication._lens_section_views(case["prepared"], plans))
        try:
            self.assertEqual([len(ax.patches) for ax in fig.axes], [4, 2, 2])
            self.assertEqual(plans[0]["requested_mm"], .13)
            self.assertEqual(plans[0]["actual_mm"], .25)
            self.assertEqual(plans[1]["actual_mm"], .25)
            self.assertTrue(all("Actual node plane" in ax.get_title() for ax in fig.axes))
            self.assertEqual([t.get_text() for t in fig.legends[0].texts], ["x rods: +30 V", "y rods: -30 V"])
        finally:
            plt.close(fig)

    def test_field_labels_distinguish_same_distance_lens_cases(self):
        from matplotlib import pyplot as plt
        fig = f._field_figure([publication._drawing_case(c) for c in [_case("lens_30V"), _case("lens_40V")]])
        try:
            self.assertEqual([line.get_label() for line in fig.axes[0].lines], ["lens_30V", "lens_40V"])
        finally:
            plt.close(fig)

    def test_default_empty_lens_adds_no_sections(self):
        prepared = _case()["prepared"]
        prepared["geometry"].pop("lens_electrodes")
        self.assertEqual(_lens_slice_plans(prepared), [])
        prepared["geometry"]["lens_electrodes"] = []
        self.assertEqual(_lens_slice_plans(prepared), [])

    def test_default_geometry_mask_and_distance_legend_are_preserved(self):
        from matplotlib import pyplot as plt
        case = _case()
        case["prepared"]["geometry"].pop("lens_electrodes")
        geometry = case["prepared"]["geometry"]
        before, _ = publication._section(geometry, 1.5, [0., -3., -3., 3., 3., 3.], .25)
        geometry["lens_electrodes"] = []
        after, _ = publication._section(geometry, 1.5, [0., -3., -3., 3., 3., 3.], .25)
        np.testing.assert_array_equal(before, after)
        fig = f._field_figure([publication._drawing_case(case)])
        try:
            self.assertEqual(fig.axes[0].lines[0].get_label(), "D = 52.828 mm")
        finally:
            plt.close(fig)

    def test_automatic_export_adds_lens_assets_and_plane_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            directory = run/"simion/case_01"
            directory.mkdir(parents=True)
            (run/"inputs").mkdir()
            case = _case()
            (directory/"geometry.json").write_text(json.dumps(case["prepared"]))
            with (directory/"axis_field.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(case["axis"][0]))
                writer.writeheader(); writer.writerows(case["axis"])
            resolved = dict(cases=[dict(case_id=case["case_id"], distance_mm=case["distance_mm"], directory=str(directory))],
                            contract=dict(numerics=dict(box_mm=[0., -3., -3., 3., 3., 3.], pitch_mm=[.25]*3)))
            (run/"inputs/resolved_study.json").write_text(json.dumps(resolved))
            original={p:p.read_bytes() for p in run.rglob("*") if p.is_file()}
            result = publication._write_distance_field_figures(run, resolved, run / "results/local_field_diagnostics")
            self.assertEqual(original,{p:p.read_bytes() for p in original})
            metadata = json.loads(Path(result["metadata"]["path"]).read_text())
            self.assertEqual(len(metadata["lens_sections"]), 3)
            self.assertEqual(len(result["figures"]), 6)
            self.assertTrue(all(p["lens_element_name"] == "Q1" for p in metadata["lens_sections"]))

    def test_bad_recorded_axis_refuses_before_writing_any_figure(self):
        for fault in ('missing_column','nonfinite','reversed'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                run=Path(tmp);directory=run/'simion/case_01';directory.mkdir(parents=True)
                (run/'inputs').mkdir();case=_case()
                (directory/'geometry.json').write_text(json.dumps(case['prepared']))
                rows=[dict(row) for row in case['axis']]
                fields=list(rows[0])
                if fault=='missing_column':
                    fields.remove('electrode')
                    rows=[{k:v for k,v in row.items() if k!='electrode'} for row in rows]
                elif fault=='nonfinite':rows[0]['potential_v']=float('nan')
                else:rows.reverse()
                with (directory/'axis_field.csv').open('w',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
                resolved=dict(cases=[dict(case_id='lens',distance_mm=52.828,directory=str(directory))],
                    contract=dict(numerics=dict(box_mm=[0.,-3.,-3.,3.,3.,3.],pitch_mm=[.25]*3)))
                (run/'inputs/resolved_study.json').write_text(json.dumps(resolved))
                original={p:p.read_bytes() for p in run.rglob('*') if p.is_file()}
                output=run/'results/figures'
                with self.assertRaises(ValueError):publication._write_distance_field_figures(run,resolved,output)
                self.assertEqual(list(output.iterdir()),[])
                self.assertEqual(original,{p:p.read_bytes() for p in original})

    def test_renderer_cold_process_consumes_resolved_views_without_component_imports(self):
        import subprocess
        import sys
        def plain(value):
            if isinstance(value,np.ndarray):return value.tolist()
            if isinstance(value,dict):return {k:plain(v) for k,v in value.items()}
            if isinstance(value,(list,tuple)):return [plain(v) for v in value]
            return value
        case=_case();plans=publication._lens_slice_plans(case['prepared']);box=[0.,-3.,-3.,3.,3.,3.]
        data=dict(case=publication._drawing_case(case),geometry=publication._geometry_view(case,1.5,box,.25),
                  plans=publication._lens_section_views(case['prepared'],plans))
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'views.json';source.write_text(json.dumps(plain(data)))
            code=r"""
import importlib.abc,json,sys
from pathlib import Path
source_root=Path(sys.argv[2]).resolve()
sys.path.insert(0,str(source_root))
class RejectDomain(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname.startswith(('msplatform.components','msplatform.assembly','msplatform.applications')):
            raise AssertionError('renderer resolved domain authority: '+fullname)
sys.meta_path.insert(0,RejectDomain())
import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
from msplatform.visualization import ip_prism_distance_field as drawing
assert Path(drawing.__file__).resolve().is_relative_to(source_root)
value=json.loads(Path(sys.argv[1]).read_text())
value['geometry']['section_image']=np.asarray(value['geometry']['section_image'],np.uint8)
for plan in value['plans']:
    for key in ('horizontal_mm','vertical_mm'):plan[key]=np.asarray(plan[key])
    for rod in plan['rods']:rod['mask']=np.asarray(rod['mask'],bool)
figures=[drawing._geometry_figure([value['geometry']],[0.,-3.,-3.,3.,3.,3.],1.5,.25),
         drawing._field_figure([value['case']]),drawing._lens_geometry_figure(value['case'],value['plans'])]
assert [len(ax.patches) for ax in figures[2].axes]==[4,2,2]
for figure in figures:plt.close(figure)
assert not any(n.startswith(('msplatform.components','msplatform.assembly','msplatform.applications')) for n in sys.modules)
print('COLD_RENDER_WITHOUT_DOMAIN=PASS')
"""
            source_root=Path(__file__).resolve().parents[4]/'src'
            result=subprocess.run([sys.executable,'-I','-c',code,str(source),str(source_root)],
                                  cwd=tmp,capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('COLD_RENDER_WITHOUT_DOMAIN=PASS',result.stdout)


if __name__ == "__main__":
    unittest.main()
