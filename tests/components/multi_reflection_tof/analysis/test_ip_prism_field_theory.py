"""Independent analytic optics/PA fixtures; no native solver or external runs."""
from __future__ import annotations

import csv
import copy
import json
from pathlib import Path
import tempfile
import unittest
import os
from unittest.mock import patch

import matplotlib
matplotlib.use("Agg")
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.applications import ip_prism_field_theory as theory
from msplatform.analysis import ip_prism_phase_space as phase_space
import importlib
import subprocess
import sys
from msplatform.analysis import beam_linear_optics
from msplatform.adapters.simion import pa_field_diagnostics
from msplatform.adapters.simion.standalone_pa_composition import PaHeader
from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results.ip_prism_records import (read_field_theory_table,
    FIELD_THEORY_FIELDS, field_theory_table_schema)


def source(pid, x, vx, t=100., z=0., vz=-2.):
    return dict(particle_id=pid, x_mm=x, y_mm=.2, z_mm=z, vx_mm_us=vx,
                vy_mm_us=0., vz_mm_us=vz, t_us=t)


def quadratic_fixture():
    header = PaHeader(-2, 1, 10000., 9, 9, 13, 1 | (100 << 4), .5, .5, .5)
    z, y, x = np.meshgrid(np.arange(13)*.5-4, np.arange(9)*.5-2, np.arange(9)*.5, indexing="ij")
    return header, x*x+2*y*y-3*z*z+4*y+5*z, [0., -2., -4., 4., 2., 2.]


