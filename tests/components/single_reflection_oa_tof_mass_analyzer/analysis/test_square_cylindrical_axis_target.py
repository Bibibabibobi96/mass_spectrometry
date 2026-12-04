from __future__ import annotations

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from msplatform.applications.oa_recorded_axis import compare_recorded_axis_sources
from msplatform.io.manifest_records import file_record
import subprocess
import sys


class SquareCylindricalAxisTargetTest(unittest.TestCase):
    def _seal(self,run):
        roles={'three_zone_t5_candidate':'three_zone_t5_candidate_resolved.json',
            'oatof_resolved_geometry':'oatof_resolved_geometry.json',
            'resolved_single_flight_execution_profile':'resolved_single_flight_execution_profile.json',
            'pulse_schedule':'resolved_single_flight_pulse_schedule.json',
            'resolved_source_contract':'resolved_source_contract.json'}
        project='rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer'
        mode='rf_to_oatof_simion_single_flight'
        config=dict(schema_version=2,project=project,mode=mode,run_id=run.name,
            inputs={key:'inputs/'+name for key,name in roles.items()})
        path=run/'run_config.json';path.write_text(json.dumps(config),encoding='utf-8')
        outputs=[run/'summary.json',*[p for p in (run/'results').iterdir() if p.is_file()]]
        manifest=dict(schema_version=2,role='simulation_run_manifest',status='success',project=project,mode=mode,
            run_id=run.name,run_config=file_record(path),inputs={key:file_record(run/'inputs'/name) for key,name in roles.items()},
            outputs=[file_record(p) for p in outputs])
        (run/'run_manifest.json').write_text(json.dumps(manifest),encoding='utf-8')

    def compare(self,*,square_run,cylindrical_run,square_trajectory_run=None,cylindrical_trajectory_run=None):
        return compare_recorded_axis_sources(square_manifest=file_record(square_run/'run_manifest.json'),
            cylindrical_manifest=file_record(cylindrical_run/'run_manifest.json'),
            square_trajectory_manifest=None if square_trajectory_run is None else file_record(square_trajectory_run/'run_manifest.json'),
            cylindrical_trajectory_manifest=None if cylindrical_trajectory_run is None else file_record(cylindrical_trajectory_run/'run_manifest.json'))

    def _run(self, root: Path, name: str, realization: str, *, checkpoints: bool = False, axis_field: bool = True) -> Path:
        run = root / name
        (run / "inputs").mkdir(parents=True)
        (run / "results").mkdir()
        summary=dict(schema_version=1 if axis_field else 3,role='rf_oatof_simion_single_flight_summary',status='success')
        if axis_field:summary['execution_mode']='program_axis_field_export'
        else:summary['resolution_time_basis']='detector_time_minus_pulse_effective_time'
        (run/'summary.json').write_text(json.dumps(summary),encoding='utf-8')
        candidate = {
            "schema_version":1,"role":"oatof_three_zone_simion_candidate_resolved",
            "qualification":"CANDIDATE_ONLY","compiler_mode":"T5_FROZEN_PRIMARY_AND_BRANCH_ONLY",
            "source_identity": {"frozen_source": {"mass_to_charge_th": 100.0, "charge_sign": 1}},
            "accelerator_topology": {
                "planes_global_z_mm": {"repeller": 0.0, "intermediate1": 1.0, "intermediate2": 3.0, "exit": 6.0},
                "potentials_v": {"repeller": 600.0, "intermediate1": 500.0, "intermediate2": 300.0, "exit": 0.0},
            },
        }
        candidate_path = run / "inputs" / "three_zone_t5_candidate_resolved.json"
        candidate_path.write_text(json.dumps(candidate), encoding="utf-8")
        geometry = {
            "schema_version":1,"role":"oa_tof_resolved_contract_do_not_edit",
            "accelerator_topology": candidate["accelerator_topology"],
            "geometry_derivation": {"accelerator": {"realization_id": realization}},
            "single_flight_layout_derivation": {"design_compilation": {"candidate": {"sha256": hashlib.sha256(candidate_path.read_bytes()).hexdigest().upper()}}},
            "rings": {"accelerator_placement": {"ring_z_mm": [2.0, 4.0]}, "accelerator_count": 2},
        }
        (run / "inputs" / "oatof_resolved_geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
        (run / "inputs" / "resolved_single_flight_execution_profile.json").write_text(json.dumps({"time_integration_profile_id": "dt40"}), encoding="utf-8")
        pulse = {"schema_version":1,"role":"rf_oatof_resolved_single_flight_pulse_schedule","policy": {"policy_id": "test"}, "rf_period_us": 1.0, "pulse_base_time_us": 2.0, "pulse_offset_us": 0.0, "pulse_effective_time_us": 2.0, "source_state_sha256": "SOURCE", "selected_particle_ids": [1, 2]}
        (run / "inputs" / "resolved_single_flight_pulse_schedule.json").write_text(json.dumps(pulse), encoding="utf-8")
        source = {"schema_version":2,"role":"rf_multipole_oatof_source_contract","source_branches": {"simion": {"source": {"state": {"sha256": "SOURCE"}, "manifest": {"sha256": "MANIFEST"}, "particle_count": 2}}}}
        (run / "inputs" / "resolved_source_contract.json").write_text(json.dumps(source), encoding="utf-8")
        if axis_field:
            with (run / "results" / "total_axis_field.csv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=("z_mm", "Ez_V_per_mm"))
                writer.writeheader()
                for z in range(7):
                    writer.writerow({"z_mm": z, "Ez_V_per_mm": 100.0})
        if checkpoints:
            with (run / "results" / "single_flight_particle_checkpoints.csv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=("particle_id", "event", "z_mm", "vz_mm_per_us"))
                writer.writeheader()
                for particle_id in (1, 2):
                    writer.writerow({"particle_id": particle_id, "event": "pre_pulse_state", "z_mm": 0.1, "vz_mm_per_us": 0.0})
                    writer.writerow({"particle_id": particle_id, "event": "local_accelerator_exit", "z_mm": 6.0, "vz_mm_per_us": 0.0})
        self._seal(run)
        return run

    def test_reports_shared_target_drops_and_clean_integrator_interface(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.compare(square_run=self._run(root, "square", "square_3d"), cylindrical_run=self._run(root, "cyl", "cylindrical_3d"))
        self.assertEqual(result["conclusion"], "PASS_CONTINUE")
        self.assertEqual(result["realizations"]["square"]["integrated_drops"]["whole_accelerator"]["exported_integral_ez_dz_v"], 600.0)
        self.assertEqual(result["independent_axis_integrator"]["square"]["status"], "NOT_RUN")
        self.assertEqual(result["square_minus_cylindrical_axis_field_diagnostic"]["ez_difference_max_abs_v_per_mm"], 0.0)

    def test_rejects_mismatched_numerics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            square, cylindrical = self._run(root, "square", "square_3d"), self._run(root, "cyl", "cylindrical_3d")
            (cylindrical / "inputs" / "resolved_single_flight_execution_profile.json").write_text(json.dumps({"time_integration_profile_id": "dt160"}), encoding="utf-8")
            self._seal(cylindrical)
            with self.assertRaisesRegex(ValueError, "numerics differs"):
                self.compare(square_run=square, cylindrical_run=cylindrical)

    def test_uses_saved_trajectory_receipt_without_solver(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            square, cylindrical = self._run(root, "square", "square_3d"), self._run(root, "cyl", "cylindrical_3d")
            square_trajectory = self._run(root, "square_trajectory", "square_3d", checkpoints=True, axis_field=False)
            cylindrical_trajectory = self._run(root, "cyl_trajectory", "cylindrical_3d", checkpoints=True, axis_field=False)
            result = self.compare(square_run=square, cylindrical_run=cylindrical, square_trajectory_run=square_trajectory, cylindrical_trajectory_run=cylindrical_trajectory)
        self.assertEqual(result["independent_axis_integrator"]["square"]["status"], "RUN")
        self.assertLess(result["independent_axis_integrator"]["square"]["finest_pair_relative_difference"], 0.01)

    def test_manifest_and_member_tamper_missing_outputs_and_incomplete_publication_fail(self):
        for arm in ('manifest_digest','field_digest','missing_field','duplicate_field','failed','journal'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);square=self._run(root,'square','square_3d');cyl=self._run(root,'cyl','cylindrical_3d')
                manifest=square/'run_manifest.json';record=file_record(manifest)
                data=json.loads(manifest.read_text(encoding='utf-8'))
                if arm=='manifest_digest':record['sha256']='0'*64
                elif arm=='field_digest':(square/'results/total_axis_field.csv').write_text('changed bytes',encoding='utf-8')
                elif arm in ('missing_field','duplicate_field'):
                    field=[r for r in data['outputs'] if Path(r['path']).name=='total_axis_field.csv'][0]
                    data['outputs']=[r for r in data['outputs'] if r is not field] if arm=='missing_field' else [*data['outputs'],field]
                elif arm=='failed':data['status']='failed'
                else:(square/'.run_terminal_publication.json').write_text('{}',encoding='utf-8')
                if arm in ('missing_field','duplicate_field','failed'):
                    manifest.write_text(json.dumps(data),encoding='utf-8');record=file_record(manifest)
                before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
                with self.assertRaises((ValueError,AssertionError)):
                    compare_recorded_axis_sources(square_manifest=record,cylindrical_manifest=file_record(cyl/'run_manifest.json'))
                self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_current_or_mixed_schema_is_not_an_archived_design_alias(self):
        for member,update in (('three_zone_t5_candidate_resolved.json',{'schema_version':2,'role':'oa_tof_three_zone_resolved_design'}),
                              ('three_zone_t5_candidate_resolved.json',{'schema_version':True}),
                              ('oatof_resolved_geometry.json',{'schema_version':2}),
                              ('resolved_source_contract.json',{'role':'current_native_release'})):
            with self.subTest(member=member,update=update),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);square=self._run(root,'square','square_3d');cyl=self._run(root,'cyl','cylindrical_3d')
                path=square/'inputs'/member;value=json.loads(path.read_text(encoding='utf-8'));value.update(update)
                path.write_text(json.dumps(value),encoding='utf-8');self._seal(square)
                with self.assertRaisesRegex(ValueError,'unsupported archived'):
                    self.compare(square_run=square,cylindrical_run=cyl)

    def test_consistent_declared_alias_path_is_not_the_archived_member_role(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);square=self._run(root,'square','square_3d');cyl=self._run(root,'cyl','cylindrical_3d')
            alias=square/'inputs/other.json';alias.write_bytes((square/'inputs/three_zone_t5_candidate_resolved.json').read_bytes())
            config_path=square/'run_config.json';config=json.loads(config_path.read_text(encoding='utf-8'))
            config['inputs']['three_zone_t5_candidate']='inputs/other.json';config_path.write_text(json.dumps(config),encoding='utf-8')
            manifest_path=square/'run_manifest.json';manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest['run_config']=file_record(config_path);manifest['inputs']['three_zone_t5_candidate']=file_record(alias)
            manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'path differs'):
                self.compare(square_run=square,cylindrical_run=cyl)

    def test_public_cli_is_read_only_outside_checkout_and_old_wrapper_is_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);square=self._run(root,'square','square_3d');cyl=self._run(root,'cyl','cylindrical_3d')
            before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
            output=root/'comparison.json'
            args=[sys.executable,'-m','msplatform.cli','oa-recorded-axis-compare','--square-manifest',str(square/'run_manifest.json'),
                  '--cylindrical-manifest',str(cyl/'run_manifest.json'),'--output',str(output)]
            completed=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            report=json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual((report['schema_version'],report['role']),(2,'oa_tof_recorded_axis_realization_comparison'))
            self.assertEqual(report['sources']['square'],file_record(square/'run_manifest.json','required_evidence'))
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            args[-1]=str(square/'new_report.json')
            rejected=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(rejected.returncode,0);self.assertFalse((square/'new_report.json').exists())
            retired=subprocess.run([sys.executable,'-m','msplatform.workflows.oa_tof_design.analyze_square_cylindrical_axis_target'],
                cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(retired.returncode,0)



if __name__ == "__main__":
    unittest.main()
