"""Synthetic diagnostics contracts; no native solver or physical evidence is produced."""
from __future__ import annotations
from msplatform.components.ion_processor import observation_contracts
from msplatform.adapters.simion.resources import native_resource_path

import copy
import csv
import json
import os
from pathlib import Path
from msplatform.execution.resources import resource_path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

from msplatform.analysis import ip_field_diagnostics as diagnostics
from msplatform.visualization import ip_field_diagnostics as figures
from msplatform.applications import ip_diagnostics as application
from msplatform.adapters.simion.lua_serialization import lua_literal
from msplatform.components.ion_processor.timing import derive_native_timing
from msplatform.components.ion_processor.native_geometry import native_projection


PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/ion_processor"
REPOSITORY = PROJECT.parents[3]


def config_fixture() -> dict:
    """Read current sampling contract, without duplicating physical geometry."""
    return json.loads((PROJECT/"config/field_diagnostics.json").read_text(encoding="utf-8"))


def quadratic_rows() -> list[dict]:
    """An independently specified quadratic with known coefficients and fields."""
    return [dict(stage_id="fixture",section_id="fixture",sample_kind="cross_section",electrode=0,t_us=0,
                 x_mm=1,y_mm=float(y),z_mm=float(z),potential_v=float(7+2*y-3*z+4*y*y+5*y*z-6*z*z),
                 ex_v_per_mm=0,ey_v_per_mm=float(-2-8*y-5*z),ez_v_per_mm=float(3-5*y+12*z))
            for y in np.linspace(-.5,.5,11) for z in np.linspace(-.5,.5,11)]