class FieldTheoryTests(unittest.TestCase):
    def test_retired_module_has_no_import_or_executable(self):
        retired = "msplatform.workflows.mr_design.ip_prism_field_theory"
        with self.assertRaises(ModuleNotFoundError) as error:
            importlib.import_module(retired)
        self.assertTrue(error.exception.name == retired or retired.startswith(error.exception.name + "."))
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run([sys.executable, "-I", "-B", "-m", retired], cwd=temp,
                capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(retired.encode(), result.stderr)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_science_and_native_stencil_have_one_owner(self):
        self.assertFalse(hasattr(theory, "linear_optics"))
        self.assertFalse(hasattr(theory, "probe_pa"))
        self.assertEqual(beam_linear_optics.linear_optics.__module__, "msplatform.analysis.beam_linear_optics")
        self.assertEqual(pa_field_diagnostics.probe_pa.__module__, "msplatform.adapters.simion.pa_field_diagnostics")

    def test_linear_lens_and_emittance(self):
        # Orthogonal centered x/residual signs: x variance 1, residual variance .01.
        rows = [source(i+1, x, 2*(.3*x+.1*noise)) for i, (x, noise) in
                enumerate([(-1, -1), (-1, 1), (1, -1), (1, 1)])]
        row = beam_linear_optics.linear_optics(rows)[0]
        self.assertAlmostEqual(row["thin_lens_best_k_per_mm"], .3)
        self.assertAlmostEqual(row["residual_slope_lower_bound"], .1)
        self.assertAlmostEqual(row["rms_emittance_mm"], .1)
        self.assertAlmostEqual(row["unconstrained_waist_distance_mm"], -3.)
        self.assertNotAlmostEqual(row["sigma_projected_angle_rad"], row["sigma_slope"])
        x = np.array([r["x_mm"] for r in rows])
        slope = np.array([r["vx_mm_us"]/2 for r in rows])
        collimated = slope-.3*x
        self.assertAlmostEqual(float(np.std(collimated)), .1)
        # Independent thin-lens ray map to a target 2 mm downstream.
        k_spot = .3+1/2
        spot = x+2*(slope-k_spot*x)
        self.assertAlmostEqual(float(np.std(spot)), .2)
        self.assertGreater(float(np.std(x+2*(slope-(k_spot+.1)*x))), float(np.std(spot)))

    def test_empty_and_constant(self):
        self.assertIsNone(beam_linear_optics.linear_optics([])[0]["rms_emittance_mm"])
        row = beam_linear_optics.linear_optics([source(1, 1, 0), source(2, 1, 0)])[0]
        self.assertIsNone(row["thin_lens_best_k_per_mm"])
        self.assertIsNone(row["unconstrained_waist_distance_mm"])

    def test_exact_quadratic_anisotropic_and_mirror(self):
        header, raw, box = quadratic_fixture()
        for x in [1., -1., 0.]:
            row = pa_field_diagnostics.probe_pa(raw, header, box, [x, .5, -1.])
            self.assertEqual(row["status"], "valid")
            self.assertAlmostEqual(row["potential_v"], x*x-5.5)
            self.assertAlmostEqual(row["ex_v_per_mm"], -2*x)
            self.assertAlmostEqual(row["ey_v_per_mm"], -6)
            self.assertAlmostEqual(row["ez_v_per_mm"], -11)
            self.assertAlmostEqual(row["d2v_dx2_v_per_mm2"], 2)
            self.assertAlmostEqual(row["d2v_dy2_v_per_mm2"], 4)
            self.assertAlmostEqual(row["d2v_dz2_v_per_mm2"], -6)
            self.assertAlmostEqual(row["laplacian_v_per_mm2"], 0)
        from dataclasses import replace
        header = replace(header, dx_mm=.25, dy_mm=.4, dz_mm=.2)
        z, y, x = np.meshgrid(np.arange(13)*.2-4, np.arange(9)*.4-2, np.arange(9)*.25, indexing="ij")
        row = pa_field_diagnostics.probe_pa(x*x+2*y*y-3*z*z, header, [0, -2, -4, 2, 1.2, -1.6], [-.5, -.8, -3.])
        self.assertAlmostEqual(row["ex_v_per_mm"], 1)
        self.assertAlmostEqual(row["d2v_dz2_v_per_mm2"], -6)

    def test_invalid_stencil_preserved(self):
        header, raw, box = quadratic_fixture()
        self.assertEqual(pa_field_diagnostics.probe_pa(raw, header, box, [4, 0, -1])["reason"], "stencil_outside_pa")
        self.assertEqual(pa_field_diagnostics.probe_pa(raw, header, box, [4.1, 0, -1])["reason"], "probe_outside_pa")
        raw[6, 4, 2] = 2*header.max_voltage
        rows = theory.sample_drift_path_fields([source(7, 1, 0)], [dict(name="down", z_mm=-1)], header, raw, box, 524, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(next(r for r in rows if r["plane_name"] == "down")["reason"], "electrode_in_stencil")
        self.assertEqual({r["particle_id"] for r in rows}, {7})

    def test_signed_charge_acceleration_and_longitudinal_slope_term(self):
        header, raw, box = quadratic_fixture()
        # At the rounded downstream node x=1,y=0,z=-1: Ex=-2, Ez=-11
        # for V=x²+2y²-3z²+4y+5z, with Ez=6z-5.
        # x'=0.2 therefore Ex+x'Ez=-4.2, distinctly different from Ex.
        state = source(7, 1., .4)
        mass_kg, unit_charge = 524*1.66053906660e-27, 1.602176634e-19
        kz_ev = .5*mass_kg*2000**2/unit_charge
        for charge in [1, -1]:
            rows = theory.sample_drift_path_fields([state], [dict(name="down", z_mm=-1)], header, raw, box, 524, charge)
            row = next(r for r in rows if r["plane_name"] == "down")
            self.assertEqual(row["status"], "valid")
            self.assertAlmostEqual(row["propagation_time_us"], .5)
            self.assertAlmostEqual(row["ex_v_per_mm"], -2.)
            self.assertAlmostEqual(row["ez_v_per_mm"], -11.)
            expected_kick = charge*unit_charge/mass_kg*(-2*1000)*(.5e-6)*1e-3
            self.assertAlmostEqual(row["local_field_hold_kick_vx_mm_us"], expected_kick)
            self.assertAlmostEqual(row["drift_path_dxprime_ds_per_mm"], charge*(-2+.2*(-11))/(2*kz_ev))

    def test_noncommon_birth_z_and_clock_and_target_lens(self):
        rows = [source(1, -1, .4, t=100, z=.5), source(2, 1, -.4, t=101, z=0)]
        original = json.dumps(rows)
        stats, optics, decisions = phase_space.drift_reference_rows(rows, [dict(name="a", z_mm=-1), dict(name="b", z_mm=-2)], 524)
        self.assertAlmostEqual(stats[0]["mean_t_us"], (100.75+101.5)/2)
        self.assertAlmostEqual(stats[0]["time_sigma_ns"], 375)
        self.assertEqual(json.dumps(rows), original)
        self.assertEqual(len(decisions), 4)
        a = optics[0]
        self.assertAlmostEqual(a["thin_lens_target_spot_best_k_per_mm"], a["thin_lens_best_k_per_mm"]+1)
        self.assertAlmostEqual(a["target_spot_lower_bound_mm"], a["residual_slope_lower_bound"])

    def test_unreachable_plane_not_removed(self):
        stats, _, decisions = phase_space.drift_reference_rows([source(1, 0, 0)], [dict(name="birth", z_mm=0)], 524)
        self.assertEqual(stats[0]["missing_ids"], [1])
        self.assertIsNone(stats[0]["time_sigma_ns"])
        self.assertEqual(decisions[0]["reason"], "plane_not_strictly_future_downstream")

    def test_paired_covariance_at_exact_crossing(self):
        rows = [source(1, -1, .4, t=100, z=.5), source(2, 1, -.4, t=101, z=0)]
        cov = phase_space.drift_plane_covariances(rows, [dict(name="a", z_mm=-1)])
        # Arrival times [100.75,101.5], x=[-.7,.8]: Cov=.375*.75.
        row = next(r for r in cov if r["first_quantity"] == "t_us" and r["second_quantity"] == "x_mm")
        self.assertAlmostEqual(row["covariance"], .28125)
        self.assertTrue(row["complete_source"])

    def test_export_fixture_and_identity(self):
        self._export_fixture(False)

    def test_export_lens_axis_fixture(self):
        self._export_fixture(True)

    def _export_fixture(self, lens):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)/"recorded"
            run.mkdir()
            output = Path(temp)/"diagnostic"
            (run/"inputs").mkdir()
            case = run/"case"
            case.mkdir()
            header, raw, box = quadratic_fixture()
            path = case/"field.pa"
            path.write_bytes(header.pack()+np.asarray(raw, dtype="<f8").tobytes())
            original = path.read_bytes()
            states = [source(1, -.5, .1), source(2, .5, -.1)]
            (case/"source_states.json").write_text(json.dumps(states))
            geometry = dict(geometry_checks=dict(box_mm=box, grid_dimensions=[9, 9, 13]))
            if lens:
                geometry.update(geometry=dict(lens_electrodes=[dict(namespace="fixture")]), exit_z_mm=0.)
                geometry["geometry_checks"]["nominal_y_mm"] = 0.
            (case/"geometry.json").write_text(json.dumps(geometry))
            census = case/"census.csv"
            census.write_text("particle_id\n1\n2\n3\n")
            owner = dict(field_case_id="B_fixture", directory=str(case), field_path=str(path), source_census_csv=str(census),
                         source_count=2, mother_count=3, mass_u=524, charge_state=1, pitch_mm=[.5]*3)
            contract = dict(observation_planes=[dict(name="near", z_mm=-1), dict(name="exit", z_mm=-2)])
            if lens:
                contract["numerics"] = dict(probe_step_mm=.6)
            (run/"inputs/resolved_study.json").write_text(json.dumps(dict(field_owners=[owner], contract=contract)))
            from msplatform.io.file_identity import file_sha256
            original_hash = file_sha256
            def bounded_hash(candidate):
                self.assertNotEqual(Path(candidate).resolve(), path.resolve(), "diagnostic rehashed the native PA")
                return original_hash(candidate)
            original_figure = theory.figures.build_field_theory_figure
            def held_source_figure(*args):
                if os.name == "nt":
                    with self.assertRaises(PermissionError):
                        (case/"geometry.json").write_text("{}")
                return original_figure(*args)
            sources_before = {p: p.read_bytes() for p in (case/"source_states.json", case/"geometry.json", census)}
            with patch("msplatform.io.manifest_records.file_sha256", side_effect=bounded_hash), \
                 patch("msplatform.io.file_identity.file_sha256", side_effect=bounded_hash), \
                 patch.object(theory.figures, "build_field_theory_figure", side_effect=held_source_figure):
                metadata = theory.export_field_theory(run, output)
            self.assertEqual({p: p.read_bytes() for p in sources_before}, sources_before)
            self.assertEqual(metadata["fields"][0]["upstream_not_transferred_ids"], [3])
            self.assertFalse(metadata["fields"][0]["full_pa_hash_performed"])
            self.assertEqual(len(metadata["source_dependencies"]), 9)
            with self.assertRaisesRegex(ValueError, "outside the original"):
                theory.export_field_theory(run, run/"forbidden")
            self.assertEqual(path.read_bytes(), original)
            self.assertTrue((output/"field_theory.png").stat().st_size > 1000)
            metadata_record = file_record(output/"metadata.json")
            self.assertEqual(metadata["schema_version"], 2)
            self.assertFalse(list(output.glob("*.csv")))
            self.assertEqual(read_field_theory_table(metadata_record, "drift_path_field_probes").num_rows, 6)
            exported = Path(temp)/"probes-export.csv"
            export_csv("ip-prism-field-theory", metadata_record, exported, table="drift_path_field_probes")
            with exported.open() as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), 6)
            with self.assertRaisesRegex(ValueError, "outside published"):
                export_csv("ip-prism-field-theory", metadata_record, output/"mirror.csv", table="drift_path_field_probes")
            if not lens:
                # The CLI consumes the same publication from outside the checkout.
                cli_export = Path(temp)/"cli-export.csv"
                command = [sys.executable, "-I", "-B", "-m", "msplatform", "results", "export-csv",
                           "--kind", "ip-prism-field-theory", "--reference", metadata_record["path"]]
                result = subprocess.run([*command, "--output", str(cli_export), "--table", "drift_path_field_probes"],
                                        cwd=temp, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(cli_export.read_bytes(), exported.read_bytes())
                missing = Path(temp)/"missing-table.csv"
                result = subprocess.run([*command, "--output", str(missing)], cwd=temp, capture_output=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"--table", result.stderr)
                self.assertFalse(missing.exists())
            axis_path = output/"lens_axis_field_response.parquet"
            self.assertEqual(axis_path.exists(), lens)
            self.assertEqual("lens_axis_sampling" in metadata, lens)
            if lens:
                rows = read_field_theory_table(metadata_record, "lens_axis_field_response").to_pylist()
                self.assertEqual(len(rows), 5)
                np.testing.assert_allclose([float(r["requested_z_mm"]) for r in rows], [0., -.6, -1.2, -1.8, -2.], rtol=0, atol=1e-15)
                self.assertEqual({r["field_case_id"] for r in rows}, {"B_fixture"})
                self.assertAlmostEqual(float(rows[0]["d2v_dx2_v_per_mm2"]), 2.)

    def test_lens_axis_quadrupole_mirror_and_invalid_rows(self):
        header, raw, box = quadratic_fixture()
        z, y, x = np.meshgrid(np.arange(13)*.5-4, np.arange(9)*.5-2, np.arange(9)*.5, indexing="ij")
        raw = 3*(x*x-y*y)+0*z
        prepared = dict(exit_z_mm=0., geometry_checks=dict(box_mm=box, nominal_y_mm=0.))
        planes = [dict(name="last", z_mm=-1.)]
        rows = pa_field_diagnostics.probe_lens_axis(raw, header, prepared, planes, .2)
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["node_z_mm"], rows[1]["node_z_mm"])
        for row in rows:
            self.assertEqual(row["status"], "valid")
            self.assertAlmostEqual(row["ex_v_per_mm"], 0.)
            self.assertAlmostEqual(row["d2v_dx2_v_per_mm2"], 6.)
            self.assertAlmostEqual(row["d2v_dy2_v_per_mm2"], -6.)
            self.assertAlmostEqual(row["d2v_dz2_v_per_mm2"], 0.)
        raw[8, 4, 0] = 2*header.max_voltage
        rows = pa_field_diagnostics.probe_lens_axis(raw, header, prepared, planes, .2)
        invalid = [r for r in rows if r["status"] == "invalid"]
        self.assertTrue(invalid)
        self.assertEqual(invalid[0]["reason"], "electrode_in_stencil")
        self.assertIn("node_z_mm", invalid[0])
        self.assertNotIn("potential_v", invalid[0])
        self.assertEqual(len(rows), 6)
        outside = pa_field_diagnostics.probe_lens_axis(raw, header, prepared, [dict(z_mm=-4.5)], 1.)[-1]
        self.assertEqual(outside["reason"], "probe_outside_pa")
        self.assertEqual(outside["requested_z_mm"], -4.5)

    def test_lens_axis_rejects_invalid_sampling_contract(self):
        header, raw, box = quadratic_fixture()
        prepared = dict(exit_z_mm=0., geometry_checks=dict(box_mm=box, nominal_y_mm=0.))
        for step in [0., -1., float("nan"), float("inf")]:
            with self.subTest(step=step), self.assertRaises(ValueError):
                pa_field_diagnostics.probe_lens_axis(raw, header, prepared, [dict(z_mm=-1.)], step)
        with self.assertRaises(ValueError):
            pa_field_diagnostics.probe_lens_axis(raw, header, prepared, [dict(z_mm=1.)], .1)


