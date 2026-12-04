from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from tests.contracts.test_support.legacy_plan5_geometry import load_legacy_oatof_resolved
from msplatform.components.single_reflection_oa_tof.design_compilation import EnvelopeReviewRequired
from msplatform.components.single_reflection_oa_tof.split_projection import project_split_component_requests
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.workflows.oa_tof_design.design_inputs import write_candidate as _write_candidate
from msplatform.compute.oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
from msplatform.components.single_reflection_oa_tof.consumer_routing import verify_routing_coverage

from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.candidate_fixtures import (
    CandidateFixtures,
    PROJECT_ROOT,
    REPO_ROOT,
)

write_candidate = partial(_write_candidate, science_root=REPO_ROOT)


class CandidateDesignTests(CandidateFixtures, unittest.TestCase):
    def test_component_proposal_compilation_matches_frozen_workflow_without_mutation(self):
        from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_proposal
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["accelerator_ring_width"]
        values = [{"variable": "accelerator_ring_width", "value": 6.0, "unit": "mm"}]
        expected, report, _ = self.compile(request, values)
        baseline = load_json(PROJECT_ROOT / "config/baseline.json")
        catalog = load_json(PROJECT_ROOT / "config/design_variables.json")
        envelope = load_json(PROJECT_ROOT / "config/optimization_envelope.json")
        proposal = {"values": values}
        before = copy.deepcopy((baseline, proposal, request, catalog, envelope))
        actual, changes, derived = compile_design_proposal(baseline, proposal, request,
                                                          catalog=catalog, envelope=envelope)
        self.assertEqual(actual, expected)
        self.assertEqual(changes, report["changed_variables"])
        self.assertEqual(derived, report["derived_changes"])
        self.assertEqual((baseline, proposal, request, catalog, envelope), before)

    def test_candidate_rejects_missing_or_different_example_opening_source(self):
        with tempfile.TemporaryDirectory() as directory:
            candidate = load_json(self.candidate_run_inputs(Path(directory))[1])
        # Frozen plan5 geometry is a deliberately different historical input,
        # never a current composite author or executable provider.
        example_resolved = load_legacy_oatof_resolved()
        before = copy.deepcopy(candidate)
        self.assertNotEqual(candidate["geometry_mm"], example_resolved["geometry_mm"])
        with self.assertRaisesRegex(ValueError, "explicit mechanical side opening"):
            project_split_component_requests(candidate)
        borrowed = copy.deepcopy(candidate)
        borrowed["mechanical_side_opening"] = example_resolved["mechanical_side_opening"]
        with self.assertRaisesRegex(ValueError, "topology conflicts"):
            project_split_component_requests(borrowed)
        self.assertEqual(candidate, before)

    def test_zero_change_reproduces_formal_baseline_and_resolved_physics(self):
        request = self.base_request()
        request["constraints"] = []
        candidate, report, _ = self.compile(request, [])
        self.assertEqual(candidate, load_json(PROJECT_ROOT / "config" / "baseline.json"))
        self.assertTrue(report["zero_change_reference_reproduction"])
        baseline_out, resolved_out, report_out = self.compile(request, [], write=True)
        formal_resolved = load_json(PROJECT_ROOT / "config" / "resolved_geometry.json")
        self.assertEqual(resolved_out["geometry_mm"], formal_resolved["geometry_mm"])
        self.assertEqual(resolved_out["electrodes_V"], formal_resolved["electrodes_V"])
        self.assertTrue(report_out["zero_change_reference_reproduction"])


    def test_candidate_resolved_publication_is_independent_of_scratch_path(self):
        request = self.base_request()
        request["constraints"] = []
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            request_path = root_path / "design_request.json"
            proposal_path = root_path / "candidate_proposal.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            proposal_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "role": "design_candidate_proposal",
                        "candidate_id": "stable_resolved_identity",
                        "project_id": "single_reflection_oa_tof_mass_analyzer",
                        "request": {
                            "path": str(request_path),
                            "sha256": sha256(request_path),
                        },
                        "values": [],
                    }
                ),
                encoding="utf-8",
            )
            first = write_candidate(proposal_path, root_path / "run_a" / "contracts")[1]
            second = write_candidate(proposal_path, root_path / "run_b" / "contracts")[1]
            self.assertEqual(first.read_bytes(), second.read_bytes())
            inputs = load_json(first)["inputs"]
            self.assertEqual(
                inputs["baseline"], "run_input:candidate_baseline.json"
            )
            self.assertEqual(
                inputs["solver_numerics"],
                "run_input:candidate_solver_numerics.json",
            )
            self.assertNotIn(str(root_path.resolve()), first.read_text(encoding="utf-8"))


    def test_flight_compaction_requires_internal_reoptimization(self):
        request = self.base_request()
        request["design_variables"] = ["flight_length"]
        with self.assertRaisesRegex(ValueError, "stage-2 ring gap"):
            self.compile(request, [{"variable": "flight_length", "value": 300.0, "unit": "mm"}])

        request["design_variables"] = ["flight_length", "reflectron_ring_thickness"]
        candidate, report, _ = self.compile(
            request,
            [
                {"variable": "flight_length", "value": 300.0, "unit": "mm"},
                {"variable": "reflectron_ring_thickness", "value": 2.5, "unit": "mm"},
            ],
        )
        self.assertEqual(candidate["geometry_mm"]["L_flight"], 300.0)
        self.assertLess(candidate["geometry_mm"]["shield_outer_z_max"], 871.8328)
        self.assertTrue(any(item["variable"] == "flight_length" for item in report["changed_variables"]))


    def test_accelerator_variable_can_grow_bidirectionally(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["accelerator_ring_width"]
        candidate, _, _ = self.compile(
            request, [{"variable": "accelerator_ring_width", "value": 6.0, "unit": "mm"}]
        )
        self.assertEqual(candidate["geometry_mm"]["accelerator_ring_width"], 6.0)


    def test_accelerator_length_and_voltage_rederive_focus_without_tof_envelope_block(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["accelerator_stage2_length", "accelerator_grid1_voltage"]
        with self.assertRaisesRegex(ValueError, "time focus"):
            self.compile(
                request,
                [
                    {"variable": "accelerator_stage2_length", "value": 20.0, "unit": "mm"},
                    {"variable": "accelerator_grid1_voltage", "value": 1700.0, "unit": "V"},
                ],
            )
        candidate, resolved, _ = self.compile(
            request,
            [
                {"variable": "accelerator_stage2_length", "value": 20.0, "unit": "mm"},
                {"variable": "accelerator_grid1_voltage", "value": 1900.0, "unit": "V"},
            ],
            write=True,
        )
        geometry = candidate["geometry_mm"]
        accelerator = candidate["geometry_derivation"]["accelerator"]
        self.assertEqual(geometry["L_accel"], 23.0)
        self.assertAlmostEqual(
            geometry["accelerator_grid2_z"] + accelerator["focus_drift_after_grid2_mm"],
            geometry["accelerator_focus_z"],
        )
        self.assertEqual(resolved["geometry_mm"], geometry)


    def test_noninteger_electrode_count_is_rejected(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["reflectron_stage1_electrode_count"]
        with self.assertRaisesRegex(ValueError, "integer"):
            self.compile(request, [{"variable": "reflectron_stage1_electrode_count", "value": 7.5, "unit": "count"}])


    def test_invalid_radial_order_is_rejected(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["reflectron_bore_radius"]
        with self.assertRaisesRegex(ValueError, "radial order"):
            self.compile(request, [{"variable": "reflectron_bore_radius", "value": 320.0, "unit": "mm"}])


    def test_shared_shield_radius_contains_offset_detector(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = [
            "reflectron_bore_radius",
            "reflectron_ring_outer_radius",
            "reflectron_shield_inner_radius",
        ]
        with self.assertRaisesRegex(
            ValueError, "shared flight-tube/reflectron shield inner radius"
        ):
            self.compile(
                request,
                [
                    {"variable": "reflectron_bore_radius", "value": 25.0, "unit": "mm"},
                    {"variable": "reflectron_ring_outer_radius", "value": 60.0, "unit": "mm"},
                    {"variable": "reflectron_shield_inner_radius", "value": 88.0, "unit": "mm"},
                ],
            )


    def test_shared_shield_radius_accepts_exact_transverse_envelope(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = [
            "reflectron_bore_radius",
            "reflectron_ring_outer_radius",
            "reflectron_shield_inner_radius",
        ]
        candidate, _, _ = self.compile(
            request,
            [
                {"variable": "reflectron_bore_radius", "value": 25.0, "unit": "mm"},
                {"variable": "reflectron_ring_outer_radius", "value": 60.0, "unit": "mm"},
                {"variable": "reflectron_shield_inner_radius", "value": 88.8, "unit": "mm"},
            ],
        )
        self.assertEqual(candidate["geometry_mm"]["flight_tube_r"], 88.8)


    def test_larger_tof_requests_envelope_review_instead_of_being_impossible(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["flight_length"]
        with self.assertRaisesRegex(EnvelopeReviewRequired, "NEEDS_ENVELOPE_REVIEW"):
            self.compile(request, [{"variable": "flight_length", "value": 700.0, "unit": "mm"}])


    def test_midgrid_voltage_outside_narrow_envelope_requires_review(self):
        request = self.base_request()
        request["constraints"] = []
        request["design_variables"] = ["reflectron_midgrid_voltage"]
        with self.assertRaisesRegex(EnvelopeReviewRequired, "NEEDS_ENVELOPE_REVIEW"):
            self.compile(
                request,
                [{"variable": "reflectron_midgrid_voltage", "value": 1599.0, "unit": "V"}],
            )


    def test_candidate_generates_nonformal_simion_text_from_frozen_contract(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "prepared"
            generated = prepare_simion_inputs(SimionInputsRequest(
                load_json(PROJECT_ROOT / "config/resolved_geometry.json"), output, 20260713))
            resolved = (output / "simion" / "oatof_resolved.lua").read_text(encoding="utf-8")
            fly2 = (output / "simion" / "oatof_ideal_grounded.fly2").read_text(encoding="utf-8")
            frozen = json.loads(
                (PROJECT_ROOT / "config" / "resolved_geometry.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertIn(frozen["inputs"]["solver_numerics_sha256"], resolved)
            self.assertIn("seed(20260713)", fly2)
            self.assertFalse((output / "simion" / "oatof_ideal_grounded.iob").exists())
            self.assertEqual(set(generated), {"resolved_lua", "program", "fly2"})
            self.assertFalse((output / "candidate_consumption_plan.json").exists())


    def test_nonzero_candidate_routes_one_contract_to_all_consumers(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            candidate = load_json(PROJECT_ROOT / "config" / "resolved_geometry.json")
            candidate["geometry_mm"]["accelerator_ring_width"] = 6.0
            contract_path = root_path / "candidate_resolved_geometry.json"
            contract_path.write_text(json.dumps(candidate), encoding="utf-8")
            generated = prepare_simion_inputs(SimionInputsRequest(
                load_json(contract_path), root_path / "prepared", 20260713))
            program = generated["program"]
            self.assertIn("adjustable accelerator_ring_width_mm=6.0", program.read_text(encoding="utf-8"))


    def test_solidworks_step_import_binds_clean_part_template_temporarily(self):
        source = (REPO_ROOT / "src/msplatform/adapters/solidworks" / "import_step_to_solidworks.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("CLEAN_PART_TEMPLATE", source)
        self.assertIn("SW_DEFAULT_TEMPLATE_PART, str(CLEAN_PART_TEMPLATE)", source)
        self.assertIn("SW_ALWAYS_USE_DEFAULT_TEMPLATES, True", source)
        self.assertIn("SW_DEFAULT_TEMPLATE_PART, original_part_template", source)
        self.assertIn("original_always_use_default_templates", source)
        self.assertIn("step_paths = [path.resolve() for path in step_paths]", source)


    def test_solidworks_bridge_uses_module_context_for_frozen_code_root(self):
        bridge = REPO_ROOT / "src/msplatform/adapters/solidworks/resources/import_step_to_solidworks.m"
        source = bridge.read_text(encoding="utf-8")
        self.assertIn("moduleRoot = resolve_source_root()", source)
        self.assertIn("fullfile(sourceRoot, 'msplatform', 'adapters', 'solidworks')", source)
        self.assertNotIn("resolve_code_root", source)
        self.assertNotIn(".venv", source)
        self.assertIn("OATOF_CANDIDATE_PYTHON_EXECUTABLE", source)
        self.assertNotIn("PYTHONPATH", source)
        self.assertNotIn("setenv(", source)
        self.assertIn("sys.path.insert(0,", source)
        self.assertIn("-I -B -c", source)
        self.assertIn("runpy.run_module", source)

        with tempfile.TemporaryDirectory() as root:
            code_root = Path(root) / "frozen_code"
            solidworks = code_root / "src/msplatform/adapters/solidworks"
            solidworks.mkdir(parents=True)
            for name in ("__init__.py", "import_step_to_solidworks.py", "installation.py"):
                shutil.copy2(REPO_ROOT / "src/msplatform/adapters/solidworks" / name, solidworks / name)
            for package in ("msplatform", "msplatform/adapters"):
                target = code_root / "src" / package / "__init__.py"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("", encoding="utf-8")
            (code_root / "pythoncom.py").write_text("", encoding="utf-8")
            win32com = code_root / "win32com"
            win32com.mkdir()
            (win32com / "__init__.py").write_text("", encoding="utf-8")
            (win32com / "client.py").write_text("", encoding="utf-8")
            working_directory = Path(root) / "outside_frozen_code"
            working_directory.mkdir()
            environment = dict(os.environ)
            environment["PYTHONPATH"] = str(code_root / "src")
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            loader = (
                "import runpy,sys;sys.path.insert(0,"
                + json.dumps(str(code_root / "src"))
                + ");runpy.run_module('msplatform.adapters.solidworks.import_step_to_solidworks',run_name='__main__')"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", loader, "--help"],
                cwd=working_directory,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--manifest", result.stdout)
            self.assertFalse(any(code_root.rglob("__pycache__")))
            self.assertFalse(any(code_root.rglob("*.pyc")))

            interference = Path(root) / "external_same_name"
            foreign = interference / "msplatform/adapters/solidworks"
            foreign.mkdir(parents=True)
            (foreign / "import_step_to_solidworks.py").write_text("raise RuntimeError('foreign module selected')", encoding="utf-8")
            environment["PYTHONPATH"] = os.pathsep.join((str(code_root / "src"), str(interference)))
            environment["PYTHONNOUSERSITE"] = "1"
            program = (
                "import sys; from pathlib import Path; "
                "sys.path.insert(0, sys.argv[2]); "
                "from msplatform.adapters.solidworks import import_step_to_solidworks as bridge; "
                "expected = Path(sys.argv[1]).resolve(); "
                "actual = Path(bridge.__file__).resolve(); "
                "assert actual == expected, (actual, expected); "
                "print('SOLIDWORKS_FROZEN_MODULE=' + str(actual))"
            )
            loaded = subprocess.run(
                [sys.executable, "-I", "-B", "-c", program,
                 str(solidworks / "import_step_to_solidworks.py"), str(code_root / "src")],
                cwd=working_directory,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=20,
            )
            self.assertEqual(loaded.returncode, 0, loaded.stdout + loaded.stderr)
            self.assertIn("SOLIDWORKS_FROZEN_MODULE=", loaded.stdout)


    def test_missing_consumer_route_is_rejected(self):
        consumer_contract = load_json(PROJECT_ROOT / "config" / "candidate_consumers.json")
        variable_catalog = load_json(PROJECT_ROOT / "config" / "design_variables.json")
        del consumer_contract["consumers"]["simion"]
        with self.assertRaisesRegex(ValueError, "candidate consumer routing is incomplete"):
            verify_routing_coverage(consumer_contract, variable_catalog)


    def test_legacy_placeholder_layout_source_is_nonphysical_and_has_fixed_slot_order(self):
        gem = (PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "candidate_layout_placeholder.gem").read_text(encoding="utf-8")
        builder = (PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "build_candidate_layout_placeholders.ps1").read_text(encoding="utf-8")
        self.assertIn("Non-physical PA", gem)
        self.assertNotIn("2240", gem)
        self.assertNotIn("524", gem)
        self.assertIn("flight_tube_ground.pa0', 'reflectron.pa0', 'accelerator.pa0', 'detector_ground.pa0", builder)
        self.assertIn("physical_model = $false", builder)
        self.assertIn("build_candidate_layout_placeholders.lua", builder)


    def _explicit_numerics_proposal(self, root):
        request = self.base_request()
        request.update(constraints=[], design_variables=[])
        request_path = root / "design_request.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        proposal = root / "candidate_proposal.json"
        proposal.write_text(json.dumps(dict(schema_version=1, role="design_candidate_proposal",
            candidate_id="explicit_numerics", project_id="single_reflection_oa_tof_mass_analyzer",
            request=dict(path=str(request_path), sha256=sha256(request_path)), values=[])), encoding="utf-8")
        return proposal

    def test_explicit_solver_numerics_freezes_external_data_without_changing_physics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proposal = self._explicit_numerics_proposal(root)
            external = root / "external data/coarse.json"
            external.parent.mkdir()
            numerics = load_json(PROJECT_ROOT / "config/solver_numerics.json")
            numerics["comsol"].update(routine_reflectron_hmax_mm=80., routine_accelerator_hmax_mm=8.,
                                      fine_output_step_ns=5., field_free_output_step_ns=100.)
            payload = json.dumps(numerics, indent=2).replace("\n", "\r\n").encode("utf-8")
            external.write_bytes(payload)
            baseline, resolved, report = write_candidate(proposal, root / "explicit", solver_numerics_contract=external)
            self.assertEqual(external.read_bytes(), payload)
            frozen = resolved.with_name("candidate_solver_numerics.json")
            self.assertEqual(frozen.read_bytes(), payload)
            document = load_json(resolved)
            self.assertEqual(document["comsol_runtime"], numerics["comsol"])
            self.assertEqual(document["inputs"]["solver_numerics_sha256"], sha256(frozen))
            self.assertEqual(load_json(report)["provenance"]["solver_numerics"], dict(path=str(external.resolve()), sha256=sha256(frozen)))
            self.assertFalse(load_json(report)["zero_change_reference_reproduction"])
            default_baseline, default_resolved, default_report = write_candidate(proposal, root / "default")
            self.assertTrue(load_json(default_report)["zero_change_reference_reproduction"])
            self.assertEqual(baseline.read_bytes(), default_baseline.read_bytes())
            default = load_json(default_resolved)
            for key in ("geometry_mm", "electrodes_V", "particle_source", "coordinate_convention", "validation_target", "particle_count_policy", "rings"):
                self.assertEqual(document[key], default[key])
            self.assertEqual(default_resolved.with_name("candidate_solver_numerics.json").read_bytes(),
                             (PROJECT_ROOT / "config/solver_numerics.json").read_bytes())
            original = resolved.read_bytes()
            external.write_text("{}", encoding="utf-8")
            self.assertEqual(frozen.read_bytes(), payload)
            self.assertEqual(resolved.read_bytes(), original)

    def test_explicit_solver_numerics_keeps_existing_rejection_policies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proposal = self._explicit_numerics_proposal(root)
            original = load_json(PROJECT_ROOT / "config/solver_numerics.json")
            import copy
            for case in ("role", "missing_layer", "solver_steps", "times_to_store"):
                with self.subTest(case=case):
                    document = copy.deepcopy(original)
                    if case == "role":
                        document["role"] = "unrelated_contract"
                    elif case == "missing_layer":
                        document.pop("comsol")
                    else:
                        document["comsol"][case] = "unsupported_policy"
                    path = root / (case + ".json")
                    path.write_text(json.dumps(document), encoding="utf-8")
                    before = path.read_bytes()
                    with self.assertRaises(ValueError):
                        write_candidate(proposal, root / case, solver_numerics_contract=path)
                    self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(FileNotFoundError):
                write_candidate(proposal, root / "missing", solver_numerics_contract=root / "absent.json")
            self.assertFalse((root / "missing").exists())

    def test_direct_design_compilation_and_split_consumer_need_no_proposal_or_native(self):
        from dataclasses import replace
        from unittest.mock import patch
        from msplatform.compute.api import calculate
        from msplatform.compute.oa_design import OaDesignRequest
        from msplatform.applications.oa_design import resolve_oatof_contract_documents as resolve_contract_documents
        baseline = load_json(PROJECT_ROOT / "config/baseline.json")
        catalog = load_json(PROJECT_ROOT / "config/design_variables.json")
        mode = load_json(PROJECT_ROOT / "config/modes/current_design.json")
        numerics = load_json(PROJECT_ROOT / "config/solver_numerics.json")
        numerics["comsol"]["routine_accelerator_hmax_mm"] = 8.
        original = copy.deepcopy((baseline, catalog, mode, numerics))
        request = OaDesignRequest(baseline, catalog, [], mode, numerics)
        with patch("subprocess.Popen", side_effect=AssertionError("design is solver-free")):
            product = calculate(request)
            self.assertEqual(product.resolved_geometry["comsol_runtime"], numerics["comsol"])
            self.assertEqual(product.resolved_geometry, resolve_contract_documents(
                baseline, mode, numerics, input_identity=product.resolved_geometry["inputs"]))
            # The existing static-input consumer uses P without re-running A.
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                resolved_path = root / "resolved.json"
                resolved_path.write_text(json.dumps(product.resolved_geometry), encoding="utf-8")
                before = resolved_path.read_bytes()
                with patch("msplatform.compute.oa_design.compile_design_overrides",
                           side_effect=AssertionError("consumer must reuse resolved design")):
                    with self.assertRaisesRegex(ValueError, "explicit particle source seed"):
                        prepare_simion_inputs(SimionInputsRequest(load_json(resolved_path), root / "rejected", None))
                    outputs = prepare_simion_inputs(SimionInputsRequest(load_json(resolved_path), root / "ready", 73))
                    self.assertTrue(all(path.is_file() for path in outputs.values()))
                self.assertEqual(resolved_path.read_bytes(), before)
                self.assertFalse((root / "rejected").exists())
            # The current two-zone design does not establish split three-zone equivalence.
            with self.assertRaisesRegex(ValueError, "side opening"):
                project_split_component_requests(product.resolved_geometry)
            with self.assertRaisesRegex(ValueError, "unknown design override"):
                calculate(replace(request, overrides=[{"variable": "absent", "unit": "mm", "value": 1}]))
        self.assertEqual((baseline, catalog, mode, numerics), original)
        import importlib.util
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows.oa_candidate.compile_candidate_design"))

    def test_explicit_solver_mesh_and_time_numbers_reject_before_native(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proposal = self._explicit_numerics_proposal(root)
            original = load_json(PROJECT_ROOT / "config/solver_numerics.json")
            import copy
            for key in ("routine_reflectron_hmax_mm", "routine_accelerator_hmax_mm", "convergence_accelerator_hmax_mm",
                        "fine_output_step_ns", "field_free_output_step_ns"):
                for index, value in enumerate((True, False, 0, -1, float("nan"), float("inf"))):
                    with self.subTest(key=key, value=value):
                        document = copy.deepcopy(original)
                        document["comsol"][key] = value
                        source = root / (key + str(index) + ".json")
                        source.write_text(json.dumps(document), encoding="utf-8")
                        with self.assertRaisesRegex(ValueError, "finite positive number"):
                            write_candidate(proposal, root / (key + str(index)), solver_numerics_contract=source)





    def test_explicit_solver_numerics_rejects_unknown_or_noninteger_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proposal = self._explicit_numerics_proposal(root)
            for index, version in enumerate((0, 2, True, 1.0)):
                with self.subTest(version=version):
                    document = load_json(PROJECT_ROOT / "config/solver_numerics.json")
                    document["schema_version"] = version
                    source = root / ("version" + str(index) + ".json")
                    source.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "schema_version"):
                        write_candidate(proposal, root / ("output" + str(index)), solver_numerics_contract=source)


if __name__ == "__main__":
    unittest.main()
