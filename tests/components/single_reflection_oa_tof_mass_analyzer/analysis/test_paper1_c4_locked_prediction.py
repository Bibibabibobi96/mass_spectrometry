from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from msplatform.applications.oa_recorded_locked_prediction import compare_recorded_locked_prediction
from msplatform.applications.oa_recorded_c3 import compare_recorded_c3_sources
from msplatform.io.manifest_records import file_record
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis import test_paper1_c3_j3_real_field_analysis as c3_fixture
from msplatform.components.single_reflection_oa_tof.source_cohorts import (
    assign_detector_blind_cohorts,
)


class Paper1C4LockedPredictionTest(unittest.TestCase):
    def _locked_ids(self, salt: str) -> list[int]:
        return [item.particle_id for item in assign_detector_blind_cohorts(range(1, 200), salt=salt) if item.role == "locked_test"][:12]

    def _run(self, root: Path, name: str, identifiers: list[int], fwhm: float, transmission: float) -> Path:
        path = root / name
        path.mkdir()
        summary = {
            "schema_version":3,"role":"rf_oatof_simion_single_flight_summary",
            "resolution_time_basis":"detector_time_minus_pulse_effective_time",
            "status": "success", "launched_particle_count": len(identifiers), "pulse_effective_time_us": 10.0,
            "census": {"detector_crossing": len(identifiers)},
            "source_population": {"candidate_population_count": 80, "complete_pulse_eligible_population_simulated": True},
            "observed_cohort_authority": {"source_release": {"count": len(identifiers), "ordered_particle_ids": identifiers}},
            "pulse_effective_peak": {"direct_fwhm_mass_Da": fwhm, "mass_resolution": 100.0 / fwhm, "tail_fraction_outside_3sigma": 0.01, "significant_kde_modes": 1},
            "full_pulse_eligible_bootstrap": {"resolution_p2p5": 10.0, "resolution_p97p5": 20.0},
            "transmission": {"detector_fraction_of_candidate_population": transmission},
        }
        (path / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        project="rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer"
        mode="rf_to_oatof_simion_single_flight"
        config=dict(project=project,mode=mode,run_id=path.name)
        (path/"run_config.json").write_text(json.dumps(config),encoding="utf-8")
        manifest=dict(schema_version=2,role="simulation_run_manifest",status="success",**config,
            run_config=file_record(path/"run_config.json"),inputs={},outputs=[file_record(path/"summary.json")])
        (path/"run_manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
        return path

    def _case(self, root: Path, salt: str, runs: dict[str, Path]) -> Path:
        path = root / "case.json"
        path.write_text(json.dumps({"schema_version":2,"role":"oa_tof_locked_prediction_case","case_id": "test", "source_condition_id": "S1", "architecture": "three_zone", "cohort_salt": salt, "mother_cohort_count": 80, "minimum_detector_count": 10, "prediction_score": {"improve": 1.0, "zero": 2.0, "worsen": 3.0}, "runs": {name: run.name for name, run in runs.items()}}), encoding="utf-8")
        return path

    def _c3(self, root):
        fixture=c3_fixture.Paper1C3J3RealFieldAnalysisTest()
        runs={scale:fixture._run(root,scale,{1:100.-2.*scale,2:120.-4.*scale}) for scale in (-2.,-1.,0.,1.,2.)}
        report=compare_recorded_c3_sources(flight_manifests={scale:file_record(run/"run_manifest.json") for scale,run in runs.items()},
            bootstrap_replicates=20,axis_reference_derivative_ns_per_h=-3.)
        path=root/"c3.json"
        path.write_text(json.dumps(report),encoding="utf-8")
        return path

    def compare(self, c3, case, runs):
        return compare_recorded_locked_prediction(c3_report=file_record(c3),case=file_record(case),
            flight_manifests={key:file_record(run/"run_manifest.json") for key,run in runs.items()})

    def test_requires_c3_pass_before_detector_results_are_opened(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            c3, case = root / "c3.json", root / "case.json"
            c3.write_text(json.dumps({"stage_id": "C3_J3", "conclusion": "INCONCLUSIVE_REVISE"}), encoding="utf-8")
            case.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "PASS_CONTINUE"):
                self.compare(c3,case,{})

    def test_accepts_frozen_locked_prediction_without_a_transmission_trade(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, salt = Path(directory), "c4-test"
            ids = self._locked_ids(salt)
            runs = {"improve": self._run(root, "improve", ids, 0.01, 0.20), "zero": self._run(root, "zero", ids, 0.02, 0.20), "worsen": self._run(root, "worsen", ids, 0.03, 0.19)}
            c3 = self._c3(root)
            result = self.compare(c3,self._case(root,salt,runs),runs)
        self.assertEqual(result["conclusion"], "PASS_CONTINUE")
        self.assertEqual(result["metrics"]["observed_fwhm_order"], ["improve", "zero", "worsen"])

    def test_rejects_an_apparent_improvement_bought_by_transmission_loss(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root, salt = Path(directory), "c4-test"
            ids = self._locked_ids(salt)
            runs = {"improve": self._run(root, "improve", ids, 0.01, 0.19), "zero": self._run(root, "zero", ids, 0.02, 0.20), "worsen": self._run(root, "worsen", ids, 0.03, 0.20)}
            c3 = self._c3(root)
            result = self.compare(c3,self._case(root,salt,runs),runs)
        self.assertEqual(result["conclusion"], "INCONCLUSIVE_REVISE")
        self.assertIn("improvement_not_bought_by_mother_transmission_loss", result["failures"])

    def test_strict_source_and_current_report_admission(self):
        for arm in ("c3_digest", "unbound_archive", "wrong_report_version", "changed_c3_selection", "changed_c3_source", "case_digest", "case_version", "run_id", "flight_digest", "failed_flight", "wrong_mode", "summary_clock"):
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);salt="c4-test";ids=self._locked_ids(salt)
                runs={key:self._run(root,key,ids,.01+.01*index,.20) for index,key in enumerate(("improve","zero","worsen"))}
                c3=self._c3(root);case=self._case(root,salt,runs)
                c3_record=file_record(c3);case_record=file_record(case)
                manifests={key:file_record(run/"run_manifest.json") for key,run in runs.items()}
                if arm=="c3_digest":
                    c3.write_text("{}",encoding="utf-8")
                elif arm in ("unbound_archive","wrong_report_version","changed_c3_selection"):
                    document=json.loads(c3.read_text(encoding="utf-8"))
                    if arm=="unbound_archive":document={"schema_version":1,"role":"oatof_paper1_stage_report","stage_id":"C3_J3","conclusion":"PASS_CONTINUE"}
                    elif arm=="wrong_report_version":document["schema_version"]=3
                    else:document["inputs"]["axis_reference_derivative_ns_per_h"]=-2.
                    c3.write_text(json.dumps(document),encoding="utf-8");c3_record=file_record(c3)
                elif arm=="changed_c3_source":
                    record=json.loads(c3.read_text(encoding="utf-8"))["sources"]["+0h"]
                    Path(record["path"]).write_text("{}",encoding="utf-8")
                elif arm in ("case_digest","case_version","run_id"):
                    document=json.loads(case.read_text(encoding="utf-8"))
                    if arm=="case_version":document["schema_version"]=1
                    elif arm=="run_id":document["runs"]["improve"]="another-run"
                    else:document["case_id"]="changed"
                    case.write_text(json.dumps(document),encoding="utf-8")
                    if arm!="case_digest":case_record=file_record(case)
                elif arm in ("flight_digest","failed_flight","wrong_mode"):
                    path=runs["improve"]/"run_manifest.json";document=json.loads(path.read_text(encoding="utf-8"))
                    if arm=="failed_flight":document["status"]="failed"
                    elif arm=="wrong_mode":document["mode"]="another-mode"
                    else:document["extra"]="changed"
                    path.write_text(json.dumps(document),encoding="utf-8")
                    if arm!="flight_digest":manifests["improve"]=file_record(path)
                else:
                    path=runs["improve"]/"summary.json";document=json.loads(path.read_text(encoding="utf-8"));document["resolution_time_basis"]="unknown"
                    path.write_text(json.dumps(document),encoding="utf-8")
                    manifest_path=runs["improve"]/"run_manifest.json";manifest=json.loads(manifest_path.read_text(encoding="utf-8"));manifest["outputs"]=[file_record(path)]
                    manifest_path.write_text(json.dumps(manifest),encoding="utf-8");manifests["improve"]=file_record(manifest_path)
                before={path:path.read_bytes() for path in root.rglob("*") if path.is_file()}
                with self.assertRaises((ValueError,RuntimeError)):
                    compare_recorded_locked_prediction(c3_report=c3_record,case=case_record,flight_manifests=manifests)
                self.assertEqual(before,{path:path.read_bytes() for path in root.rglob("*") if path.is_file()})

    def test_cohort_denominator_and_locked_identity_remain_strict(self):
        for arm in ("denominator", "not_complete", "not_locked", "count"):
            with self.subTest(arm=arm):
                from msplatform.components.single_reflection_oa_tof.locked_prediction import locked_run_metrics
                with tempfile.TemporaryDirectory() as directory:
                    root=Path(directory);ids=self._locked_ids("c4-test")
                    run=self._run(root,"improve",ids,.01,.20)
                    summary=json.loads((run/"summary.json").read_text(encoding="utf-8"))
                    if arm=="denominator":summary["source_population"]["candidate_population_count"]=79
                    elif arm=="not_complete":summary["source_population"]["complete_pulse_eligible_population_simulated"]=False
                    elif arm=="not_locked":summary["observed_cohort_authority"]["source_release"]["ordered_particle_ids"]=[1]*len(ids)
                    else:summary["observed_cohort_authority"]["source_release"]["count"]-=1
                    with self.assertRaises(ValueError):locked_run_metrics(summary,cohort_salt="c4-test",expected_mother_count=80)

    def test_original_locked_prediction_gates_remain_inconclusive(self):
        import copy
        from msplatform.components.single_reflection_oa_tof.locked_prediction import compare_locked_prediction
        case={"case_id":"locked","source_condition_id":"S1","architecture":"three_zone",
            "minimum_detector_count":10,"prediction_score":{"improve":1.,"zero":2.,"worsen":3.}}
        observations={key:{"source_release_ids":[1,2],"pulse_effective_time_us":10.,"census":{"detector_crossing":12},
            "fwhm_mass_da":.01+.01*index,"detector_fraction_of_mother":.20} for index,key in enumerate(("improve","zero","worsen"))}
        for gate in ("same_locked_source_ids","same_effective_pulse","minimum_detector_count","predicted_fwhm_order"):
            with self.subTest(gate=gate):
                values=copy.deepcopy(observations)
                if gate=="same_locked_source_ids":values["improve"]["source_release_ids"].reverse()
                elif gate=="same_effective_pulse":values["improve"]["pulse_effective_time_us"]=11.
                elif gate=="minimum_detector_count":values["improve"]["census"]["detector_crossing"]=9
                else:values["improve"]["fwhm_mass_da"]=.04
                result=compare_locked_prediction(case,values)
                self.assertEqual(result["conclusion"],"INCONCLUSIVE_REVISE")
                self.assertEqual(result["failures"],[gate])

    def test_public_cli_outside_checkout_and_source_containment(self):
        import os
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);sources=root/"sources";sources.mkdir();declarations=root/"declarations";declarations.mkdir()
            c3_root=root/"c3_sources";c3_root.mkdir();c3=self._c3(c3_root)
            moved=declarations/"c3_report.json";moved.write_bytes(c3.read_bytes());c3.unlink();c3=moved
            ids=self._locked_ids("c4-test")
            runs={key:self._run(sources,key,ids,.01+.01*index,.20) for index,key in enumerate(("improve","zero","worsen"))}
            case=self._case(declarations,"c4-test",runs)
            output=root/"reports"/"c4.json";outside=root/"outside";outside.mkdir()
            repo=Path(__file__).resolve().parents[4]
            environment=dict(os.environ,PYTHONPATH=str(repo/"src"))
            command=[sys.executable,"-m","msplatform.cli","oa-recorded-locked-prediction","--c3-report",str(c3),"--case",str(case)]
            for key,run in runs.items():command.extend(("--flight-manifest",key+"="+str(run/"run_manifest.json")))
            before={path:path.read_bytes() for base in (sources,declarations,c3_root) for path in base.rglob("*") if path.is_file()}
            result=subprocess.run([*command,"--output",str(output)],cwd=outside,env=environment,text=True,timeout=30, capture_output=True,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("OA_RECORDED_LOCKED_PREDICTION_REPORT=",result.stdout)
            report=json.loads(output.read_text(encoding="utf-8"));self.assertEqual(report["conclusion"],"PASS_CONTINUE")
            self.assertEqual(report["role"],"oa_tof_recorded_locked_prediction_comparison")
            self.assertEqual(set(report["c3_sources"]["flight"]),{"-2h","-1h","+0h","+1h","+2h"})
            protected=[declarations/"new.json",runs["improve"]/"new.json",c3_root/"0p0"/"new.json"]
            for path in protected:
                with self.subTest(path=path):
                    result=subprocess.run([*command,"--output",str(path)],cwd=outside,env=environment,text=True,timeout=30, capture_output=True,check=False)
                    self.assertNotEqual(result.returncode,0);self.assertFalse(path.exists())
            retired=subprocess.run([sys.executable,"-m","msplatform.workflows.oa_tof_design.paper1_c4_locked_prediction","--help"],cwd=outside,env=environment,text=True,timeout=15, capture_output=True,check=False)
            self.assertNotEqual(retired.returncode,0)
            self.assertEqual(before,{path:path.read_bytes() for base in (sources,declarations,c3_root) for path in base.rglob("*") if path.is_file()})


if __name__ == "__main__":
    unittest.main()
