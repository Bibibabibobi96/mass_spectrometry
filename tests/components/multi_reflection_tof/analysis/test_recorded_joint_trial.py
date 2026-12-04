"""Prepared-joint recorded analysis and lifecycle tests; no commercial solver."""

from msplatform.adapters.simion.static_field_codec import compile_memory_consumer_crops
from msplatform.applications.mr_replacement_field import validate_candidate_binding
import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.analysis.recorded_joint_trial import compare_trajectory_representation


class RecordedJointBatchTests(unittest.TestCase):




    def test_split_native_views_preserve_frozen_original_witness(self):
        import copy
        from msplatform.adapters.simion.static_field_codec import collision_workbench_layout, native_projection
        path = Path(__file__).parents[1] / "fixtures/mr_prepared_field_old_witness.json"
        frozen = path.read_bytes()
        cases = json.loads(frozen)["cases"]
        self.assertEqual(compile_memory_consumer_crops(*cases["crop_valid"]["inputs"]),
                         cases["crop_valid"]["old"]["return"])
        with self.assertRaises(ValueError) as refused:
            validate_candidate_binding(*cases["candidate_role"]["inputs"])
        self.assertEqual(str(refused.exception), cases["candidate_role"]["old"]["exception"]["message"])
        for kind in ("four", "five"):
            with self.subTest(kind=kind):
                case = cases["layout_" + kind]
                actual = collision_workbench_layout(*case["inputs"])
                expected = copy.deepcopy(case["old"]["return"])
                # Frozen witness predates the already-adopted provider identifier.
                self.assertEqual(expected["priority"]["accelerator_provider"],
                                 "dual_pressure_rectilinear_ion_processor")
                expected["priority"]["accelerator_provider"] = "ion_processor"
                seed = Path(actual.pop("seed"))
                self.assertTrue(seed.is_file())
                self.assertEqual(seed.name, expected.pop("seed"))
                self.assertEqual(actual, expected)
                case = cases["projection_" + kind]
                expected = copy.deepcopy(case["old"]["return"])
                self.assertEqual(expected["accelerator_provider"],
                                 "dual_pressure_rectilinear_ion_processor")
                expected["accelerator_provider"] = "ion_processor"
                self.assertEqual(native_projection(*case["inputs"]), expected)
        self.assertEqual(path.read_bytes(), frozen)

    def test_candidate_binding_keeps_ip_operator_and_reuses_new_parent(self):
        import copy
        from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority
        authority = dict(analyzer_electrode_voltages_v=[0.0]*20,
                         component_voltages_v=[dict(namespace="ion_processor", id=i, value_v=i) for i in range(1,16)],
                         assembly=dict(native_operating_point=dict(lift_v=4480.04379)))
        baseline = dict(accelerator_provider="ion_processor", geometry=dict(IP="same"),
            authority=authority, sources=dict(scalar_pa="old_parent.pa"), grid=dict(origin_mm=[0,0,0]),
            instances=[dict(role=r,pa_path="old_parent.pa" if i==0 else r+".pa",origin_mm=[0,0,0])
                       for i,r in enumerate(["global_fallback","native_corridor","ion_processor_collision","detector"])])
        candidate = copy.deepcopy(baseline)
        candidate["authority"] = resolve_voltage_authority(authority, dict(s1=1,s2=2,p1=3,p2=4))
        candidate["sources"]["scalar_pa"]="new_parent.pa"
        candidate["instances"][0]["pa_path"]="new_parent.pa"
        module="msplatform.applications.mr_replacement_field"
        overlay = copy.deepcopy(candidate)
        overlay["instances"].append(dict(role="analyzer_collision_patch",pa_path="patch.pa",origin_mm=[0,-4,-100]))
        with self.assertRaisesRegex(ValueError,"topology"):
            validate_candidate_binding(overlay,baseline)
        overlay.update(source_descriptor_path="sealed_source.json",collision_overlay=dict(
            schema_version=1,role="mrtof_analyzer_collision_overlay",patch_plan_path="sealed_plan.json"))
        with patch(module+".load_binding",return_value=candidate) as source_loader, \
             patch(module+".native_response_operator",return_value={}):
            self.assertEqual(validate_candidate_binding(overlay,baseline),dict(s1=1,s2=2,p1=3,p2=4))
            source_loader.assert_called_once_with(Path("sealed_source.json"))
            with self.assertRaisesRegex(ValueError,"silently remove"):
                validate_candidate_binding(candidate,overlay)
        with patch(module+".native_response_operator", return_value={}) as operator:
            self.assertEqual(validate_candidate_binding(candidate,baseline),dict(s1=1,s2=2,p1=3,p2=4))
            self.assertEqual(operator.call_count,2)
            candidate["instances"][0]["pa_path"]="old_parent.pa"
            with self.assertRaisesRegex(ValueError,"reuse"):
                validate_candidate_binding(candidate,baseline)
            candidate["instances"][0]["pa_path"]="new_parent.pa"
            candidate["authority"]["component_voltages_v"][0]["value_v"] += 1
            with self.assertRaisesRegex(ValueError,"IP15"):
                validate_candidate_binding(candidate,baseline)
        candidate=copy.deepcopy(baseline)
        with patch(module+".native_response_operator", side_effect=[dict(grid="different"),dict(grid="baseline")]):
            with self.assertRaisesRegex(ValueError,"numerical"):
                validate_candidate_binding(candidate,baseline)



    def test_representation_comparison_preserves_every_prefix_event_and_sample(self):
        from msplatform.execution.retention import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline, manifest = root / "reference.log", root / "reference_manifest.json"
            text = ("MRTOF_TRAJECTORY ion=7 phase=birth t_us=7500.57 x_mm=0.1\n"
                    "MRTOF_EVENT terminal ion=7 t_us=7501.57\n")
            baseline.write_text(text)
            manifest.write_text('{}')
            preparation = root / "preparation.json"
            preparation.write_text(json.dumps(dict(trajectory_equivalence_reference=dict(
                reference_log=file_record(baseline),reference_manifest=file_record(manifest),
                original_particle_ids=[7]))))
            current = root / "current.log"
            current.write_text(text+"MRTOF_EVENT terminal ion=9 t_us=7502\n")
            receipt = root / "equivalence.json"
            result = compare_trajectory_representation(preparation,current,receipt)
            self.assertEqual(result["status"],"pass")
            self.assertEqual(result["compared_line_count"],2)
            self.assertFalse(result["physical_matching_qualified"])
            current.write_text(text.replace("x_mm=0.1","x_mm=0.10000000000000002"))
            with self.assertRaisesRegex(ValueError,"differs"):
                compare_trajectory_representation(preparation,current,receipt)
            failure=json.loads(receipt.read_text())
            self.assertEqual(failure["status"],"fail")
            self.assertEqual(failure["first_mismatches"][0]["selected_line"],1)

    def test_memory_crop_uses_frozen_mirror_policy_without_changing_source(self):
        names = ["positive_integer_grid_a", "negative_integer_grid_a", "covered_local"]
        targets = [dict(pitch_mm=[.04,.2,.04],stored_xmax_mm=1.28),
                   dict(pitch_mm=[.04,.2,.04],stored_xmax_mm=1.28),dict(pitch_mm=[.25,.25,.1])]
        contract = dict(simion=dict(numerical_profiles=dict(native_static_field=dict(target_layout=dict(windows=targets)))))
        reference = dict(field_binding=dict(refinement_windows=[dict(name=name) for name in names]))
        windows = [dict(name=name,grid=dict(origin_mm=[0,-65,z],pitch_mm=[.04,.2,.04],
                       dimensions=[51,2126,11701]),active_box_mm=[[-1,1],[-64.75,359.75],[90.25,323.75]])
                   for name,z in zip(names[:2],[90,-324])]
        binding = dict(refinement_windows=[dict(name="ion_processor_local"),*windows])
        before = json.dumps(binding)
        result = compile_memory_consumer_crops(contract,reference,binding)
        self.assertEqual(json.dumps(binding),before)
        self.assertEqual(set(result),set(names[:2]))
        for descriptor in result.values():
            self.assertEqual(descriptor["source_dimensions"],[51,2126,11701])
            self.assertEqual(descriptor["consumer_dimensions"],[33,2126,11701])
            self.assertEqual(descriptor["width_grid"],[32,2125,11700])
        targets[0]["stored_xmax_mm"]=1.0
        with self.assertRaisesRegex(ValueError,"halo"):
            compile_memory_consumer_crops(contract,reference,binding)


