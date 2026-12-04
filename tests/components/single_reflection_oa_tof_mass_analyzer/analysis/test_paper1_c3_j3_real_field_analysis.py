from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from msplatform.applications.oa_recorded_c3 import compare_recorded_c3_sources
from msplatform.assembly.models.oa_tof.paired_control_derivative import C3_EVENTS as EVENTS
from msplatform.io.manifest_records import file_record
import subprocess
import sys


class Paper1C3J3RealFieldAnalysisTest(unittest.TestCase):
    def _seal(self,run):
        project='rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer'
        mode='rf_to_oatof_simion_single_flight'
        path=run/'run_config.json'
        config=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        config.update(schema_version=2,project=project,mode=mode,run_id=run.name,
            inputs={'three_zone_t5_candidate':'inputs/three_zone_t5_candidate_resolved.json'})
        path.write_text(json.dumps(config),encoding='utf-8')
        outputs=[run/'summary.json',*[p for p in (run/'results').iterdir() if p.is_file()]]
        manifest=dict(schema_version=2,role='simulation_run_manifest',status='success',project=project,mode=mode,
            run_id=run.name,run_config=file_record(path),inputs={'three_zone_t5_candidate':file_record(run/'inputs/three_zone_t5_candidate_resolved.json')},
            outputs=[file_record(p) for p in outputs])
        (run/'run_manifest.json').write_text(json.dumps(manifest),encoding='utf-8')

    def compare(self,*,runs,**kwargs):
        return compare_recorded_c3_sources(flight_manifests={scale:file_record(path/'run_manifest.json') for scale,path in runs.items()},**kwargs)

    def axis_reference(self,*,runs,axis_field_runs,dt_us_values):
        return compare_recorded_c3_sources(flight_manifests={scale:file_record(path/'run_manifest.json') for scale,path in runs.items()},
            axis_manifests={scale:file_record(path/'run_manifest.json') for scale,path in axis_field_runs.items()},
            dt_us_values=dt_us_values,bootstrap_replicates=20)['axis_reference']

    def _run(self, root: Path, scale: float, detector_ns: dict[int, float]) -> Path:
        run = root / str(scale).replace("-", "m").replace(".", "p")
        (run / "inputs").mkdir(parents=True)
        (run / "results").mkdir()
        (run / "summary.json").write_text(json.dumps({
            "schema_version":3,"role":"rf_oatof_simion_single_flight_summary",
            "resolution_time_basis":"detector_time_minus_pulse_effective_time",
            "status": "success", "pulse_effective_time_us": 10.0,
            "census": {event: len(detector_ns) for event in EVENTS},
        }), encoding="utf-8")
        (run / "run_manifest.json").write_text(json.dumps({"status": "success"}), encoding="utf-8")
        (run / "inputs" / "three_zone_t5_candidate_resolved.json").write_text(json.dumps({
            "schema_version":1,"role":"oatof_three_zone_simion_candidate_resolved",
            "qualification":"CANDIDATE_ONLY","compiler_mode":"C3_J3_EXACT_LOCAL_DIRECTION_V1",
            "c3_j3_evidence": {"scale_h": scale},
            "source_identity": {"frozen_source": {"mass_to_charge_th": 1.0, "charge_sign": 1}},
        }), encoding="utf-8")
        with (run / "results" / "single_flight_particle_checkpoints.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=("particle_id", "event", "instrument_time_us", "z_mm", "vz_mm_per_us"))
            writer.writeheader()
            for event in EVENTS:
                for particle_id, detector_time in detector_ns.items():
                    event_time = 10.0 if event == "pre_pulse_state" else 10.0 + detector_time / 1000.0
                    writer.writerow({
                        "particle_id": particle_id, "event": event,
                        "instrument_time_us": event_time,
                        "z_mm": 10.0 if event == "local_accelerator_exit" else 0.0,
                        "vz_mm_per_us": 0.0,
                    })
        self._seal(run)
        return run

    def _axis_export(self, root: Path, scale: float, real_run: Path) -> Path:
        run = root / ("field_" + str(scale).replace("-", "m").replace(".", "p"))
        (run / "inputs").mkdir(parents=True)
        (run / "results").mkdir()
        (run / "summary.json").write_text(json.dumps({
            "schema_version":1,"role":"rf_oatof_simion_single_flight_summary",
            "status": "success", "execution_mode": "program_axis_field_export",
        }), encoding="utf-8")
        (run / "run_manifest.json").write_text(json.dumps({"status": "success"}), encoding="utf-8")
        (run / "run_config.json").write_text(json.dumps({
            "parameters": {"pulse_time_us": 10.0},
        }), encoding="utf-8")
        (run / "inputs" / "three_zone_t5_candidate_resolved.json").write_bytes(
            (real_run / "inputs" / "three_zone_t5_candidate_resolved.json").read_bytes()
        )
        with (run / "results" / "total_axis_field.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=("z_mm", "Ez_V_per_mm"))
            writer.writeheader()
            writer.writerows({"z_mm": z, "Ez_V_per_mm": 1000.0 + 50.0 * scale} for z in range(11))
        self._seal(run)
        return run

    def test_reports_incomplete_without_independent_axis_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs = {
                scale: self._run(root, scale, {1: 100.0 - 2.0 * scale, 2: 120.0 - 4.0 * scale})
                for scale in (-2.0, -1.0, 0.0, 1.0, 2.0)
            }
            result = self.compare(runs=runs, bootstrap_replicates=20)
        self.assertEqual(result["conclusion"], "INCONCLUSIVE_REVISE")
        self.assertTrue(result["metrics"]["gates"]["paired_step_platform_le_5_percent"])
        self.assertIn("independent_axis_reference_supplied", result["failures"])

    def test_passes_when_axis_reference_agrees(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs = {
                scale: self._run(root, scale, {1: 100.0 - 2.0 * scale, 2: 120.0 - 4.0 * scale})
                for scale in (-2.0, -1.0, 0.0, 1.0, 2.0)
            }
            result = self.compare(
                runs=runs, axis_reference_derivative_ns_per_h=-3.0, bootstrap_replicates=20,
            )
        self.assertEqual(result["conclusion"], "PASS_CONTINUE")

    def test_rejects_event_topology_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs = {
                scale: self._run(root, scale, {1: 100.0 - 2.0 * scale, 2: 120.0 - 4.0 * scale})
                for scale in (-2.0, -1.0, 0.0, 1.0, 2.0)
            }
            checkpoints = runs[1.0] / "results" / "single_flight_particle_checkpoints.csv"
            with checkpoints.open(encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            with checkpoints.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(row for row in rows if not (row["event"] == "reflectron_midgrid_forward" and row["particle_id"] == "2"))
            self._seal(runs[1.0])
            result = self.compare(
                runs=runs, axis_reference_derivative_ns_per_h=-3.0, bootstrap_replicates=20,
            )
        self.assertEqual(result["conclusion"], "INCONCLUSIVE_REVISE")
        self.assertIn("event_topology_stable", result["failures"])

    def test_builds_axis_reference_only_from_matching_governed_exports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs = {
                scale: self._run(root, scale, {1: 100.0, 2: 120.0})
                for scale in (-2.0, -1.0, 0.0, 1.0, 2.0)
            }
            exports = {
                scale: self._axis_export(root, scale, runs[scale])
                for scale in runs
            }
            result = self.axis_reference(
                runs=runs, axis_field_runs=exports,
                dt_us_values=(1.0e-4, 5.0e-5),
            )
        self.assertTrue(result["dt_converged_le_1_percent"])
        self.assertNotEqual(result["axis_reference_derivative_ns_per_h"], 0.0)

    def test_bad_published_sources_fail_closed_without_writing(self):
        for arm in ('manifest_digest','checkpoint_digest','missing_output','failed','wrong_mode','current_design','wrong_scale','journal','declared_alias'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                runs={scale:self._run(root,scale,{1:100.0-2*scale,2:120.0-4*scale}) for scale in (-2.,-1.,0.,1.,2.)}
                run=runs[0.0];manifest_path=run/'run_manifest.json'
                if arm=='checkpoint_digest':(run/'results/single_flight_particle_checkpoints.csv').write_text('changed bytes',encoding='utf-8')
                elif arm in ('current_design','wrong_scale'):
                    path=run/'inputs/three_zone_t5_candidate_resolved.json';d=json.loads(path.read_text(encoding='utf-8'))
                    if arm=='current_design':d.update(schema_version=2,role='oa_tof_three_zone_resolved_design')
                    else:d['c3_j3_evidence']['scale_h']=1.0
                    path.write_text(json.dumps(d),encoding='utf-8');self._seal(run)
                elif arm=='journal':(run/'.run_terminal_publication.json').write_text('{}',encoding='utf-8')
                elif arm=='declared_alias':
                    config_path=run/'run_config.json';config=json.loads(config_path.read_text(encoding='utf-8'))
                    config['inputs']['three_zone_t5_candidate']=r'C:\tmp\ms\run_0fa07075d83e4f21bc68194999c0fed9\inputs\three_zone_t5_candidate_resolved.json'
                    config_path.write_text(json.dumps(config),encoding='utf-8')
                    d=json.loads(manifest_path.read_text(encoding='utf-8'));d['run_config']=file_record(config_path)
                    manifest_path.write_text(json.dumps(d),encoding='utf-8')
                elif arm!='manifest_digest':
                    d=json.loads(manifest_path.read_text(encoding='utf-8'))
                    if arm=='failed':d['status']='failed'
                    elif arm=='wrong_mode':d['mode']='current_native_trace'
                    else:d['outputs']=[v for v in d['outputs'] if Path(v['path']).name!='single_flight_particle_checkpoints.csv']
                    manifest_path.write_text(json.dumps(d),encoding='utf-8')
                records={scale:file_record(path/'run_manifest.json') for scale,path in runs.items()}
                if arm=='manifest_digest':records[0.0]['sha256']='0'*64
                before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                with self.assertRaises((ValueError,AssertionError)):
                    compare_recorded_c3_sources(flight_manifests=records,bootstrap_replicates=20)
                self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_field_reference_keeps_exact_design_pulse_and_time_step_admission(self):
        for arm in ('design','pulse','time_steps'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                runs={scale:self._run(root,scale,{1:100.,2:120.}) for scale in (-2.,-1.,0.,1.,2.)}
                axes={scale:self._axis_export(root,scale,path) for scale,path in runs.items()}
                run=axes[0.]
                if arm=='design':
                    path=run/'inputs/three_zone_t5_candidate_resolved.json';d=json.loads(path.read_text(encoding='utf-8'))
                    d['claim_limit']='different recorded design bytes';path.write_text(json.dumps(d),encoding='utf-8');self._seal(run)
                elif arm=='pulse':
                    path=run/'run_config.json';d=json.loads(path.read_text(encoding='utf-8'));d['parameters']['pulse_time_us']=11.
                    path.write_text(json.dumps(d),encoding='utf-8');self._seal(run)
                with self.assertRaises(ValueError):
                    self.axis_reference(runs=runs,axis_field_runs=axes,dt_us_values=(1e-4,2e-4) if arm=='time_steps' else (1e-4,5e-5))
                records={scale:file_record(path/'run_manifest.json') for scale,path in runs.items()}
                with self.assertRaisesRegex(ValueError,'exactly five'):
                    compare_recorded_c3_sources(flight_manifests={k:v for k,v in records.items() if k!=0.})
                with self.assertRaisesRegex(ValueError,'not both'):
                    compare_recorded_c3_sources(flight_manifests=records,axis_manifests=records,axis_reference_derivative_ns_per_h=-3.)

    def test_public_cli_and_cold_import_have_no_old_executable_or_native_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            runs={scale:self._run(root,scale,{1:100.-2*scale,2:120.-4*scale}) for scale in (-2.,-1.,0.,1.,2.)}
            output=root/'comparison.json'
            args=[sys.executable,'-m','msplatform.cli','oa-recorded-c3-compare',
                *[f'--flight-manifest={scale}={path/"run_manifest.json"}' for scale,path in runs.items()],
                '--axis-reference-derivative-ns-per-h=-3','--bootstrap-replicates','20','--output',str(output)]
            before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            completed=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            result=json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual((result['schema_version'],result['role'],result['conclusion']),
                (2,'oa_tof_recorded_c3_derivative_comparison','PASS_CONTINUE'))
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            args[-1]=str(runs[0.]/'new_report.json')
            rejected=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(rejected.returncode,0);self.assertFalse((runs[0.]/'new_report.json').exists())
            retired=subprocess.run([sys.executable,'-m','msplatform.workflows.oa_tof_design.paper1_c3_j3_real_field_analysis'],
                cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(retired.returncode,0)
            source=Path(__file__).resolve().parents[4]/'src'
            code="import sys; sys.path.insert(0,"+repr(str(source))+"); import msplatform.applications.oa_recorded_c3; assert not [n for n in sys.modules if n.startswith(('msplatform.adapters.','msplatform.backends.','msplatform.workflows.')) or n.endswith(('three_zone_resolved_design','ideal_acceptance_theory'))]"
            imported=subprocess.run([sys.executable,'-I','-c',code],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(imported.returncode,0,imported.stdout+imported.stderr)

    def test_pure_derivative_policy_uses_paired_arrays_without_run_context(self):
        from msplatform.assembly.models.oa_tof.paired_control_derivative import compare_local_control_derivatives
        observations={scale:dict(pulse_time_us=10.,census={event:2 for event in EVENTS},
            local_accelerator_segment_times_ns={1:100.-2*scale,2:120.-4*scale},
            event_particle_ids={event:{1,2} for event in EVENTS}) for scale in (-2.,-1.,0.,1.,2.)}
        result=compare_local_control_derivatives(observations,bootstrap_replicates=20,axis_reference_derivative_ns_per_h=-3.)
        metrics=result['metrics']['local_accelerator_segment_central_difference_ns_per_h']
        self.assertEqual(result['conclusion'],'PASS_CONTINUE')
        self.assertEqual(metrics['plus_minus_h_mean'],-3.)
        self.assertEqual(metrics['mean_difference_bootstrap_95pct_ns_per_h'],[0.,0.])



if __name__ == "__main__":
    unittest.main()