class FieldTheoryProductTests(unittest.TestCase):
    def make_report(self, root, *, count=2, invalid=False):
        run=root/"recorded";run.mkdir();(run/"inputs").mkdir();case=run/"case";case.mkdir()
        header, raw, box=quadratic_fixture()
        if invalid: raw[:]=2*header.max_voltage
        pa_path=case/"field.pa";pa_path.write_bytes(header.pack()+np.asarray(raw,dtype="<f8").tobytes())
        states=[source(1,-.5,.1),source(2,.5,-.1)][:count]
        (case/"source_states.json").write_text(json.dumps(states))
        (case/"geometry.json").write_text(json.dumps(dict(geometry_checks=dict(box_mm=box,
            grid_dimensions=[9,9,13],nominal_y_mm=0.),geometry=dict(lens_electrodes=[dict(namespace="fixture")]),exit_z_mm=0.)))
        census=case/"census.csv";census.write_text("particle_id\n1\n2\n3\n")
        owner=dict(field_case_id="B_fixture",directory=str(case),field_path=str(pa_path),source_census_csv=str(census),
            source_count=len(states),mother_count=3,mass_u=524,charge_state=1,pitch_mm=[.5]*3)
        (run/"inputs/resolved_study.json").write_text(json.dumps(dict(field_owners=[owner],contract=dict(
            observation_planes=[dict(name="near",z_mm=-1),dict(name="exit",z_mm=-2)],numerics=dict(probe_step_mm=.6)))))
        output=root/"diagnostic";theory.export_field_theory(run,output)
        return output, pa_path

    def test_empty_and_all_invalid_are_typed_without_invented_values(self):
        for count, invalid in ((0,False),(2,True)):
            with self.subTest(count=count,invalid=invalid), tempfile.TemporaryDirectory() as temp:
                output, pa_path=self.make_report(Path(temp),count=count,invalid=invalid)
                reference=file_record(output/"metadata.json")
                # Cold product reading/export needs no original native PA.
                pa_path.unlink()
                for name in FIELD_THEORY_FIELDS:
                    table=read_field_theory_table(reference,name)
                    self.assertTrue(table.schema.equals(field_theory_table_schema(name),check_metadata=True))
                probes=read_field_theory_table(reference,"drift_path_field_probes")
                if count==0:
                    self.assertEqual(probes.num_rows,0)
                    self.assertEqual(read_field_theory_table(reference,"drift_decisions").num_rows,0)
                    destination = Path(temp) / "empty.csv"
                    export_csv("ip-prism-field-theory", reference, destination, table="drift_path_field_probes")
                    with destination.open(encoding="utf-8", newline="") as stream:
                        self.assertEqual(list(csv.reader(stream)), [probes.column_names])
                else:
                    self.assertEqual(probes["status"].to_pylist(),["invalid"]*6)
                    self.assertEqual(probes["potential_v"].to_pylist(),[None]*6)
                    stats=read_field_theory_table(reference,"field_probe_statistics")
                    self.assertEqual(stats["valid_count"].to_pylist(),[0]*3)
                    self.assertEqual(stats["mean_potential_v"].to_pylist(),[None]*3)
                axis=read_field_theory_table(reference,"lens_axis_field_response")
                self.assertEqual(axis.num_rows,5)
                self.assertFalse(list(output.glob("*.csv")))

    def test_strict_provider_rejects_bad_types_membership_nulls_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);output,_=self.make_report(root)
            metadata=output/"metadata.json";document=json.loads(metadata.read_text())
            selected=next(r for r in document["files"] if r.get("table_name")=="drift_decisions")
            payload=Path(selected["path"]);original=payload.read_bytes()
            for fault in ("legacy","rows","duplicate","missing","csv","format","type","null","hash","native_scope","foreign","source_count","lens_count"):
                current=copy.deepcopy(document);payload.write_bytes(original)
                record=next(r for r in current["files"] if r.get("table_name")=="drift_decisions")
                if fault=="legacy":current["schema_version"]=1
                elif fault=="rows":record["rows"]+=1
                elif fault=="duplicate":current["files"].append(dict(record))
                elif fault=="missing":current["files"].remove(record)
                elif fault=="csv":record["path"]=str(output/"drift_decisions.csv")
                elif fault=="format":record["format"]="csv"
                elif fault=="native_scope":current["fields"][0]["full_pa_hash_performed"]=True
                elif fault=="source_count":current["fields"][0]["source_count"]-=1
                elif fault=="lens_count":current["lens_axis_sampling"]["sample_count"]+=1
                elif fault=="hash":payload.write_bytes(original+b"tamper")
                else:
                    table=pq.read_table(payload);index=table.schema.get_field_index("particle_id")
                    if fault=="type":table=table.set_column(index,"particle_id",pa.array([float(i) for i in table["particle_id"].to_pylist()]))
                    elif fault=="foreign":
                        index=table.schema.get_field_index("field_case_id")
                        table=table.set_column(index,table.schema.field(index),pa.array(["foreign"]*table.num_rows))
                    else:table=table.set_column(index,pa.field("particle_id",pa.int64(),nullable=True),pa.array([None]*table.num_rows,type=pa.int64()))
                    pq.write_table(table,payload);record.update(file_record(payload))
                metadata.write_text(json.dumps(current))
                with self.subTest(fault=fault),self.assertRaises((ValueError,AssertionError)):
                    read_field_theory_table(file_record(metadata),"drift_decisions")
            payload.write_bytes(original);metadata.write_text(json.dumps(document))
            reference=file_record(metadata)
            outside=root/"decisions.csv";export_csv("ip-prism-field-theory",reference,outside,table="drift_decisions")
            incorrect = root / "incorrect.csv"
            with self.assertRaises((ValueError, KeyError)):
                export_csv("ip-prism-field-theory", reference, incorrect, table="not_declared")
            self.assertFalse(incorrect.exists())
            with self.assertRaises(FileExistsError):export_csv("ip-prism-field-theory",reference,outside,table="drift_decisions")
            alias=root/"alias.csv";os.link(payload,alias)
            with self.assertRaises(FileExistsError):export_csv("ip-prism-field-theory",reference,alias,table="drift_decisions")
            self.assertEqual(payload.read_bytes(),original)


if __name__ == "__main__":
    unittest.main()
