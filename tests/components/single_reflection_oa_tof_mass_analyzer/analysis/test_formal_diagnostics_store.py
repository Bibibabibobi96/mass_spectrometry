from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.adapters.simion.native_completion import retention_api
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.execution.context import ExecutionContext
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.workflows.oa_recorded_release_diagnostics import (
    _run_python, _run_simion, run_cross_solver_diagnostics,
)

PROJECT = "single_reflection_oa_tof_mass_analyzer"
ROOT = Path(__file__).resolve().parents[4]
SCIENCE = ROOT / "src/msplatform/components/single_reflection_oa_tof"


class FormalDiagnosticsStoreTests(unittest.TestCase):
    def make_fixture(self, root: Path):
        project = root / "component"
        formal = project / "formal"
        for relative in ("comsol", "simion", "results"):
            (formal / relative).mkdir(parents=True)
        payloads = {
            "model": formal / "comsol/model.mph",
            "iob": formal / "simion/model.iob",
            "comsol_csv": formal / "results/comsol.csv",
            "simion_csv": formal / "results/simion.csv",
        }
        for name, path in payloads.items():
            path.write_bytes(("inert formal " + name).encode())
        # Actual recorded-row fixtures now exercise the real paired producer.
        for name in ("comsol_csv", "simion_csv"):
            payloads[name].write_text("Ion,TofUs,X0Mm,Y0Mm,Z0Mm,EnergyEv\n"
                "18,5.0,0,0,0,5\n52,5.01,0,0,1,5\n97,5.02,0,0,-1,5\n", encoding="utf-8")
        records = {name: {"path": str(path.relative_to(formal)).replace(os.sep, "/"),
                          "bytes": path.stat().st_size, "sha256": sha256(path)}
                   for name, path in payloads.items()}
        (formal / "asset_manifest.json").write_text(json.dumps({"schema_version": 1,
            "role": "formal_asset_manifest", "project": PROJECT, "release_id": "fixture-release",
            "assets": records}), encoding="utf-8")
        run_id = "20260729_112246__sim__cross__fixture"
        source = project / "runs" / run_id
        (source / "logs").mkdir(parents=True)
        trace = source / "logs/simion_stdout.log"
        lines = []
        for pid in (18, 52, 97):
            for time, z in ((1, 10), (2, 100), (3, 200), (4, 100)):
                lines.append(f"TRACE: {pid},{time},0,0,{z},0,0,1,3,fly")
            lines.append(f"TRACE: detector_crossing ion={pid} t=5 x=0 y=0 z=0 r=0 zmax=200")
        trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
        (source / "inputs").mkdir()
        config = source / "run_config.json"
        config.write_text(json.dumps({"schema_version": 2, "run_id": run_id, "project": PROJECT,
            "mode": "formal", "inputs": {}, "artifact_retention": {"policy_version": 1,
            "class": "compact", "reason": None}}), encoding="utf-8")
        publish_run_manifest(config, "success", output_paths=[trace], retention_api=retention_api)
        resolved = json.loads((SCIENCE / "config/resolved_geometry.json").read_text())
        validation = {"run_id": run_id,
            "comsol": {"formal_mph_artifact_relative_path": "formal/comsol/model.mph",
                "formal_mph_sha256": records["model"]["sha256"],
                "particle_csv_artifact_relative_path": "formal/results/comsol.csv",
                "particle_csv_sha256": records["comsol_csv"]["sha256"]},
            "simion": {"iob_artifact_relative_path": "formal/simion/model.iob",
                "iob_sha256": records["iob"]["sha256"],
                "particle_csv_artifact_relative_path": "formal/results/simion.csv",
                "particle_csv_sha256": records["simion_csv"]["sha256"]}}
        science = root / "science"
        (science / "config").mkdir(parents=True)
        (science / "config/resolved_geometry.json").write_text(json.dumps(resolved), encoding="utf-8")
        (science / "config/formal_validation.json").write_text(json.dumps(validation), encoding="utf-8")
        limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 100_000_000,
            "process_tree_working_set_bytes": 2_000_000_000,
            "minimum_system_available_memory_bytes": 100_000_000,
            "compact_final_retained_bytes": 80_000_000, "automatic_retry_count": 0}
        policy = root / "stage.json"
        policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
            "stages": {"recorded_release_cross_solver_diagnostics": {"limits": limits,
                "artifact_retention": {"policy_version": 1, "class": "solver_review",
                                       "reason": "inert saved-asset fixture"}}}}), encoding="utf-8")
        context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh") or sys.executable),
            tools={"comsol_launcher": Path(sys.executable), "matlab_root": Path(sys.executable).parent},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        return project, science, context

    def test_formal_asset_tamper_is_rejected_before_native_execution(self):
        with tempfile.TemporaryDirectory(prefix="oa-formal-tamper-") as temporary:
            root = Path(temporary)
            project, science, context = self.make_fixture(root)
            (project / "formal/comsol/model.mph").write_bytes(b"changed")
            store = ArtifactStore(root / "store", high_water_bytes=500_000_000,
                                  low_water_bytes=400_000_000, safety_bytes=0)
            with mock.patch.object(RunSession, "run_process") as native, \
                    self.assertRaisesRegex(ValueError, "byte count|identity differs"):
                run_cross_solver_diagnostics(context, artifact_store=store,
                    artifact_project_root=project, science_root=science,
                    run_id="20261129_120100__analysis__cross__tamper",
                    simion_executable=Path(sys.executable), committed_new_bytes=100_000_000)
            native.assert_not_called()

    def test_native_report_declared_before_failed_export(self):
        with tempfile.TemporaryDirectory(prefix="oa-export-failure-") as temporary:
            root = Path(temporary)
            script, iob, report = (root / name for name in ("export.lua", "model.iob", "report.txt"))
            script.write_text("inert fixture", encoding="utf-8")
            iob.write_text("inert fixture", encoding="utf-8")
            session = mock.Mock(simion_executable=sys.executable)
            failure = RuntimeError("actual native child failure")

            def fail(*args, **kwargs):
                session.declare_file.assert_called_once_with(report, "required_evidence")
                report.write_text("STATUS=FAIL\n", encoding="utf-8")
                raise failure

            session.run_process.side_effect = fail
            with self.assertRaises(RuntimeError) as raised:
                _run_simion(session, operation="simion_vector_export", script=script,
                    environment={"OATOF_FORMAL_IOB_PATH": str(iob)},
                    output=root / "samples.csv", report=report, limits={})
            self.assertIs(raised.exception, failure)
            self.assertEqual(report.read_text(), "STATUS=FAIL\n")

    def test_partial_analysis_outputs_declared_without_masking_child_failure(self):
        with tempfile.TemporaryDirectory(prefix="oa-analysis-failure-") as temporary:
            root = Path(temporary)
            output = root / "analysis"
            source = root / "source.csv"
            source.write_text("native sample evidence", encoding="utf-8")
            session = mock.Mock(file_roles={})
            failure = RuntimeError("actual analysis child failure")
            partial = output / "partial_metrics.json"

            def fail(*args, **kwargs):
                output.mkdir()
                partial.write_text('{"status":"incomplete"}', encoding="utf-8")
                raise failure

            session.run_process.side_effect = fail
            with self.assertRaises(RuntimeError) as raised:
                _run_python(session, "vector_analysis", "msplatform.compute.vector_field_samples",
                    [], {}, [source], output=output)
            self.assertIs(raised.exception, failure)
            session.declare_file.assert_called_once_with(partial, "required_evidence")
            self.assertEqual(source.read_text(), "native sample evidence")
            self.assertIn("incomplete", partial.read_text())

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_saved_asset_exports_comparisons_and_store_publication(self):
        with tempfile.TemporaryDirectory(prefix="oa-formal-store-") as temporary:
            root = Path(temporary)
            project, science, context = self.make_fixture(root)
            store = ArtifactStore(root / "store", high_water_bytes=500_000_000,
                                  low_water_bytes=400_000_000, safety_bytes=0)
            before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
            original = RunSession.run_process
            native_script = r'''import json,sys
from pathlib import Path
r=Path(sys.argv[1]); operation=sys.argv[2]; contract=json.loads(Path(sys.argv[3]).read_text())
d=r/'results'; l=r/'logs'; d.mkdir(exist_ok=True); l.mkdir(exist_ok=True)
if operation.startswith('comsol_'):
 if operation == 'comsol_axis_export':
  g=contract['geometry_mm']; s=contract['particle_source']; zf=g['L_flight']
  rows=[('accelerator_source',1,0,s['center_z_mm']),('accelerator_full',1,0,g['accelerator_repeller_z']+0.3),('reflectron',1,0,zf+0.5)]
  (d/'comsol_axis_field.csv').write_text('region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'+''.join(f'{a},{b},0,0,{z},1,10\n' for a,b,_,z in rows))
 elif operation == 'comsol_trajectory_export':
  (d/'comsol_selected_trajectories.csv').write_text('particle_id,time_us,x_mm,y_mm,z_mm\n'+''.join(f'{i},{t},0,0,{z}\n' for i in (18,52,97) for t,z in ((0,0),(1,10),(2,100),(3,200),(4,100),(5,0))))
 else:
  source=d/'simion_accelerator_vector_field.csv'
  (d/'comsol_accelerator_vector_field.csv').write_bytes(source.read_bytes())
 (l/(operation+'.bootstrap.log')).write_text('STATUS=PASS\n')
 (l/(operation+'.launcher.json')).write_text('{}')
elif operation == 'simion_axis_export':
 source=d/'comsol_axis_field.csv'
 lines=source.read_text().splitlines(); rows=[line.split(',') for line in lines[1:]]
 (d/'simion_axis_field.csv').write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n'+''.join(','.join(row[:5]+[row[6]])+'\n' for row in rows))
 (l/'simion_axis_field.txt').write_text('STATUS=PASS\n')
else:
 (d/'simion_accelerator_vector_field.csv').write_text('particle_id,time_us,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n'+''.join(f'{i},1,0,0,10,1,2,3\n' for i in (18,52,97)))
 (l/'simion_accelerator_vector_field.txt').write_text('STATUS=PASS\n')
'''
            def transport(session, operation, **kwargs):
                if operation in {"particle_pairing", "axis_analysis", "vector_analysis", "trajectory_analysis"}:
                    return original(session, operation, **kwargs)
                return original(session, operation, executable=Path(sys.executable),
                    arguments=["-c", native_script, str(session.run_dir), operation,
                               str(session.input_dir / "resolved_geometry.json")],
                    role="GATE", stage="inert_saved_asset", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport), \
                    mock.patch("msplatform.workflows.oa_recorded_release_diagnostics.require_launcher_completion"):
                result = run_cross_solver_diagnostics(context, artifact_store=store,
                    artifact_project_root=project, science_root=science,
                    run_id="20261129_120000__analysis__cross__fixture",
                    simion_executable=Path(sys.executable), committed_new_bytes=100_000_000)
            run = Path(result["run_directory"])
            summary = load_json(run / "summary.json")
            self.assertEqual(summary["particle_ids"], [18, 52, 97])
            self.assertFalse(summary["solver_rerun"])
            self.assertFalse(summary["recorded_release_modified"])
            pairing = run / "results/particle_pairing"
            paired = load_json(pairing / "comparison_metrics.json")["source_mapping_product"]
            from msplatform.results.paired_source_mapping import read_paired_source_mapping
            self.assertEqual(read_paired_source_mapping(pairing, paired)["particle_id"].to_pylist(), [18, 52, 97])
            self.assertFalse((pairing / "source_mapping_particles.csv").exists())
            self.assertEqual(load_json(run / "results/axis_field/axis_field_metrics.json")["status"], "PASS")
            self.assertEqual(load_json(run / "results/accelerator_vector_field/accelerator_vector_field_metrics.json")["sample_points"], 3)
            self.assertEqual(load_json(run / "results/selected_trajectories/trajectory_metrics.json")["status"], "PASS")
            self.assertEqual(store.asset_status(result["store_stage_asset_id"])["state"], "ready")
            self.assertEqual(store.run_status(result["store_run_id"])["execution_status"], "succeeded")
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            manifest = load_json(run / "run_manifest.json")
            self.assertEqual(manifest["mode"], "recorded_release_cross_solver_diagnostics")
            self.assertIn("recorded_release_simion_runtime_receipt", manifest["inputs"])


if __name__ == "__main__":
    unittest.main()