class FieldDiagnosticsTests(unittest.TestCase):
    """Validate units, near-axis fits, true slot outlines and headless layout."""

    def transformed_config(self) -> dict:
        return {"coordinate_transform": json.loads((PROJECT/"config/coordinate_transform.json").read_text())}

    def test_explicit_native_sample_admission_needs_no_files(self) -> None:
        config = dict(maximum_samples=1000, stages=[dict(stage_id='fixture')],
                      sections=[dict(section_id='fixture')])
        rows = [{**row, 'electrode': str(row['electrode'])} for row in quadratic_rows()]
        with mock.patch.object(Path, 'open', side_effect=AssertionError('analysis opened file')):
            admitted = diagnostics.parse_field_samples(rows, config)
        self.assertEqual(admitted, quadratic_rows())
        for bad in ([*rows, rows[0]], [{**rows[0], 'potential_v': 'nan'}]):
            with self.assertRaises(ValueError):
                diagnostics.parse_field_samples(bad, config)
        self.assertFalse(hasattr(diagnostics, 'export_field_diagnostics'))
        self.assertFalse(hasattr(diagnostics, 'read_field_samples'))

    def test_math_and_rendering_cold_import_without_component_authority(self) -> None:
        import sys
        code = """import importlib.abc,sys
class BlockDomain(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname in ('msplatform.components','msplatform.assembly') or fullname.startswith(('msplatform.components.','msplatform.assembly.')):
   raise AssertionError('math/visualization imported physical owner: '+fullname)
sys.meta_path.insert(0,BlockDomain())
from msplatform.analysis.ip_field_diagnostics import fit_transverse_quadratic
from msplatform.visualization.ip_field_diagnostics import build_section_figure
rows=[dict(stage_id='fixture',section_id='fixture',sample_kind='cross_section',electrode=0,t_us=0,x_mm=1,y_mm=y,z_mm=z,potential_v=y*y+z*z,ey_v_per_mm=-2*y,ez_v_per_mm=-2*z) for y in (-1,0,1) for z in (-1,0,1)]
assert fit_transverse_quadratic(rows,2)['sample_count']==9
config=dict(figure_width_mm=120,figure_height_mm=80,sections=[dict(section_id='fixture')],quiver_stride=1)
figure,_=build_section_figure(rows,config,{'fixture':[]},'fixture',2)
figure.canvas.draw()
print('IP_FIELD_MATH_AND_VIZ_NO_COMPONENT=PASS')
"""
        with tempfile.TemporaryDirectory() as working_directory:
            result=subprocess.run([sys.executable,'-I','-B','-c',code],cwd=working_directory,
                                  capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('IP_FIELD_MATH_AND_VIZ_NO_COMPONENT=PASS',result.stdout)

    def test_frozen_current_visualization_identity_is_bound_and_history_stays_read_only(self) -> None:
        from msplatform.applications.ip_population_analysis import _validate_recorded_analysis_inputs
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as temporary:
            run=Path(temporary);(run/'inputs').mkdir();(run/'simion').mkdir()
            (run/'inputs/resolved_model.json').write_text(json.dumps(dict(source=dict(particle_count=0))))
            (run/'inputs/field_diagnostics.json').write_text('{}')
            (run/'simion/native_field_samples.csv').write_bytes(b'exact frozen native wire')
            science=run/'inputs/code/src/msplatform/analysis/ip_field_diagnostics.py'
            science.parent.mkdir(parents=True);science.write_bytes(b'old frozen complete field producer source')
            visual=run/'inputs/code/src/msplatform/visualization/ip_field_diagnostics.py'
            visual.parent.mkdir(parents=True);visual.write_bytes(figures.PRODUCER_SOURCE_PATH.read_bytes())
            projection=run/'inputs/code/src/msplatform/applications/ip_diagnostics.py'
            projection.parent.mkdir(parents=True);projection.write_bytes(application.PRODUCER_SOURCE_PATH.read_bytes())
            owner=run/'run_config.json';owner.write_text('{}')
            paths=[run/'inputs/resolved_model.json',run/'inputs/field_diagnostics.json',run/'simion/native_field_samples.csv',science,visual,projection]
            manifest=run/'run_manifest.json'
            document=dict(run_config=file_record(owner),inputs={str(i):file_record(path) for i,path in enumerate(paths)},outputs=[])
            manifest.write_text(json.dumps(document))
            before={path:path.read_bytes() for path in [*paths,owner,manifest]}
            _validate_recorded_analysis_inputs(run,[run])
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            for producer in (visual,projection):
                original=producer.read_bytes();producer.write_bytes(b'changed source')
                with self.assertRaises((ValueError,AssertionError)):
                    _validate_recorded_analysis_inputs(run,[run])
                producer.write_bytes(original)
            # Exact historical package lacks the new leaf; only its original
            # producer is read for identity, never executed or rewritten.
            visual.unlink();document['inputs'].pop('4');manifest.write_text(json.dumps(document))
            historical={path:path.read_bytes() for path in [*(path for path in paths if path != visual),owner,manifest]}
            _validate_recorded_analysis_inputs(run,[run])
            self.assertEqual(historical,{path:path.read_bytes() for path in historical})

    def test_project_samples_rotate_all_vectors_without_changing_scalars(self) -> None:
        row = {**quadratic_rows()[0], "x_mm":170, "y_mm":9.8, "z_mm":2,
               "ex_v_per_mm":2, "ey_v_per_mm":3, "ez_v_per_mm":4}
        original = copy.deepcopy(row)
        actual = application.project_field_rows([row], self.transformed_config())[0]
        self.assertEqual([actual[k] for k in ("x_mm","y_mm","z_mm")], [-2,170,0])
        self.assertEqual([actual[k] for k in ("ex_v_per_mm","ey_v_per_mm","ez_v_per_mm")], [-4,2,-3])
        self.assertEqual(actual["potential_v"], row["potential_v"])
        self.assertEqual(actual["t_us"], row["t_us"])
        self.assertEqual(row, original)

    def test_project_orthogonal_line_sorts_z_and_reverses_field(self) -> None:
        config = config_fixture(); config["stages"] = config["stages"][:1]
        config["_project_coordinates"] = True
        rows = [{**quadratic_rows()[0], "stage_id":config["stages"][0]["stage_id"],
                 "sample_kind":"orthogonal", "x_mm":170, "y_mm":y, "z_mm":0,
                 "ey_v_per_mm":y+1} for y in (0,1,2)]
        project = application.project_field_rows(rows, self.transformed_config())
        _, axes = figures.build_line_figure(project, config, "orthogonal")
        np.testing.assert_allclose(axes[1].lines[0].get_xdata(), [7.8,8.8,9.8])
        np.testing.assert_allclose(axes[1].lines[0].get_ydata(), [-3,-2,-1])
        self.assertEqual(axes[1].get_xlabel(), "z (mm)")
        self.assertEqual(axes[1].get_ylabel(), "E_z (V/mm)")

    def test_project_sections_rotate_arrows_and_preserve_slot_subtraction(self) -> None:
        config = config_fixture(); config["sections"] = [{"section_id":"fixture","position_ref":"lp_center"}]
        config.update(_project_coordinates=True, _transform_config=self.transformed_config())
        rows = application.project_field_rows(quadratic_rows(), self.transformed_config())
        electrode={"electrode_id":5,"solids":[{"shape":"box","min_mm":[0,2,-1],"max_mm":[10,2.5,1]}],
                   "cutouts":[{"shape":"box","min_mm":[0,1.8,-.4],"max_mm":[10,2.7,.4]}]}
        _, axes = figures.build_section_figure(rows,config,{'fixture': application.resolve_field_outlines({'electrodes':[electrode]},1,self.transformed_config())},'fixture',10)
        ax = axes[0]
        self.assertEqual(ax.get_xlabel(), "z (mm)")
        self.assertEqual(ax.get_ylabel(), "x (mm)")
        self.assertIn("y=1 mm",ax.get_title())
        self.assertEqual(len(ax.patches),2)
        np.testing.assert_allclose(sorted(p.get_x() for p in ax.patches),[7.3,7.3])
        np.testing.assert_allclose(sorted(p.get_y() for p in ax.patches),[-1,.4])
        lookup = {(r["z_mm"],r["x_mm"]):r for r in rows}
        ordered = [lookup[z,x] for x in sorted({r["x_mm"] for r in rows})[::config["quiver_stride"]]
                   for z in sorted({r["z_mm"] for r in rows})[::config["quiver_stride"]]]
        np.testing.assert_allclose(ax.collections[1].U,[r["ez_v_per_mm"] for r in ordered])
        np.testing.assert_allclose(ax.collections[1].V,[r["ex_v_per_mm"] for r in ordered])

    def test_config_rejects_invalid_sampling_and_stage_references(self) -> None:
        observation_contracts.validate_field_diagnostics_config(config_fixture())
        for mutate in (lambda c:c.update(epsilon_us=float("nan")),
                       lambda c:c.update(quiver_stride=0),
                       lambda c:c["stages"][0].update(time_ref="unknown"),
                       lambda c:c["stages"].append(copy.deepcopy(c["stages"][0])),
                       lambda c:c.update(fit_radius_scale=2)):
            config=config_fixture();mutate(config)
            with self.assertRaises(ValueError):
                observation_contracts.validate_field_diagnostics_config(config)

    def test_field_conversion_retains_electric_field_sign(self) -> None:
        np.testing.assert_allclose(diagnostics.field_gu_to_v_per_mm(np.array([1,-2,3]),.1),[10,-20,30])
        with self.assertRaises(ValueError):
            diagnostics.field_gu_to_v_per_mm(np.array([1]),0)

    def test_frozen_source_context_avoids_git_lookup_in_frozen_code_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="native_field_source_context_") as temporary:
            run=Path(temporary);(run/"inputs").mkdir()
            (run/"inputs/source_context.json").write_text(json.dumps({"git_sha":"a"*40,"worktree_dirty":True,"worktree_porcelain":"M tracked.py"}),encoding="utf-8")
            with mock.patch.object(subprocess,"run",side_effect=AssertionError("Git must not be invoked")):
                context=application.source_context(run)
            self.assertEqual(context["origin"],"frozen_inputs_source_context")
            self.assertEqual(context["git_sha"],"a"*40)
            self.assertTrue(context["worktree_dirty"])
            self.assertEqual(context["worktree_porcelain"],"M tracked.py")
            self.assertTrue(context["available"])

    def test_frozen_unavailable_git_marker_preserves_raw_dirty_observation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="native_field_unavailable_marker_") as temporary:
            run = Path(temporary)
            (run / "inputs").mkdir()
            source = run / "inputs/source_context.json"
            source.write_text(json.dumps({"git_sha": "unavailable", "worktree_dirty": True,
                                          "worktree_porcelain": "unavailable"}), encoding="utf-8")
            before = source.read_bytes()
            with mock.patch.object(subprocess, "run", side_effect=AssertionError("Git must not be invoked")) as invoke:
                context = application.source_context(run)
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(context["origin"], "frozen_inputs_source_context")
            self.assertEqual(context["git_sha"], "unavailable")
            self.assertFalse(context["available"])
            self.assertIsNone(context["worktree_dirty"])
            self.assertIs(context["frozen_worktree_dirty"], True)
            self.assertEqual(context["worktree_porcelain"], "unavailable")
            invoke.assert_not_called()

    def test_frozen_unavailable_status_preserves_valid_sha_and_raw_dirty(self) -> None:
        with tempfile.TemporaryDirectory(prefix="native_field_unavailable_status_") as temporary:
            run = Path(temporary)
            (run / "inputs").mkdir()
            source = run / "inputs/source_context.json"
            source.write_text(json.dumps({"git_sha": "a" * 40, "worktree_dirty": True,
                                          "worktree_porcelain": "unavailable"}), encoding="utf-8")
            before = source.read_bytes()
            with mock.patch.object(subprocess, "run", side_effect=AssertionError("Git must not be invoked")) as invoke:
                context = application.source_context(run)
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(context["git_sha"], "a" * 40)
            self.assertTrue(context["available"])
            self.assertIsNone(context["worktree_dirty"])
            self.assertIs(context["frozen_worktree_dirty"], True)
            self.assertEqual(context["worktree_porcelain"], "unavailable")
            invoke.assert_not_called()

    def test_unavailable_live_git_is_explicit_without_failing_export_context(self) -> None:
        with tempfile.TemporaryDirectory(prefix="native_field_no_git_") as temporary:
            with mock.patch.object(subprocess,"run",side_effect=AssertionError("Git must not be invoked")) as invoke:
                context=application.source_context(Path(temporary))
            self.assertFalse(context["available"])
            self.assertIsNone(context["git_sha"])
            self.assertIsNone(context["worktree_dirty"])
            invoke.assert_not_called()

    def test_producer_identity_distinguishes_actual_missing_and_different_frozen_code(self) -> None:
        with tempfile.TemporaryDirectory(prefix="native_field_producer_identity_") as temporary:
            run=Path(temporary)
            identity=application.producer_identity(run)
            self.assertEqual(identity["actual_source_sha256"],diagnostics.PRODUCER_SOURCE_SHA256)
            self.assertIsNone(identity["matches_frozen"])
            frozen=run/identity["frozen_source_path"];frozen.parent.mkdir(parents=True)
            frozen.write_text("-- deliberately different inert frozen source\n",encoding="utf-8")
            self.assertFalse(application.producer_identity(run)["matches_frozen"])
            frozen.write_bytes(diagnostics.PRODUCER_SOURCE_PATH.read_bytes())
            identity=application.producer_identity(run)
            self.assertTrue(identity['matches_frozen'])
            self.assertIsNone(identity['visualization']['matches_frozen'])
            visual=run/identity['visualization']['frozen_source_path']
            visual.parent.mkdir(parents=True,exist_ok=True)
            visual.write_bytes(b'old independent frozen rendering bytes')
            self.assertFalse(application.producer_identity(run)['visualization']['matches_frozen'])
            visual.write_bytes(figures.PRODUCER_SOURCE_PATH.read_bytes())
            self.assertTrue(application.producer_identity(run)['visualization']['matches_frozen'])
            identity=application.producer_identity(run)['projection']
            self.assertEqual(identity['actual_source_sha256'],application.PRODUCER_SOURCE_SHA256)
            self.assertIsNone(identity['matches_frozen'])
            projection=run/identity['frozen_source_path'];projection.parent.mkdir(parents=True,exist_ok=True)
            projection.write_bytes(b'precise old frozen projection implementation')
            self.assertFalse(application.producer_identity(run)['projection']['matches_frozen'])
            projection.write_bytes(application.PRODUCER_SOURCE_PATH.read_bytes())
            self.assertTrue(application.producer_identity(run)['projection']['matches_frozen'])

    def test_quadratic_fit_recovers_common_mode_curvatures_and_mixed_term(self) -> None:
        result=diagnostics.fit_transverse_quadratic(quadratic_rows(),.5)
        for key,value in {"phi0_v":7,"linear_y_v_per_mm":2,"linear_z_v_per_mm":-3,
                          "curvature_yy_v_per_mm2":8,"mixed_yz_v_per_mm2":5,"curvature_zz_v_per_mm2":-12}.items():
            self.assertAlmostEqual(result[key],value,places=11)
        self.assertLess(result["residual_rms_v"],1e-11)
        with self.assertRaises(ValueError):
            diagnostics.fit_transverse_quadratic(quadratic_rows()[:5],.5)

    def test_metal_outlines_subtract_actual_slot(self) -> None:
        electrode={"solids":[{"shape":"box","min_mm":[0,2,-1],"max_mm":[10,2.5,1]}],
                   "cutouts":[{"shape":"box","min_mm":[4,1.8,-.4],"max_mm":[6,2.7,.4]}]}
        self.assertEqual(sorted(p for kind,p in application._field_section_parts(electrode,5) if kind == 'rect'),[(2,-1,2.5,-.4),(2,.4,2.5,1)])
        self.assertEqual(sorted(p for kind,p in application._field_section_parts(electrode,3) if kind == 'rect'),[(2,-1,2.5,1)])

    def test_section_layout_uses_shared_scale_labels_and_equal_aspect(self) -> None:
        config=config_fixture();config["stages"]=config["stages"][:1]
        config["sections"]=[{"section_id":"left","position_ref":"lp_center"},
                            {"section_id":"right","position_ref":"lp_center"}]
        rows=[{**row,"stage_id":config["stages"][0]["stage_id"],"section_id":section["section_id"]}
              for section in config["sections"] for row in quadratic_rows()]
        figure,axes=figures.build_section_figure(rows,config,{section['section_id']:[] for section in config['sections']},config['stages'][0]['stage_id'],10)
        self.assertEqual(len(figure.axes),3)
        self.assertEqual(axes[0].collections[0].get_clim(),(-10,10))
        self.assertIs(axes[0].collections[0].norm,axes[1].collections[0].norm)
        self.assertEqual(axes[0].get_ylabel(),"z (mm)")
        self.assertTrue(all(ax.get_xlabel()=="y (mm)" and ax.get_aspect()==1 for ax in axes))
        figure.canvas.draw()
        with tempfile.TemporaryDirectory(prefix="native_field_plot_fixture_") as temporary:
            path=Path(temporary)/"fixture.svg"
            figure.savefig(path,format="svg")
            self.assertGreater(path.stat().st_size,0)

    def test_transfer_detail_crops_stages_and_range_without_rebasing_values(self) -> None:
        config=config_fixture()
        rows=[]
        for stage,offset in (("capture_dc",-5),("transfer_dc",2),("preextract_dc",4000)):
            for x in (0,30,90,145,180):
                rows.append(dict(stage_id=stage,section_id="axis",sample_kind="axial",electrode=0,
                                 x_mm=x,potential_v=offset+.01*x,ex_v_per_mm=-.01))
        figure,axes=figures.build_transfer_line_figure(rows,config,(30,145))
        self.assertEqual(tuple(axes[0].get_xlim()),(30,145))
        self.assertEqual(len(axes[0].lines),2)
        np.testing.assert_allclose(axes[0].lines[0].get_ydata(),[-4.7,-4.1,-3.55])
        np.testing.assert_allclose(axes[0].lines[1].get_ydata(),[2.3,2.9,3.45])
        self.assertLess(axes[0].get_ylim()[1],10)
        self.assertIn("cropped",axes[0].get_title())
        self.assertEqual(axes[0].get_ylabel(),"Potential (V)")
        figure.canvas.draw()

    def test_actual_lua_probe_converts_units_and_keeps_post_pulse_audit(self) -> None:
        executable=os.environ.get("SIMION_LUA_EXE") or shutil.which("lua") or shutil.which("lua5.1")
        if executable is None:
            path=Path(os.environ.get("ProgramFiles","C:/Program Files"))/"SIMION-2020/lua.exe"
            if path.is_file():executable=str(path)
        if executable is None:self.skipTest("Standalone Lua unavailable")
        config={name:json.loads((PROJECT/"config"/f"{name}.json").read_text(encoding="utf-8"))
                for name in ("baseline","numerics","native_operating_point")}
        config["native_projection"]=native_projection(config["baseline"],config["numerics"])
        config["native_timing"] = derive_native_timing(config["baseline"])
        d=config_fixture();d.update(section_grid_multiple=10,axial_grid_multiple=100,orthogonal_grid_multiple=10)
        config["field_diagnostics"]=d
        with tempfile.TemporaryDirectory(prefix="native_field_probe_fixture_") as temporary:
            folder=Path(temporary);config["native_field"]={"directory":str(folder)}
            shutil.copyfile(REPOSITORY/"src/msplatform/adapters/simion/resources/native_drive.lua",folder/"native_drive.lua")
            shutil.copyfile(native_resource_path("ip_probe_native_field.lua"),folder/"probe_native_field.lua")
            shutil.copyfile(REPOSITORY/"src/msplatform/adapters/simion/resources/rf_drive.lua",folder/"simion_rf_drive.lua")
            shutil.copyfile(REPOSITORY/"src/msplatform/adapters/simion/resources/voltage_waveforms.lua",folder/"voltage_waveforms.lua")
            (folder/"frozen_config.lua").write_text("return "+lua_literal(config),encoding="utf-8")
            shutil.copyfile(resource_path("native_run_path.lua"), folder / "native_run_path.lua")
            harness=r'''
local pa={}
local function amplitude(v) return v[1]+v[3]+v[5] end
function pa:potential_vc(x,y,z,v) return (x+2*y+3*z)*amplitude(v) end
function pa:field_vc(x,y,z,v) local a=amplitude(v);return -a,-2*a,-3*a end
function pa:electrode(...) assert(select('#',...)==3,'read-only electrode query expected');return false end
simion={pas={open=function(_,path) assert(path:match('processor%.pa0$'));return pa end}}
assert(loadfile(arg[1]))()
'''
            (folder/"fixture.lua").write_text(harness,encoding="utf-8")
            result=subprocess.run([executable,str(folder/"fixture.lua"),str(folder/"probe_native_field.lua")],
                                  cwd=folder,capture_output=True,text=True,encoding="utf-8",timeout=30,check=False)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            rows=application.read_field_samples(folder/"native_field_samples.csv",d)
            rf_row=next(row for row in rows if row["stage_id"]=="capture_rf_only_peak")
            expected_amplitude=3*config["baseline"]["electric"]["rf_peak_to_peak_v"]/2
            self.assertAlmostEqual(rf_row["ex_v_per_mm"],-expected_amplitude/config["numerics"]["native_grid_mm"])
            self.assertAlmostEqual(rf_row["ey_v_per_mm"],2*rf_row["ex_v_per_mm"])
            with (folder/"native_potential_audit.csv").open(encoding="utf-8") as handle:
                audit=list(csv.DictReader(handle))
            self.assertGreater(max(float(row["t_us"]) for row in audit),config["baseline"]["schedule"]["extraction_start_us"])
            self.assertEqual({float(row["t_us"]) for row in audit},
                             {float(format(time,".15g")) for time in (
                                 config["native_timing"]["primary_quench_us"]-d["epsilon_us"],
                                 config["native_timing"]["primary_quench_us"],
                                 config["native_timing"]["pulse_start_us"]+d["epsilon_us"])})
            middle = {row["t_us"] for row in rows if row["stage_id"] == "quench_total"}
            self.assertTrue(all(config["native_timing"]["primary_quench_us"] < time < config["native_timing"]["pulse_start_us"]
                                for time in middle))

    def test_export_binds_actual_csv_config_and_figures_without_native_pa(self) -> None:
        c={name:json.loads((PROJECT/"config"/f"{name}.json").read_text(encoding="utf-8"))
           for name in ("baseline","numerics")}
        d=config_fixture()
        d["stages"]=[stage for stage in d["stages"] if stage["component"]=="rf_only_peak"]
        c["field_diagnostics"]=d
        c["native_projection"]=native_projection(c["baseline"],c["numerics"])
        c["native_timing"] = derive_native_timing(c["baseline"])
        rows=[]
        for stage in d["stages"]:
            for section in d["sections"]:
                rows.extend({**row,"stage_id":stage["stage_id"],"section_id":section["section_id"]}
                            for row in quadratic_rows())
            for kind,section in (("axial","axis"),("orthogonal","lp_exit")):
                rows.extend({**row,"stage_id":stage["stage_id"],"section_id":section,"sample_kind":kind}
                            for row in quadratic_rows()[:3])
        with tempfile.TemporaryDirectory(prefix="native_field_export_fixture_") as temporary:
            run=Path(temporary)
            (run/"inputs").mkdir();(run/"simion").mkdir()
            c["native_field"]={"directory":str(run/"simion"),"role":"inert_synthetic_fixture_not_native_solver_output"}
            (run/"inputs/resolved_model.json").write_text(json.dumps(c),encoding="utf-8")
            (run/"inputs/source_context.json").write_text(json.dumps({"git_sha":"b"*40,"worktree_dirty":False}),encoding="utf-8")
            with (run/"simion/native_field_samples.csv").open("w",encoding="utf-8",newline="") as handle:
                writer=csv.DictWriter(handle,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            source = run/'simion/native_field_samples.csv'
            original_source = source.read_bytes()
            invalid_output = run/'invalid_field_output'
            source.write_bytes(original_source + original_source.splitlines(keepends=True)[1])
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                application.export_field_diagnostics(run, invalid_output)
            self.assertFalse(invalid_output.exists())
            source.write_bytes(original_source)
            original_inputs = {path: path.read_bytes() for path in (run/'inputs').iterdir()}
            metadata=application.export_field_diagnostics(run)
            self.assertEqual(source.read_bytes(), original_source)
            self.assertEqual(original_inputs, {path: path.read_bytes() for path in (run/'inputs').iterdir()})
            self.assertEqual(metadata["sample_count"],len(rows))
            self.assertEqual(metadata["native_timing"], c["native_timing"])
            self.assertEqual(len(metadata["fits"]),6)
            self.assertEqual(len(metadata["outputs"]),8)
            self.assertEqual(metadata["units"]["electric_field"],"V/mm")
            self.assertFalse((run/"simion/processor.pa0").exists())
            self.assertEqual(len(metadata["raw_samples_sha256"]),64)
            self.assertEqual(metadata["git_sha"],"b"*40)
            self.assertEqual(metadata["producer"]["actual_source_sha256"],diagnostics.PRODUCER_SOURCE_SHA256)
            self.assertIsNone(metadata["producer"]["matches_frozen"])
            self.assertEqual(metadata["symmetric_color_limits_v"][d["stages"][0]["stage_id"]],
                             metadata["symmetric_color_limits_v"][d["stages"][1]["stage_id"]])
            with self.assertRaises(FileExistsError):
                application.export_field_diagnostics(run)
            project_run=run/"project_frame_fixture"
            (project_run/"inputs").mkdir(parents=True);(project_run/"simion").mkdir()
            transformed={**c, **self.transformed_config()}
            transformed["native_field"]={"directory":str(project_run/"simion")}
            (project_run/"inputs/resolved_model.json").write_text(json.dumps(transformed),encoding="utf-8")
            for relative in ("inputs/source_context.json","simion/native_field_samples.csv"):
                shutil.copyfile(run/relative,project_run/relative)
            original=(project_run/"simion/native_field_samples.csv").read_bytes()
            project_metadata=application.export_field_diagnostics(project_run)
            self.assertEqual(len(project_metadata["outputs"]),9)
            self.assertEqual(project_metadata["raw_sample_frame_id"],c["baseline"]["clock"]["frame_id"])
            self.assertEqual(project_metadata["frame_id"],transformed["coordinate_transform"]["to_frame_id"])
            self.assertEqual(project_metadata["fit_coordinate_system"]["variables"],["local_y_mm","local_z_mm"])
            from msplatform.results.ip_field_diagnostics import open_project_field_samples
            from msplatform.io.manifest_records import file_record
            import pyarrow as pa
            project_path=project_run/'results/native_field_samples_project.parquet'
            summary_path=project_run/'results/field_diagnostics.json'
            with open_project_field_samples(file_record(summary_path),batch_size=37) as (schema,batches):
                batch_list=list(batches)
                self.assertGreater(len(batch_list),1)
                exported=pa.Table.from_batches(batch_list,schema=schema).to_pylist()
            self.assertEqual(list(exported[0]),list(rows[0]))
            expected=application.project_field_rows(rows,transformed)
            self.assertEqual(exported,expected)
            self.assertFalse((project_run/'results/native_field_samples_project.csv').exists())
            self.assertEqual(len(exported),len(rows))
            self.assertAlmostEqual(float(exported[0]["z_mm"]),9.8-rows[0]["y_mm"])
            self.assertAlmostEqual(float(exported[0]["ez_v_per_mm"]),-rows[0]["ey_v_per_mm"])
            self.assertEqual((project_run/"simion/native_field_samples.csv").read_bytes(),original)
            # A read-only derivative writes outside the source run. Both the
            # transformed table and figures must point to those actual outputs.
            outside=run/"external_field_figures"
            external_metadata=application.export_field_diagnostics(project_run,outside)
            self.assertEqual(len(external_metadata["outputs"]),9)
            for record in external_metadata["outputs"]:
                output_path=Path(record["path"])
                self.assertTrue(output_path.is_absolute())
                self.assertTrue(output_path.is_relative_to(outside))
                self.assertTrue(output_path.is_file())
            self.assertEqual((project_run/"simion/native_field_samples.csv").read_bytes(),original)
            record=next(record for record in project_metadata["outputs"] if record["path"].endswith(".parquet"))
            self.assertEqual(record["sha256"],diagnostics.file_sha256(project_path))
            original_table=project_path.read_bytes()
            project_path.write_bytes(original_table+b'changed')
            with self.assertRaises((ValueError,AssertionError)):
                with open_project_field_samples(file_record(summary_path),batch_size=37) as (_,batches):
                    list(batches)
            project_path.write_bytes(original_table)
            original_summary=summary_path.read_bytes()
            bad=json.loads(original_summary)
            bad['project_samples']['file']['path']='../native_field_samples_project.parquet'
            summary_path.write_text(json.dumps(bad),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'path'):
                with open_project_field_samples(file_record(summary_path),batch_size=37):
                    pass
            summary_path.write_bytes(original_summary)
            with self.assertRaises(ValueError):
                with open_project_field_samples(file_record(summary_path),'wrong',batch_size=37):
                    pass
            csv_destination = run / "explicit_project_samples.csv"
            command = (
                sys.executable, "-I", "-m", "msplatform", "results", "export-csv",
                "--kind", "ip-field-samples", "--reference", str(summary_path),
                "--output", str(csv_destination),
            )
            result = subprocess.run(command, cwd=run, capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            from pyarrow import csv as arrow_csv
            exported_csv = arrow_csv.read_csv(
                csv_destination,
                convert_options=arrow_csv.ConvertOptions(
                    column_types={field.name: field.type for field in schema},
                ),
            )
            self.assertEqual(exported_csv.to_pylist(), expected)
            original_export = csv_destination.read_bytes()
            rejected = subprocess.run(command, cwd=run, capture_output=True, text=True, check=False, timeout=30)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(csv_destination.read_bytes(), original_export)
            self.assertEqual(summary_path.read_bytes(), original_summary)
            self.assertEqual(project_path.read_bytes(), original_table)
            self.assertEqual((project_run/'simion/native_field_samples.csv').read_bytes(),original)



if __name__=="__main__":
    unittest.main()
