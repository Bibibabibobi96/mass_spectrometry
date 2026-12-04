"""Public, solver-independent reflectron study analysis and author compilation."""

from contextlib import contextmanager
import copy
import math
import json
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from msplatform.analysis.reflectron_compensation import compare_resolutions, compile_compensated_drive
from msplatform.analysis.reflectron_voltage_fit import compile_fit_parameters


class ReflectronCompensationAnalysisTests(unittest.TestCase):
    def test_retired_compensation_controllers_are_absent(self):
        import importlib.util
        retired = 'msplatform.workflows.oa_candidate.run_compensation'
        try:
            spec = importlib.util.find_spec(retired)
        except ModuleNotFoundError as error:
            self.assertTrue(retired.startswith(error.name + '.'))
        else:
            self.assertIsNone(spec)
        self.assertIsNone(importlib.util.find_spec('msplatform.backends.simion.optimize_reflectron_ring_voltages'))
        self.assertIsNone(importlib.util.find_spec('msplatform.backends.simion.reflectron_response_binding'))

    def test_compensated_drive_changes_only_verified_ring_drives(self):
        study = {"drive": {"groups": {"tof": {
            "reflectron_midgrid": {"kind": "static", "voltage_v": 20.0},
            "reflectron_backplate": {"kind": "static", "voltage_v": 40.0},
            "reflectron_stage1_ring_1": {"kind": "static", "voltage_v": 10.0},
            "reflectron_stage2_ring_1": {"kind": "static", "voltage_v": 30.0}}}},
            "release": {"particle_ids": [1, 2]}}
        fit = {"role": "oatof_reflectron_monotone_axis_field_voltage_fit", "status": "success",
            "fixed_endpoints_V": {"entrance": 0, "midgrid": 20, "backplate": 40, "shield": 0},
            "stage1_count": 1, "stage2_count": 1,
            "baseline_stage1_ring_voltages_V": [10.0], "baseline_stage2_ring_voltages_V": [30.0],
            "stage1_ring_voltages_V": [11.0], "stage2_ring_voltages_V": [31.0]}
        before = copy.deepcopy(study)
        result = compile_compensated_drive(study["drive"], instance_id="tof", fit=fit)
        self.assertEqual(study, before)
        self.assertEqual(study["release"], before["release"])
        groups = result["groups"]["tof"]
        self.assertEqual(groups["reflectron_stage1_ring_1"]["voltage_v"], 11.0)
        self.assertEqual(groups["reflectron_stage2_ring_1"]["voltage_v"], 31.0)
        self.assertEqual(groups["reflectron_midgrid"], before["drive"]["groups"]["tof"]["reflectron_midgrid"])
        for key, bad in (("stage1_ring_voltages_V", [21]), ("baseline_stage2_ring_voltages_V", [29])):
            broken = copy.deepcopy(fit); broken[key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                compile_compensated_drive(study["drive"], instance_id="tof", fit=broken)

    def test_public_compensation_author_copies_current_request_and_preserves_cohort(self):
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.reflectron_compensation import write_compensated_author
        examples = Path(__file__).resolve().parents[2] / "src/msplatform/examples"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author = root / "original.json"
            raw = json.loads((examples / "oa_split_tof_native_small_v1.json").read_text(encoding="utf-8"))
            raw["recording"]["field_interventions"] = [{"id":"compensated","selector":"real"},
                {"id":"ideal_reflectron","selector":"ideal:reflectron.full"}]
            author.write_text(json.dumps(raw), encoding="utf-8")
            original = read_trace_author(author).to_dict()
            groups = original["drive"]["groups"]["tof"]
            fit = {"role": "oatof_reflectron_monotone_axis_field_voltage_fit", "status": "success",
                "fixed_endpoints_V": {"entrance": 0, "shield": 0,
                    "midgrid": groups["reflectron_midgrid"]["voltage_v"],
                    "backplate": groups["reflectron_backplate"]["voltage_v"]}}
            for stage, count in ((1, 10), (2, 5)):
                values = [groups[f"reflectron_stage{stage}_ring_{i}"]["voltage_v"] for i in range(1, count + 1)]
                fit[f"stage{stage}_count"] = count
                fit[f"baseline_stage{stage}_ring_voltages_V"] = values
                fit[f"stage{stage}_ring_voltages_V"] = [values[0] + 1, *values[1:]]
            result = write_compensated_author(author, instance_id="tof", fit=fit, request_name="compensated.json")
            new = read_trace_author(result["request_path"]).to_dict()
            self.assertNotEqual(new["input_id"], original["input_id"])
            self.assertEqual(new["release"], original["release"])
            self.assertEqual(new["resolved_release"], original["resolved_release"])
            self.assertEqual(new["drive"]["clock"], original["drive"]["clock"])
            output = json.loads(Path(result["request_path"]).read_text(encoding="utf-8"))
            self.assertEqual({k:v for k,v in output.items() if k != "drive"},
                             {k:v for k,v in raw.items() if k != "drive"})
            with self.assertRaises(FileExistsError):
                write_compensated_author(author, instance_id="tof", fit=fit, request_name="compensated.json")
            self.assertEqual(json.loads(author.read_text()), raw)
            with self.assertRaises(ValueError):
                write_compensated_author(author, instance_id="tof", fit=fit, request_name="compensated.toml")
            from msplatform.results.artifacts import OpenedArtifact
            from msplatform.applications.native_tracing import compile_simion_model
            from msplatform.applications.reflectron_compensation import prepare_compensated_author
            model_id = compile_simion_model(original).document['model_identity_sha256']
            reference = {"manifest": {"path": str(root / "axis_manifest.json")}, "product_id": "axis"}
            def sample(identity):
                return OpenedArtifact(kind="axis_response_samples", product_id="axis", reference=reference,
                    metadata={"binding": {"model_identity_sha256": identity, "field_reference": {"id": "fixture"}}},
                    records={}, paths={}, producer={})
            @contextmanager
            def guard(_reference, **_kwargs):
                yield selected[0]
            selected = [sample("WRONG")]
            with patch("msplatform.applications.simion_source_admission.guard_simion_native_source", guard), \
                    patch("msplatform.applications.reflectron_response.fit_sampled_axis", return_value=fit):
                with self.assertRaisesRegex(ValueError, "model differs"):
                    prepare_compensated_author(author, selected[0], instance_id="tof", request_name="verified.json",
                        context=SimpleNamespace(workspace=root), artifact_store=object())
                selected[0] = sample(model_id)
                with patch("msplatform.applications.reflectron_compensation.read_trace_author", wraps=read_trace_author) as captured:
                    verified = prepare_compensated_author(author, selected[0], instance_id="tof", request_name="verified.json",
                        context=SimpleNamespace(workspace=root), artifact_store=object())
                self.assertEqual(sum(Path(call.args[0]) == author for call in captured.call_args_list), 1)
                evidence = json.loads(Path(verified["fit_provenance_path"]).read_text(encoding="utf-8"))
                self.assertEqual(evidence["schema_version"], 2)
                self.assertEqual(evidence["original_request"], original)
                self.assertEqual(evidence["original_input_id"], original["input_id"])
                self.assertEqual(evidence["original_model_identity_sha256"], model_id)
                self.assertEqual(evidence["axis_samples_reference"], reference)
                prepared_raw = json.loads(Path(verified["request_path"]).read_text())
                self.assertEqual({k:v for k,v in prepared_raw.items() if k not in {"drive","model_input_sources"}},
                                 {k:v for k,v in raw.items() if k not in {"drive","model_input_sources"}})
                self.assertEqual({k:v for k,v in prepared_raw["model_input_sources"].items() if k != "compensation_provenance"},
                                 raw["model_input_sources"])
                resolved_verified = read_trace_author(verified["request_path"]).to_dict()
                self.assertEqual(resolved_verified["recording"], original["recording"])
                self.assertIn("compensation_provenance.json", resolved_verified["resource_snapshots"])
                provenance_path = Path(verified["fit_provenance_path"])
                provenance_path.write_text("tampered", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "provenance differs"):
                    read_trace_author(verified["request_path"])

    def test_recorded_comparison_requires_complete_observation_and_same_births(self):
        from msplatform.applications import tracing as trace_results
        from msplatform.compute.api import calculate
        from msplatform.compute.reflectron_compensation import ReflectronComparisonRequest
        initial = [{"particle_id": i, "species_id": "ion", "time_s": 0.0, "weight": 1.0} for i in range(1, 21)]
        def recorded(scale):
            return {"execution_status": "succeeded", "data_integrity": {"status": "complete",
                    "detector_observation": {"status": "complete"}}, "initial_states": initial,
                    "metadata": {"frame_id": "frame", "clock": {"basis": "experiment_relative"}},
                    "events": [{"particle_id": i, "event_kind": "detector", "surface_id": "detector",
                                "time_s": (50 + ((i % 7) - 3) * scale) * 1e-6} for i in range(1, 21)]}
        rows = {"before": recorded(1), "after/cases/0000": recorded(0.5), "after/cases/0001": recorded(0.25)}
        class Store:
            def __init__(self, _root): pass
            def run_status(self, _id): return {"publication_status": "ready"}
            def inspect_run(self, run_id): return Path(run_id)
        request = ReflectronComparisonRequest("before", "after", "ion", "detector", 100.0)
        collection = {"summary": {"cases": [{"id": "compensated", "selector": "real"},
                         {"id": "ideal_reflectron", "selector": "ideal:reflectron.full"}]}}
        with patch("msplatform.storage.ArtifactStore", Store), \
             patch.object(trace_results, "inspect_results", return_value=collection), \
             patch("msplatform.results.particle_data.read_particle_data", side_effect=lambda key: rows[Path(key).as_posix()]):
            result = calculate(request, artifact_root="unused")
            self.assertGreater(result["resolution_gain_ratio"], 1)
            ideal_events = rows["after/cases/0001"]["events"]
            rows["after/cases/0001"]["events"] = []
            no_ideal = calculate(request, artifact_root="unused")
            self.assertGreater(no_ideal["resolution_gain_ratio"], 1)
            self.assertIsNone(no_ideal["remaining_gap_ratio_to_ideal_reflectron"])
            rows["after/cases/0001"]["events"] = ideal_events
            saved_events = rows["after/cases/0000"]["events"]
            for count in (0, 1):
                rows["after/cases/0000"]["events"] = saved_events[:count]
                limited = calculate(request, artifact_root="unused")
                self.assertIsNone(limited["resolution_gain_ratio"])
                self.assertEqual(limited["compensated"]["status"], "unavailable")
                self.assertEqual(limited["compensated"]["detected_particles"], count)
            rows["after/cases/0000"]["events"] = saved_events
            rows["after/cases/0000"]["data_integrity"]["detector_observation"]["status"] = "unavailable"
            with self.assertRaisesRegex(ValueError, "complete native detector observation"):
                calculate(request, artifact_root="unused")

    def test_retired_native_author_is_not_selected_for_new_compensation(self):
        from msplatform.applications.reflectron_compensation import write_compensated_author
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            retired = root/"retired.json"
            retired.write_text(json.dumps({"schema_version":2,"study":{"path":"sealed-original.json","sha256":"A"*64}}))
            original = retired.read_bytes()
            with self.assertRaises(ValueError):
                write_compensated_author(retired, instance_id="tof", fit={}, request_name="new.json")
            self.assertFalse((root/"new.json").exists())
            self.assertEqual(retired.read_bytes(), original)

    def test_compensation_author_has_no_aggregate_runner_or_recovery_alias(self):
        import importlib.util
        from msplatform.applications import reflectron_compensation as application
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows.reflectron_compensation"))
        self.assertFalse(hasattr(application, "run_compensation_study"))
        self.assertFalse(hasattr(application, "recover_compensation_stage"))
        from msplatform.analysis import reflectron_compensation as science
        self.assertFalse(hasattr(science, "compile_compensated_study"))

    def test_ideal_full_selector_keeps_axial_selector_distinct(self):
        from msplatform.contracts.field_intervention import resolve_field_selector
        self.assertEqual(resolve_field_selector("ideal:reflectron.ez"), {"A": 0, "D": 0, "S1": 1, "S2": 1})
        self.assertEqual(resolve_field_selector("ideal:reflectron.full"),
                         {"A": 0, "D": 0, "S1": 0, "S2": 0, "S1_FULL": 1, "S2_FULL": 1})
        with self.assertRaises(ValueError):
            resolve_field_selector("ideal:reflectron.full+drift.ez")

    def test_three_arm_resolution_and_unavailable_metrics(self):
        def arms(a, b, c):
            return {name: {"canonical_peak_metrics": {"mass_resolution": value}} for name, value in
                    zip(("baseline", "compensated", "ideal_reflectron"), (a, b, c), strict=True)}
        self.assertEqual(compare_resolutions(arms(10, 15, 20)),
                         {"scientific_result": "resolution_gain", "resolution_gain_ratio": 1.5,
                          "remaining_gap_ratio_to_ideal_reflectron": 0.25})
        self.assertEqual(compare_resolutions(arms(10, 10, 20))["scientific_result"], "no_resolution_gain")
        for values in ((None, 1, 2), (0, 1, 2), (1, math.nan, 2), (1, 2, 0)):
            with self.subTest(values=values):
                result = compare_resolutions(arms(*values))
                self.assertEqual(result["scientific_result"], "INCONCLUSIVE")
                self.assertIsNone(result["resolution_gain_ratio"])
                self.assertIsNone(result["remaining_gap_ratio_to_ideal_reflectron"])

    def test_fit_uses_only_frozen_geometry_and_explicit_regularization(self):
        contract = {"rings": {"stage1_count": 2, "stage2_count": 3},
                    "geometry_mm": {"L_stage1": 25, "L_stage2": 30},
                    "electrodes_V": {"midgrid": 3000, "backplate": 5000}}
        before = copy.deepcopy(contract)
        result = compile_fit_parameters(contract, 0.125)
        self.assertEqual(result, {"stage1_count": 2, "stage2_count": 3, "stage1_length_mm": 25.0,
                                  "stage2_length_mm": 30.0, "midgrid_voltage_v": 3000.0,
                                  "backplate_voltage_v": 5000.0, "regularization": 0.125})
        self.assertEqual(contract, before)
        for changed in (0, -1, 1.5, True):
            invalid = copy.deepcopy(before)
            invalid["rings"]["stage1_count"] = changed
            with self.subTest(count=changed), self.assertRaises(ValueError):
                compile_fit_parameters(invalid, 0.125)
        for changed in (-1, math.nan, math.inf, True):
            with self.subTest(regularization=changed), self.assertRaises(ValueError):
                compile_fit_parameters(before, changed)
        for section, key, invalid_value in (("geometry_mm", "L_stage1", 0),
                                            ("geometry_mm", "L_stage2", math.inf),
                                            ("electrodes_V", "midgrid", math.nan)):
            invalid = copy.deepcopy(before)
            invalid[section][key] = invalid_value
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                compile_fit_parameters(invalid, 0.125)
        del contract["electrodes_V"]["midgrid"]
        with self.assertRaises(KeyError):
            compile_fit_parameters(contract, 0.125)


if __name__ == "__main__":
    unittest.main()