class RecordedJointEvidenceTests(unittest.TestCase):
    def test_retired_centroid_cli_is_not_importable(self):
        import subprocess
        for module in ("msplatform.workflows.mr_design.recorded_joint_trial",
                       "msplatform.workflows.mr_design.downstream_workpoint",
                       "msplatform.workflows.mr_design.downstream_workpoint_checkpoint"):
            with self.subTest(module=module):
                result = subprocess.run([sys.executable, "-I", "-m", module, "analyze-probe"],
                                        cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, check=False, timeout=60)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("No module named", result.stderr)

    def test_current_controller_has_no_retired_centroid_or_mutator_entry(self):
        import contextlib
        import io
        from msplatform.applications import mr_workpoint_observation as controller
        for name in ('load_prepared_centroid_trial','materialize_prepared_staged_adapter','reanchor_prepared_target',
                     'prepare_measured_centroid_acquisition','load_measured_centroid_initial_proposal'):
            self.assertFalse(hasattr(controller,name))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);output=root/'decision.json'
            for option in ('--prepared-target-authority','--prepared-initial-proposal'):
                argv=['control','--control-stage','prism_preclosure','--child-manifest',str(root/'manifest.json'),
                    '--contract',str(root/'contract.json'),'--output',str(output),option,str(root/'old.json')]
                with patch.object(sys,'argv',argv),patch.object(controller,'read_stage_observation') as loader,contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as refused:controller.preclose_observations()
                self.assertEqual(refused.exception.code,2);loader.assert_not_called();self.assertFalse(output.exists())

    def test_current_stage_observation_still_uses_current_reader_without_centroid_substitution(self):
        from msplatform.applications import mr_workpoint_observation as controller
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);manifest=root/'run_manifest.json';manifest.write_text('{}')
            observation=dict(center_particle_stripe_stage_validation={'status':'incomplete'},physical_source='original_birth')
            materialization={'source_center_state':{'instrument_time_us':123.5},'target_slow_turn_y_mm':340.}
            records={}
            for name,value in [('two_prism_trial_observation.json',observation),('two_prism_trial_materialization.json',materialization)]:
                path=root/name;path.write_text(json.dumps(value));records[name]=file_record(path)
            with patch('msplatform.applications.mr_workpoint_observation.read_trial_observation',return_value={'consumer_projection':{'records':records}}) as selected:
                result=controller.read_stage_observation(manifest)
            selected.assert_called_once_with(manifest,require_target_phase=False)
            self.assertEqual(result['observation'],observation);self.assertEqual(result['materialization'],materialization)
