"""Recorded IP/Prism analysis and assembly-only replay; no new production."""
from __future__ import annotations

import copy
from importlib.resources import files
import csv
import shutil
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.workflows.mr_design.ip_prism_distance_study import (
    lua_literal, read_source, validate_contour_contract, validate_replay_contract,
    prepare_replay_package, analyze_replay_package, prepare, prepare_recorded_analysis,
)
from msplatform.execution.retention import file_record

MODULE = "msplatform.workflows.mr_design.ip_prism_distance_study"


class FrozenStudySourceTests(unittest.TestCase):
    def test_external_selected_core_provider_is_frozen_without_checkout_fallback(self):
        """Source harness: real regular package outside checkout, no installer."""
        repo = Path(__file__).resolve().parents[4]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = root / "external/msplatform"
            shutil.copytree(Path(str(files("msplatform"))), provider,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            physics = provider / "contracts/particle_physics.py"
            physics.write_bytes(physics.read_bytes() + b"\n# selected external provider identity\n")
            resource_names = ("contracts/particle_count_policy.json", "execution/resources/host_resource_policy.json",
                              "execution/resources/artifact_retention.json", "execution/resources/artifact_capacity_policy.json")
            for relative in resource_names:
                selected = provider / relative
                selected.write_bytes(selected.read_bytes() + b"\n")
            # The actual old body is supplied by the evidence driver, never a
            # synthetic copy of its algorithm or a modified historical input.
            import os
            old_source = os.environ.get("MR_FREEZE_CODE_BEFORE_SOURCE", "")
            child = r'''
import hashlib, importlib.util, json, pathlib, shutil, sys, traceback
from unittest.mock import patch
provider, repo, output, mode, old_source = map(pathlib.Path, sys.argv[1:])
mode = str(mode)
sys.path[:0] = [str(provider.parent), str(repo)]
from msplatform.workflows.mr_design import ip_prism_distance_study as study
import msplatform
assert pathlib.Path(msplatform.__file__).resolve().parent == provider.resolve()
if mode == "old":
    spec = importlib.util.spec_from_file_location("old_actual_mr_freeze", old_source)
    study = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(study)
output.mkdir()
if mode == "tamper":
    from msplatform.execution import inputs
    original_copy = shutil.copyfile
    def corrupt(source, destination, *args, **kwargs):
        result = original_copy(source, destination, *args, **kwargs)
        if pathlib.Path(source) == provider / "contracts/particle_physics.py":
            target = pathlib.Path(destination)
            payload = target.read_bytes()
            target.write_bytes(b"#" + payload[1:])
        return result
    with patch.object(inputs.shutil, "copyfile", side_effect=corrupt):
        study.freeze_code(output)
else:
    study.freeze_code(output)
if mode == "new":
    selected = ["contracts/particle_physics.py", "contracts/particle_count_policy.json",
                "execution/resources/host_resource_policy.json", "execution/resources/artifact_retention.json",
                "execution/resources/artifact_capacity_policy.json"]
    receipts = []
    for relative in selected:
        source = provider / relative
        target = output / "code/src/msplatform" / relative
        assert target.read_bytes() == source.read_bytes()
        assert source.read_bytes() != (repo / "src/msplatform" / relative).read_bytes()
        receipts.append(dict(logical_path="src/msplatform/" + relative, selected_path=str(source),
                             sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    # The original function overwrites its owned staging files on reentry.
    target = output / "code/src/msplatform/contracts/particle_physics.py"
    target.write_bytes(b"changed owned staging")
    study.freeze_code(output)
    assert target.read_bytes() == (provider / "contracts/particle_physics.py").read_bytes()
    print("EXTERNAL_SELECTED_PROVIDER=" + json.dumps(receipts))
'''
            def invoke(mode, label):
                return subprocess.run([sys.executable, "-I", "-B", "-c", child,
                    str(provider), str(repo), str(root / label), mode, old_source], cwd=root,
                    capture_output=True, text=True, encoding="utf-8", errors="backslashreplace", timeout=60)
            if old_source:
                old = invoke("old", "old")
                self.assertNotEqual(old.returncode, 0)
                self.assertIn("ValueError", old.stderr)
                self.assertIn("relative", old.stderr)
                print("OLD_SELECTED_PROVIDER_RED=" + json.dumps(dict(returncode=old.returncode, stderr=old.stderr)))
            fixed = invoke("new", "new")
            self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
            self.assertIn("EXTERNAL_SELECTED_PROVIDER=", fixed.stdout)
            print(fixed.stdout)
            for index, relative in enumerate((resource_names[0], resource_names[1], "contracts/particle_physics.py")):
                with self.subTest(missing=relative):
                    selected = provider / relative
                    payload = selected.read_bytes()
                    try:
                        selected.unlink()
                        missing = invoke("missing", "missing_" + str(index))
                        self.assertNotEqual(missing.returncode, 0)
                        expected_error = "ModuleNotFoundError" if relative.endswith("particle_physics.py") else "FileNotFoundError"
                        self.assertIn(expected_error, missing.stderr)
                    finally:
                        selected.write_bytes(payload)
            tampered = invoke("tamper", "tamper")
            self.assertNotEqual(tampered.returncode, 0)
            self.assertIn("AssertionError", tampered.stderr)
            self.assertIn("frozen input", tampered.stderr)


class DistanceContractTests(unittest.TestCase):
    def setUp(self):
        self.contract=dict(schema_version=1,role="ip_prism_distance_experiment",
                           references={k:{} for k in ("geometry","voltages","component_particle_state","source_census","native_timing")},
                           distances_mm=[52.828,10,15,20],numerics=dict(box_mm=[0,-105,-120,16,-25,25],pitch_mm=[.1,.2,.1],
                           convergence_v=1e-5,maximum_step_us=.001,sample_interval_us=.002,maximum_flight_us=10,
                           trajectory_quality=8,probe_step_mm=.1),observation_planes=[dict(name="p1_exit",z_mm=-98)],
                           committed_new_bytes=1000,limits={},claim="local fixed measured states",official_sources=[])

    def test_lua_projection_rejects_nonfinite(self):
        self.assertIn('["vz"]=-40',lua_literal({"vz":-40,"frame":"MR"}))
        with self.assertRaises(ValueError):
            lua_literal(float("nan"))

    def test_measured_source_keeps_missing_mother_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=dict(particle_id=1,instrument_time_us=7500.7,mass_amu=524,charge_state=1,
                        position_x_mm=.1,position_y_mm=-55,position_z_mm=0,
                        velocity_x_m_s=20,velocity_y_m_s=10,velocity_z_m_s=-40000)
            census=[dict(particle_id=1,transfer_status="transferred"),dict(particle_id=2,transfer_status="not_transferred")]
            for name,rows in (("source",[source]),("census",census)):
                with (root/f"{name}.csv").open("w",newline="") as stream:
                    writer=csv.DictWriter(stream,fieldnames=rows[0].keys());writer.writeheader();writer.writerows(rows)
            actual,mother=read_source(root/"source.csv",root/"census.csv")
            self.assertEqual((len(actual),len(mother)),(1,2))
            source["velocity_z_m_s"]=40000
            with (root/"source.csv").open("w",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=source.keys());writer.writeheader();writer.writerow(source)
            with self.assertRaisesRegex(ValueError,"negative z"):
                read_source(root/"source.csv",root/"census.csv")


class RetiredProductionContractTests(unittest.TestCase):
    def test_exit_relaunch_contracts_create_no_run_or_plan(self):
        for role in ("ip_prism_distance_experiment", "ip_prism_contour_focus_experiment"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                contract = root / "contract.json"
                contract.write_text(json.dumps({"role": role}), encoding="utf-8")
                run = root / "new-run"
                with self.assertRaisesRegex(ValueError, "exit relaunch is retired"):
                    prepare(run, contract)
                self.assertFalse(run.exists())

    def test_v6_is_recorded_only(self):
        contract = ContourContractFixture().contract()
        with self.assertRaisesRegex(ValueError, "unsupported contour"):
            validate_contour_contract(contract)
        validate_contour_contract(contract, recorded_author=True)


class ContourContractFixture:
    def contract(self):
        numerical = DistanceContractTests()
        numerical.setUp()
        old = numerical.contract
        return dict(schema_version=6, electrode_collision_model="canonical_lens_first_contact", role="ip_prism_contour_focus_experiment",field_sources={"B_field":{"action":"build"}},
                    references={"geometry": {}, "voltages": {}},
                    source_registration=dict(translation_mm=[0, -225, 0], from_frame_id="IP-world", to_frame_id="test_frame"),
                    cases=[dict(case_id="B", label="B formed", source_run="source_B", distance_mm=10,
                                pitch_mm=[.1, .2, .2], maximum_step_us=.001, field_case_id="B_field", physical_aperture=None, lens_elements=[]),
                           dict(case_id="B_half_dt", label="B half step", source_run="source_B", distance_mm=10,
                                pitch_mm=[.1, .2, .2], maximum_step_us=.0005, field_case_id="B_field", physical_aperture=None, lens_elements=[])],
                    numerics=old["numerics"], observation_planes=old["observation_planes"],
                    aperture_comparison=dict(plane_names=["p1_exit"], half_widths_mm=[.1, .2], center_x_mm=0,
                                             center_y_mm=-55, slit_x_half_width_mm=None, reference_case_id="B", frame="reference_normal"),
                    plain_lua_executable="lua.exe", committed_new_bytes=1000, claim="local actual-field comparison",
                    official_sources=[])

    def source_case(self, path):
        path.mkdir()
        (path/"simion").mkdir()
        rows = [dict(event="source", particle_id=1, reason="birth", t_us=0, x_mm=0, y_mm=170, z_mm=0,
                     vx_mm_us=.1, vy_mm_us=.2, vz_mm_us=-40),
                dict(event="extraction_exit", particle_id=1, reason="acceptance_surface", t_us=7500.7,
                     x_mm=.1, y_mm=170, z_mm=0, vx_mm_us=.1, vy_mm_us=.2, vz_mm_us=-40),
                dict(event="terminal", particle_id=1, reason="acceptance_surface", t_us=7500.7,
                     x_mm=.1, y_mm=170, z_mm=0, vx_mm_us=.1, vy_mm_us=.2, vz_mm_us=-40),
                dict(event="terminal", particle_id=2, reason="solver_stop", t_us=10,
                     x_mm=0, y_mm=1, z_mm=1, vx_mm_us=0, vy_mm_us=0, vz_mm_us=0)]
        with (path/"simion/events.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
        model = dict(coordinate_transform=dict(to_frame_id="IP-world"), baseline=dict(clock=dict(epoch_us=100)),
                     source=dict(species=dict(mass_amu=524, charge_state=1)), native_timing=dict(pulse_start_us=7500.2))
        return dict(run=str(path), config=model, sources={1: rows[0], 2: rows[-1]}, exits={1: rows[1]},
                    terminals={1: rows[2], 2: rows[3]}, source_records=[dict(path=str(path/"simion/events.csv"), sha256="ABC")])

class RecordedContourAnalysisTests(unittest.TestCase):
    def _failed_native_source(self):
        from tests.components.multi_reflection_tof.analysis import test_ip_prism_local_diagnostics as f
        fixture=f.LocalPrismDiagnosticsTests("test_empty_statistics_do_not_invent_fwhm")
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        source=fixture.run;folder=source/"simion/case_01";folder.parent.mkdir()
        shutil.move(str(source/"case_current"),folder)
        for name in ("axis_field.csv","geometry.json","source_occupancy.csv"):
            (folder/name).write_text("small bound evidence")
        case=dict(fixture.contract["cases"][0],directory=str(folder),source_count=2,mother_count=3,mass_u=524.,
                  source_run="original-IP",source_csv=str(source/"inputs/component_particle_state.csv"),
                  source_census_csv=str(source/"inputs/source_census.csv"))
        resolved=dict(role="resolved_ip_prism_contour_focus_study",cases=[case],
                      contract=dict(observation_planes=[dict(name=n,z_mm=z) for n,z in
                                          (("p1_near",-52.828),("p1_far",-82.),("p1_exit",-98.))]))
        (source/"inputs/resolved_study.json").write_text(json.dumps(resolved))
        projection=source/"inputs/native_sources/source_01/provider_voltage_projection.json"
        projection.parent.mkdir(parents=True);projection.write_text("{}")
        (source/"results").mkdir();(source/"logs").mkdir()
        (source/"summary.json").write_text(json.dumps(dict(role="ip_prism_distance_study_summary",status="failed",stage="automatic_local_diagnostics")))
        (source/"results/simion_batch_resource_usage.json").write_text(json.dumps(dict(role="multipole_resource_usage",status="completed",failure_class=None,execution_wave=dict(process_count=1))))
        (source/"logs/fly_batch_0001.log").write_text("IP_PRISM_CASE=PASS current stage=fly\n")
        (source/"run_config.json").write_text(json.dumps(dict(project="multi_reflection_tof",run_id=source.name,inputs={})))
        case.update(directory="simion/case_01",source_csv="inputs/component_particle_state.csv",source_census_csv="inputs/source_census.csv")
        (source/"inputs/resolved_study.json").write_text(json.dumps(resolved))
        self._seal_failed_fixture(source)
        destination=source/"new_analysis";destination.mkdir();(destination/"inputs").mkdir()
        (destination/"run_config.json").write_text(json.dumps(dict(inputs={},parameters={})))
        return source,destination

    def _seal_failed_fixture(self, source):
        paths=[p for folder in (source/"inputs",source/"simion",source/"results",source/"logs")
               for p in folder.rglob("*") if p.is_file()]+[source/"summary.json"]
        manifest=dict(project="multi_reflection_tof",run_id=source.name,status="failed",
                      run_config=file_record(source/"run_config.json"),inputs={},outputs=[file_record(p) for p in paths])
        (source/"run_manifest.json").write_text(json.dumps(manifest))

    def test_complete_failed_native_stage_is_consumed_without_pa_or_dense_sample_parse(self):
        source,destination=self._failed_native_source()
        loader="msplatform.workflows.mr_design.ip_prism_local_diagnostics._load_rows"
        from msplatform.workflows.mr_design import ip_prism_local_diagnostics as local
        original=local._load_rows
        def small_rows(path,**kwargs):
            self.assertNotEqual(Path(path).name,"samples.csv")
            return original(path,**kwargs)
        with patch(MODULE+".freeze_code"),patch(loader,side_effect=small_rows):
            prepare_recorded_analysis(destination,source)
        receipt=json.loads((destination/"inputs/recorded_source_binding.json").read_text())
        self.assertEqual(receipt["stage_qualification"]["producer_status"],"failed")
        self.assertEqual(receipt["stage_qualification"]["cohort_closure"][0]["terminal_count"],2)
        self.assertEqual(json.loads((source/"run_manifest.json").read_text())["status"],"failed")
        rebound=json.loads((destination/"inputs/resolved_study.json").read_text())
        self.assertEqual(rebound["cases"][0]["directory"],str(source/"simion/case_01"))
        self.assertEqual((destination/"inputs/native_resolved_study.json").read_bytes(),(source/"inputs/resolved_study.json").read_bytes())
        self.assertFalse(any(p.suffix==".pa" for p in destination.rglob("*")))

    def test_failed_native_stage_rejects_incomplete_or_changed_evidence(self):
        for fault in ("stage","usage","marker","terminal","source","tamper","project"):
            with self.subTest(fault=fault):
                source,destination=self._failed_native_source()
                if fault=="stage":
                    (source/"summary.json").write_text(json.dumps(dict(role="ip_prism_distance_study_summary",status="failed",stage="native_fly")))
                elif fault=="usage":
                    (source/"results/simion_batch_resource_usage.json").write_text(json.dumps(dict(status="process_failed",failure_class="native",execution_wave=dict(process_count=1))))
                elif fault=="marker":
                    (source/"logs/fly_batch_0001.log").write_text("IP_PRISM_CASE=PASS missing stage=fly\n")
                elif fault in {"terminal","source"}:
                    path=source/("simion/case_01/events.csv" if fault=="terminal" else "inputs/component_particle_state.csv")
                    lines=path.read_text().splitlines()
                    lines=[line for line in lines if not line.startswith("terminal,1,")] if fault=="terminal" else lines[:-1]
                    path.write_text("\n".join(lines)+"\n")
                elif fault=="project":
                    config=json.loads((source/"run_config.json").read_text());config["project"]="wrong"
                    (source/"run_config.json").write_text(json.dumps(config))
                if fault!="tamper":self._seal_failed_fixture(source)
                else:(source/"logs/fly_batch_0001.log").write_text("changed unbound bytes")
                with patch(MODULE+".freeze_code"),self.assertRaises((ValueError,AssertionError)):
                    prepare_recorded_analysis(destination,source)

    def test_recorded_inputs_are_bound_without_pa_or_refly(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/"producer";folder=source/"simion/case_01"
            folder.mkdir(parents=True);(source/"inputs").mkdir()
            paths=[]
            for name in ("events.csv","samples.csv","axis_field.csv","geometry.json","source_occupancy.csv"):
                path=folder/name;path.write_text("unchanged actual evidence\n");paths.append(path)
            for name in ("source.csv","census.csv"):
                path=source/"inputs"/name;path.write_text("original complete cohort\n");paths.append(path)
            cohort=paths[-2]
            projection=source/"inputs/native_sources/source_01/provider_voltage_projection.json"
            projection.parent.mkdir(parents=True);projection.write_text("{}")
            paths.append(projection)
            case=dict(case_id="B",source_run="original-IP-producer",directory=str(folder),source_csv=str(cohort),source_census_csv=str(paths[-2]),
                      field_path=str(folder/"absent-field.pa"))
            study=source/"inputs/resolved_study.json"
            native_contract=dict(ContourContractFixture().contract(), schema_version=2,
                                 limits={"transient_run_directory_bytes":34359738368,
                                         "transient_run_directory_sample_interval_seconds":30})
            native_contract.pop("field_sources"); native_contract.pop("electrode_collision_model")
            for row in native_contract["cases"]:
                row.pop("lens_elements")
            study.write_text(json.dumps(dict(role="resolved_ip_prism_contour_focus_study",cases=[case],contract=native_contract)))
            paths.append(study)
            config=source/"run_config.json";config.write_text(json.dumps(dict(inputs={})))
            manifest=dict(project="multi_reflection_tof",status="success",run_config=file_record(config),
                          inputs={"cohort":file_record(paths[-3])},outputs=[file_record(p) for p in paths])
            (source/"run_manifest.json").write_text(json.dumps(manifest))
            destination=root/"analysis";destination.mkdir();(destination/"inputs").mkdir()
            (destination/"run_config.json").write_text(json.dumps(dict(inputs={},parameters={})))
            with patch(MODULE+".freeze_code"):
                prepare_recorded_analysis(destination,source)
            result=json.loads((destination/"run_config.json").read_text())
            self.assertEqual(result["parameters"]["workflow"],"ip_prism_contour_recorded_analysis")
            self.assertFalse(result["parameters"]["new_solver_execution"])
            self.assertTrue(set(map(str,paths))<=set(result["inputs"].values()))
            self.assertNotIn(case["field_path"],result["inputs"].values())
            self.assertEqual((destination/"inputs/resolved_study.json").read_bytes(),study.read_bytes())
            selection=copy.deepcopy(native_contract)
            selection["aperture_comparison"]["frame"]="global_z"
            selected=root/"selected";selected.mkdir();(selected/"inputs").mkdir()
            (selected/"run_config.json").write_text(json.dumps(dict(inputs={},parameters={})))
            author=root/"selection.json";author.write_text(json.dumps(selection))
            with patch(MODULE+".freeze_code"):
                prepare_recorded_analysis(selected,source,author)
            derived=json.loads((selected/"inputs/resolved_study.json").read_text())
            self.assertEqual(derived["contract"]["aperture_comparison"]["frame"],"global_z")
            self.assertEqual((selected/"inputs/native_resolved_study.json").read_bytes(),study.read_bytes())
            self.assertEqual(derived["cases"],[case])
            selection["numerics"]["maximum_step_us"]*=2
            author.write_text(json.dumps(selection))
            with patch(MODULE+".freeze_code"),self.assertRaisesRegex(ValueError,"physical/numerical inputs"):
                prepare_recorded_analysis(selected,source,author)
            selection=copy.deepcopy(native_contract)
            selection["cases"][0]["source_run"]="different-native-source"
            author.write_text(json.dumps(selection))
            with patch(MODULE+".freeze_code"),self.assertRaisesRegex(ValueError,"physical/numerical inputs"):
                prepare_recorded_analysis(selected,source,author)
            selection=copy.deepcopy(native_contract)
            selection["limits"]["transient_run_directory_bytes"]+=1
            author.write_text(json.dumps(selection))
            with patch(MODULE+".freeze_code"),self.assertRaisesRegex(ValueError,"physical/numerical inputs"):
                prepare_recorded_analysis(selected,source,author)
            cohort.write_text("changed actual cohort\n")
            with patch(MODULE+".freeze_code"),self.assertRaises(AssertionError):
                prepare_recorded_analysis(destination,source)


class ReplayPackageTests(unittest.TestCase):
    def fixture(self, root):
        source=root/"producer";folder=source/"simion/case_01";folder.mkdir(parents=True)
        inputs=source/"inputs";inputs.mkdir()
        cohort=inputs/"source.csv";census=inputs/"census.csv"
        cohort.write_text("particle_id,instrument_time_us,mass_amu,charge_state,position_x_mm,position_y_mm,position_z_mm,velocity_x_m_s,velocity_y_m_s,velocity_z_m_s\n1,20,524,1,0,0,0,0,0,-40000\n")
        census.write_text("particle_id,transfer_status\n"+"".join(f"{i},{'transferred' if i==1 else 'not_transferred'}\n" for i in range(1,101)))
        state=dict(particle_id=1,mass_amu=524.,charge_state=1,t_us=20.,x_mm=0.,y_mm=0.,z_mm=10.,vx_mm_us=0.,vy_mm_us=0.,vz_mm_us=-40.)
        (folder/"source_states.json").write_text(json.dumps([state]))
        (folder/"geometry.json").write_text(json.dumps(dict(geometry_checks=dict(nominal_y_mm=0,grid_dimensions=[5,5,5]))))
        (folder/"case_config.lua").write_text("return {}\n")
        (folder/"local.fly2").write_text("particles { standard_beam { n=1 } }\n")
        (folder/"field.pa").write_bytes(b"immutable ordinary field")
        (folder/"field.pa-surf").write_bytes(b"immutable surface")
        projection=inputs/"native_sources/source_01/provider_voltage_projection.json"
        projection.parent.mkdir(parents=True);projection.write_text("{}")
        case=dict(case_id="B",source_run="IP-original",directory=str(folder),script=str(folder/"old.lua"),
                  source_csv=str(cohort),source_census_csv=str(census),field_path=str(folder/"field.pa"),
                  source_count=1,mother_count=100,delta_z_mm=10,exit_z_mm=10,distance_mm=15,source_epoch_us=20,
                  pitch_mm=[.1,.1,.1],maximum_step_us=.01,field_case_id="B-field")
        numerics=ContourContractFixture().contract()["numerics"]
        (inputs/"resolved_study.json").write_text(json.dumps(dict(role="resolved_ip_prism_contour_focus_study",cases=[case],numerics=numerics,
              contract=dict(schema_version=5, observation_planes=[dict(name="p1_exit",z_mm=-60)]))))
        (source/"summary.json").write_text(json.dumps(dict(status="success")))
        config=source/"run_config.json";config.write_text(json.dumps(dict(inputs={})))
        manifest=dict(project="multi_reflection_tof",status="success",run_config=file_record(config),inputs={},
                      outputs=[file_record(p) for p in source.rglob("*") if p.is_file() and p!=config])
        (source/"run_manifest.json").write_text(json.dumps(manifest))
        run=root/"delivery";(run/"inputs").mkdir(parents=True)
        (run/"run_config.json").write_text(json.dumps(dict(inputs={},parameters={})))
        author=dict(schema_version=1,role="ip_prism_local_replay_package",cases=[dict(source_run=str(source),case_id="B")],
                    frontend=dict(schema_version=2,role="ip_prism_trajectory_display",trajectory_image_control=0),
                    committed_new_bytes=100_000_000,scope="Private local GUI delivery; no Refine/Fly")
        contract=root/"replay.json";contract.write_text(json.dumps(author))
        return source,folder,run,contract,author

    def test_private_manifest_bound_fields_and_companions_preserve_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            source,folder,run,contract,author=self.fixture(Path(temporary))
            before={str(p):p.read_bytes() for p in source.rglob("*") if p.is_file()}
            with patch(MODULE+".freeze_code"):
                result=prepare(run,contract)
            case=result["cases"][0];private=Path(case["field_path"])
            self.assertEqual(result["role"],"resolved_ip_prism_local_replay_package")
            self.assertNotIn("limits",result)
            self.assertEqual(case["field_node_count"],125)
            self.assertEqual(private.read_bytes(),(folder/"field.pa").read_bytes())
            self.assertEqual(Path(str(private)+"-surf").read_bytes(),(folder/"field.pa-surf").read_bytes())
            self.assertNotEqual(private.stat().st_ino,(folder/"field.pa").stat().st_ino)
            self.assertEqual((private.parent.parent/"local.fly2").read_bytes(),(folder/"local.fly2").read_bytes())
            self.assertIn('trajectory_image_control', (private.parent.parent/"case_config.lua").read_text())
            self.assertEqual(before,{str(p):p.read_bytes() for p in source.rglob("*") if p.is_file()})
            self.assertFalse(result["fly_executed"]);self.assertFalse(result["refine_executed"])
            request=json.loads((run/"inputs/simion_dispatch_request.json").read_text())
            self.assertEqual(request["workload_topology_id"],"private_local_workbench_assembly_only")
            private.write_bytes(b"private mutable change")
            self.assertEqual((folder/"field.pa").read_bytes(),b"immutable ordinary field")

    def test_payload_tamper_and_unbound_surface_fail_closed(self):
        for mode in ("tamper","unbound"):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as temporary:
                source,folder,run,contract,_=self.fixture(Path(temporary))
                if mode=="tamper":
                    original=(folder/"field.pa").read_bytes()
                    (folder/"field.pa").write_bytes(b"X"+original[1:])
                else:
                    manifest=json.loads((source/"run_manifest.json").read_text())
                    manifest["outputs"]=[r for r in manifest["outputs"] if not r["path"].endswith("-surf")]
                    (source/"run_manifest.json").write_text(json.dumps(manifest))
                with patch(MODULE+".freeze_code"),self.assertRaises((ValueError,RuntimeError)):
                    prepare_replay_package(run,contract)

    def test_schema_and_measured_capacity_fail_before_payload_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            _,_,run,contract,author=self.fixture(Path(temporary))
            with self.assertRaises(ValueError):
                validate_replay_contract(dict(author,limits={}))
            old_display=dict(schema_version=1,role="ip_prism_local_frontend",trajectory_image_control=0)
            for key,value in (("frontend",{}),("frontend",old_display),("cases",author["cases"]*2),("committed_new_bytes",True)):
                invalid=dict(author,**{key:value})
                with self.subTest(key=key),self.assertRaises(ValueError):validate_replay_contract(invalid)
            author["committed_new_bytes"]=1;contract.write_text(json.dumps(author))
            with patch(MODULE+".freeze_code"),patch("msplatform.execution.cache_generation.materialize_direct_inventory") as copy_payload:
                with self.assertRaisesRegex(ValueError,"capacity commitment"):
                    prepare_replay_package(run,contract)
                copy_payload.assert_not_called()

    def test_multiple_successful_producers_are_selected_explicitly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            _,_,run,contract,author=self.fixture(root/"one")
            second,_,_,_,_=self.fixture(root/"two")
            study=second/"inputs/resolved_study.json"
            value=json.loads(study.read_text());value["cases"][0]["case_id"]="C";study.write_text(json.dumps(value))
            manifest=json.loads((second/"run_manifest.json").read_text())
            manifest["outputs"]=[file_record(Path(r["path"])) for r in manifest["outputs"]]
            (second/"run_manifest.json").write_text(json.dumps(manifest))
            author["cases"].append(dict(source_run=str(second),case_id="C"));contract.write_text(json.dumps(author))
            with patch(MODULE+".freeze_code"):
                result=prepare_replay_package(run,contract)
            self.assertEqual([c["case_id"] for c in result["cases"]],["B","C"])
            self.assertEqual(len({c["field_path"] for c in result["cases"]}),2)
            binding=json.loads((run/"inputs/replay_source_binding.json").read_text())
            self.assertEqual(len({c["source_run"] for c in binding["sources"]}),2)

    def _qualified_failed_fixture(self, root):
        source,folder,run,contract,author=self.fixture(root)
        study=source/"inputs/resolved_study.json";resolved=json.loads(study.read_text())
        resolved["cases"][0]["mass_u"]=524.
        study.write_text(json.dumps(resolved))
        fields=["event","particle_id","reason","t_us","x_mm","y_mm","z_mm","vx_mm_us","vy_mm_us","vz_mm_us","potential_v"]
        with (folder/"events.csv").open("w",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
            for event,reason,t,z in (("birth","release",20.,10.),("plane","p1_exit",21.75,-60.),("terminal","reached_exit",21.75,-60.)):
                writer.writerow(dict(event=event,particle_id=1,reason=reason,t_us=t,x_mm=0.,y_mm=0.,z_mm=z,
                                     vx_mm_us=0.,vy_mm_us=0.,vz_mm_us=-40.,potential_v=0.))
        (source/"results").mkdir();(source/"logs").mkdir()
        (source/"summary.json").write_text(json.dumps(dict(role="ip_prism_distance_study_summary",status="failed",stage="automatic_local_diagnostics")))
        (source/"results/simion_batch_resource_usage.json").write_text(json.dumps(dict(role="multipole_resource_usage",status="completed",failure_class=None,execution_wave=dict(process_count=1))))
        (source/"logs/fly_batch_0001.log").write_text("IP_PRISM_CASE=PASS B stage=fly\n")
        (source/"run_config.json").write_text(json.dumps(dict(project="multi_reflection_tof",run_id=source.name,inputs={})))
        self._reseal_failed_replay(source)
        return source,folder,run,contract,author

    def _reseal_failed_replay(self, source):
        config=source/"run_config.json"
        paths=[p for p in source.rglob("*") if p.is_file() and p.name not in {"run_manifest.json","run_config.json"}]
        manifest=dict(project="multi_reflection_tof",run_id=source.name,status="failed",run_config=file_record(config),
                      inputs={},outputs=[file_record(p) for p in paths])
        (source/"run_manifest.json").write_text(json.dumps(manifest))

    def test_completed_failed_native_replay_keeps_asset_owner_and_stage_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            source,folder,run,contract,_=self._qualified_failed_fixture(Path(temporary))
            before={str(p):p.read_bytes() for p in source.rglob("*") if p.is_file()}
            with patch(MODULE+".freeze_code"):
                result=prepare_replay_package(run,contract)
            binding=json.loads((run/"inputs/replay_source_binding.json").read_text())["sources"][0]
            self.assertEqual(binding["source_run"],str(source))
            self.assertEqual(binding["producer_status"],"failed")
            self.assertEqual(binding["stage_qualification"]["failed_stage"],"automatic_local_diagnostics")
            self.assertEqual(binding["stage_qualification"]["cohort_closure"][0]["mother_count"],100)
            self.assertEqual(Path(result["cases"][0]["field_path"]).read_bytes(),(folder/"field.pa").read_bytes())
            self.assertFalse(result["refine_executed"]);self.assertFalse(result["fly_executed"])
            self.assertEqual(before,{str(p):p.read_bytes() for p in source.rglob("*") if p.is_file()})

    def test_replay_reuses_native_qualification_and_rejects_incomplete_failed_stage(self):
        for fault in ("stage","marker","resource","closure","unbound"):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as temporary:
                source,folder,run,contract,_=self._qualified_failed_fixture(Path(temporary))
                if fault=="stage":
                    path=source/"summary.json";value=json.loads(path.read_text());value["stage"]="local_fixed_cohort_flight";path.write_text(json.dumps(value))
                elif fault=="marker":(source/"logs/fly_batch_0001.log").write_text("IP_PRISM_CASE=PASS missing stage=fly\n")
                elif fault=="resource":
                    path=source/"results/simion_batch_resource_usage.json";value=json.loads(path.read_text());value["failure_class"]="failed";path.write_text(json.dumps(value))
                elif fault=="closure":
                    path=folder/"events.csv";path.write_text("\n".join(path.read_text().splitlines()[:-1])+"\n")
                self._reseal_failed_replay(source)
                if fault=="unbound":
                    path=source/"run_manifest.json";value=json.loads(path.read_text());value["outputs"]=[r for r in value["outputs"] if r["path"]!=str(folder/"events.csv")];path.write_text(json.dumps(value))
                with patch(MODULE+".freeze_code"),patch("msplatform.execution.cache_generation.materialize_direct_inventory") as copy_payload:
                    with self.assertRaises((ValueError,AssertionError)):prepare_replay_package(run,contract)
                    copy_payload.assert_not_called()

    def test_failed_producer_is_not_a_gui_delivery_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            source,_,run,contract,_=self.fixture(Path(temporary))
            path=source/"run_manifest.json";manifest=json.loads(path.read_text());manifest["status"]="failed";path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                prepare_replay_package(run,contract)

    def test_assembly_receipt_requires_preserved_companions_and_vacuum_census(self):
        with tempfile.TemporaryDirectory() as temporary:
            _,_,run,contract,_=self.fixture(Path(temporary))
            with patch(MODULE+".freeze_code"):
                resolved=prepare_replay_package(run,contract)
            folder=Path(resolved["cases"][0]["directory"])
            (folder/"local.iob").write_bytes(b"vendor assembly test placeholder")
            (folder/"source_occupancy.csv").write_text("particle_id,electrode\n1,0\n")
            (folder/"axis_field.csv").write_text("z_mm,potential_v\n0,0\n")
            result=analyze_replay_package(run)
            self.assertEqual(result["default_replay_verification"],"pending")
            (folder/"source_occupancy.csv").write_text("particle_id,electrode\n1,1\n")
            with self.assertRaisesRegex(ValueError,"occupancy"):
                analyze_replay_package(run)
            (folder/"local.fly2").write_text("overwritten vendor stub")
            with self.assertRaises(AssertionError):
                analyze_replay_package(run)


if __name__=="__main__":
    unittest.main()
