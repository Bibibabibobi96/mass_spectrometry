"""Exact captured IP–MR preparation and current sealed replacement-field readers.

The former private physical-mutating publisher is retired. INERT test metadata
binds unchanged captured conductors; these tests add no native qualification.
"""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.io.manifest_records import file_record
from msplatform.applications.mr_replacement_field import compile_materializable_fields
from msplatform.adapters.simion.mr_geometry import ordinary_pa_file_bytes
from msplatform.components.ion_processor import assembly_geometry as assembly_workflow
from tests.test_support.ip_mr_seed_capture import (
    load_capture, inert_source_documents, materialize_inert_preparation_fixture,
)


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.trajectory, self.request = inert_source_documents(self.root)

    def prepare(self):
        return materialize_inert_preparation_fixture(self.root, self.source, self.trajectory, self.request)

    def test_captured_seed_remains_exact_unqualified_historical_data(self):
        _, files = load_capture()
        report = json.loads(files['output/assembly_preparation.json'])
        self.assertAlmostEqual(report['energy_seed']['new_lift_v'],4480.043790844389)
        self.assertEqual(report['geometry_changes']['lp_length_after_mm'],61.5)
        self.assertFalse(report['solver_executed'])
        self.assertFalse(report['field_qualified'])
        self.assertFalse(report['historical_exit_state_matches_new_seed'])
        copied = self.prepare()
        for name in ('assembly_geometry.json','parent/assembly.gem','collision.gem','detector.gem','ion_processor_seed/processor.gem'):
            self.assertEqual((self.root/'output'/name).read_bytes(),files['output/'+name])
        self.assertEqual(copied['status'],'prepared_unvalidated_seed')
        self.assertEqual(copied['fixture_provenance']['role'],'inert_captured_preparation_contract_fixture')

    def test_current_seed_helper_preserves_measured_workpoint_without_old_publisher(self):
        self.assertAlmostEqual(assembly_workflow.derive_lift_seed(self.source,self.request),4480.043790844389)
        source = copy.deepcopy(self.source)
        source['native_operating_point']['lift_v'] = 4480.043790844389
        request = copy.deepcopy(self.request)
        request['policies']['energy_adjustment'] = 'preserve_measured_workpoint'
        self.assertEqual(assembly_workflow.derive_lift_seed(source,request),4480.043790844389)

    def test_current_seed_helper_refuses_nonpositive_target(self):
        self.request['target']['axial_energy_per_charge_v'] = -1
        with self.assertRaises(ValueError):
            assembly_workflow.derive_lift_seed(self.source,self.request)

    def test_inert_fixture_refuses_current_author_or_output_replacement(self):
        altered = copy.deepcopy(self.source)
        altered['baseline']['geometry']['lp_length_mm'] = 60
        with self.assertRaisesRegex(ValueError,'cannot authorize a current physical author'):
            materialize_inert_preparation_fixture(self.root,altered,self.trajectory,self.request)
        self.prepare()
        with self.assertRaises(FileExistsError):
            self.prepare()


    def write(self, name, value):
            path = self.root / name
            path.write_text(json.dumps(value), encoding="utf-8")
            return path

    def test_lift_seed_rejects_unknown_energy_adjustment_policy(self):
            self.request["policies"]["energy_adjustment"] = "unknown"
            with self.assertRaisesRegex(ValueError, "energy adjustment policy"):
                assembly_workflow.derive_lift_seed(self.source, self.request)

    def test_box_and_circular_hole_pose(self):
            r = [[0, 0, -1], [1, 0, 0], [0, -1, 0]]
            t = [0, -225, 9.8]
            hole = {
                "shape": "cylinder_x",
                "x_min_mm": 29.4,
                "x_max_mm": 30.1,
                "center_y_mm": 0,
                "center_z_mm": 0,
                "radius_mm": 1,
            }
            actual = assembly_workflow.transform_shape(hole, r, t)
            self.assertEqual(actual["endpoints_mm"], [[0, -195.6, 9.8], [0, -194.9, 9.8]])
            self.assertEqual(actual["radius_mm"], 1)
            box = assembly_workflow.transform_shape({"shape": "box", "min_mm": [166, 1.9, -0.4], "max_mm": [174, 3.6, 0.4]}, r, t)
            self.assertEqual(box["min_mm"][:2], [-0.4, -59])
            self.assertAlmostEqual(box["min_mm"][2], 6.2)

    def test_invalid_rotation_rejected(self):
            with self.assertRaises(ValueError):
                assembly_workflow.transform_shape(
                    {"shape": "box", "min_mm": [0, 0, 0], "max_mm": [1, 1, 1]},
                    [[0.7, 0, 0.7], [0, 1, 0], [-0.7, 0, 0.7]],
                    [0, 0, 0],
                )

    def materializable_request(self):
            ref = Path(self.request["field_assembly_reference"]["numerical_plan"]["path"])
            data = json.loads(ref.read_text())
            data.update(
                resource_budget={"cpu_cores": 8, "memory_bytes": 8589934592, "io_slots": 1},
                resource_limits={"automatic_retry_count": 0},
            )
            ref.write_text(json.dumps(data), encoding="utf-8")
            self.request["field_assembly_reference"]["numerical_plan"] = file_record(ref)
            self.trajectory["simion"]["numerical_profiles"] = {
                "native_static_field": {"refine": {"convergence_v": 1e-5}},
                "grid_generation": {"spacing_quantum_mm": 0.01},
            }
            self.prepare()
            (self.root / "results").mkdir()
            (self.root / "results/accelerator_interface_preparation.json").write_text(json.dumps({"inputs": {}}))
            manifest = {
                "status": "success",
                "project": "multi_reflection_tof",
                "inputs": {},
                "outputs": [file_record(p) for p in self.root.rglob("*") if p.is_file()],
            }
            manifest_path = self.write("run_manifest.json", manifest)
            return {
                "schema_version": 1,
                "role": "mrtof_native_static_field_provider_request",
                "run_id": "fresh",
                "replacement_assembly_path": str(self.root / "output/assembly_preparation.json"),
                "replacement_assembly_manifest": str(manifest_path),
                "numerical_contract_path": str(self.root / "trajectory.json"),
                "ion_processor_local_grid": {
                    "box_mm": [0, -227, -0.5, 4, -31.5, 14],
                    "pitch_mm": [0.05, 0.1, 0.05],
                    "active_box_mm": [[-3.5, 3.5], [-226.5, -32], [-0.25, 13.75]],
                },
                "surface_allowance_bytes_per_level": 1024,
            }

    def test_materializable_new_fields_and_fine_collision(self):
            from msplatform.applications import mr_native_field as provider
            from msplatform.adapters.simion import mr_static_field as native
            import shutil

            request = self.materializable_request()
            with patch("msplatform.applications.mr_replacement_field._analyzer_geometry_lines",
                       return_value=["e(2) { box3d(1,2,3,4,5,6) }"]):
                plan = provider.compile_request(request)
            self.assertEqual(plan["window_labels"], ["ion_processor_local"])
            self.assertNotIn("ion_processor_instance_id", plan["resolved_geometry"])
            self.assertNotIn("ion_processor_instance_id", plan["candidate_authority"]["assembly"])
            self.assertNotIn("reuse_source", plan["levels"]["parent"])
            fine = plan["levels"]["ion_processor_local"]
            self.assertEqual(fine["pitch_mm"], [0.05, 0.1, 0.05])
            self.assertEqual(plan["ip_collision_build"]["origin_mm"], [0, -227, -0.5])
            self.assertEqual(plan["ip_collision_build"]["gem"].count("namespace=ion_processor"), 15)
            self.assertFalse(plan["fly_authorized"])
            self.assertEqual(plan["detector_build"]["pa_bytes"], 65 * 65 * 9 * 8 + 32)
            self.assertEqual(plan["ip_collision_build"]["pa_bytes"], 81 * 1956 * 291 * 8 + 56)
            self.assertGreater(
                plan["committed_new_bytes"],
                sum(level["capacity_basis"]["pa_node_bytes"] for level in plan["levels"].values()),
            )
            run = self.root / "new_run"
            (run / "inputs").mkdir(parents=True)
            for key, value in plan["inputs"].items():
                shutil.copyfile(value, run / "inputs" / (key + Path(value).suffix))
            provider.prepare_run(plan, run)
            for label in plan["levels"]:
                self.assertNotIn("ip_source_binding_path", json.loads((run / "inputs" / (label + "_plan.json")).read_text()))
            self.assertTrue((run / "simion/ip_collision/ip_collision.gem").is_file())
            self.assertTrue((run / "simion/detector/detector.gem").is_file())
            binding = native.binding_spec(plan, run)
            self.assertEqual(
                [i["role"] for i in binding["instances"]],
                ["global_fallback", "native_corridor", "ion_processor_collision", "detector"],
            )
            self.assertEqual(binding["instances"][2]["origin_mm"], [0, -227, -0.5])
            self.assertEqual(binding["accelerator_provider"], "ion_processor")

    def test_replacement_field_accepts_current_and_legacy_preparation_identity(self):
            from msplatform.applications import mr_native_field as provider

            request = self.materializable_request()
            path = Path(request["replacement_assembly_manifest"])
            manifest = json.loads(path.read_text())
            with patch("msplatform.applications.mr_replacement_field._analyzer_geometry_lines",
                       return_value=["e(2) { box3d(1,2,3,4,5,6) }"]):
                legacy = provider.compile_request(request)
                manifest.update(project="instrument_assembly", mode="accelerator_interface_preparation")
                path.write_text(json.dumps(manifest), encoding="utf-8")
                current = provider.compile_request(request)
                self.assertEqual(current["resolved_geometry"], legacy["resolved_geometry"])
                for project, mode, status in (
                    ("instrument_assembly", "other", "success"),
                    ("other", "accelerator_interface_preparation", "success"),
                    ("instrument_assembly", "accelerator_interface_preparation", "failed"),
                ):
                    with self.subTest(project=project, mode=mode, status=status):
                        manifest.update(project=project, mode=mode, status=status)
                        path.write_text(json.dumps(manifest), encoding="utf-8")
                        with self.assertRaisesRegex(ValueError, "successful sealed"):
                            provider.compile_request(request)
                manifest.update(project="instrument_assembly", mode="accelerator_interface_preparation", status="success")
                path.write_text(json.dumps(manifest), encoding="utf-8")
                (self.root / "results/accelerator_interface_preparation.json").write_text('{"inputs": {}, "tampered": true}')
                with self.assertRaises((AssertionError, ValueError)):
                    provider.compile_request(request)

    def test_ordinary_pa_header_forecast_distinguishes_unit_pitch(self):
            self.assertEqual(ordinary_pa_file_bytes([65, 65, 9], [1, 1, 1]), 304232)
            self.assertEqual(ordinary_pa_file_bytes([65, 65, 9], [1, 1, 0.5]), 304256)

    def test_materializable_explicit_skipped_point_keeps_geometry_and_freezes_identity(self):
            from msplatform.applications import mr_native_field as provider
            import shutil
            request = self.materializable_request()
            numerical = Path(request["numerical_contract_path"])
            contract = json.loads(numerical.read_text())
            with patch("msplatform.applications.mr_replacement_field._analyzer_geometry_lines",
                       return_value=["e(2) { box3d(1,2,3,4,5,6) }"]):
                baseline = provider.compile_request(request)
                contract["simion"]["numerical_profiles"]["native_static_field"]["refine"]["skipped_point"] = False
                numerical = self.root / "new_numerical_strategy.json"
                numerical.write_text(json.dumps(contract))
                request["numerical_contract_path"] = str(numerical)
                plan = provider.compile_request(request)
            self.assertEqual(plan["resolved_geometry"], baseline["resolved_geometry"])
            self.assertEqual(plan["candidate_authority"], baseline["candidate_authority"])
            self.assertEqual(plan["refine_options"], dict(convergence=1e-5, skipped_point=False))
            self.assertTrue(all(level["refine_skipped_point"] is False for level in plan["levels"].values()))
            run = self.root / "explicit_strategy"
            (run / "inputs").mkdir(parents=True)
            for key, value in plan["inputs"].items():
                shutil.copyfile(value, run / "inputs" / (key+Path(value).suffix))
            provider.prepare_run(plan, run)
            for label in plan["levels"]:
                self.assertIs(json.loads((run / "inputs" / (label+"_plan.json")).read_text())["refine_skipped_point"], False)

    def test_materializable_rejects_missing_thin_auxiliary_resolution(self):
            request = self.materializable_request()
            request["ion_processor_local_grid"]["pitch_mm"][0] = 0.2
            with self.assertRaisesRegex(ValueError, "under-resolves"):
                compile_materializable_fields(request)

    def test_materializable_rejects_changed_sealed_geometry_before_native_projection(self):
            request = self.materializable_request()
            receipt = json.loads(Path(request['replacement_assembly_path']).read_text())
            geometry = Path(receipt['assembly_geometry_path'])
            geometry.write_bytes(geometry.read_bytes()+b' ')
            with patch('msplatform.applications.mr_replacement_field.render_assembled_ip_gem',
                       side_effect=AssertionError('changed source must refuse before native projection')) as native_projection:
                with self.assertRaises((ValueError, AssertionError)):
                    compile_materializable_fields(request)
                native_projection.assert_not_called()

    def test_materializable_rejects_reuse_and_unsealed_receipt(self):
            request = self.materializable_request()
            request["reuse_source_levels"] = ["parent"]
            with self.assertRaises(ValueError):
                compile_materializable_fields(request)


if __name__ == "__main__":
    unittest.main()
