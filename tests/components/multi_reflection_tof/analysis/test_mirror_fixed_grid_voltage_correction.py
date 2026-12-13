from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from msplatform.io.file_identity import file_sha256
from msplatform.components.multi_reflection_tof.mirror_sampled_axis import solve_sampled_l0_slice
from msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction import (
    NATIVE_GAMMA_OPERATOR_ID,
    SAMPLED_GAMMA_OPERATOR_ID,
    _bounded_physical_gate_secant,
    _l1_gamma_operator_id,
    _measured_chord_gamma_root,
    _native_gamma_trace,
    _source_fixed_grid_gamma_trace,
    _source_gamma_operator_id,
    constrained_secant_update,
    decompose_l0_l1_correction,
    rank_one_secant_update,
)
from msplatform.contracts.machine_contracts import ModelContractError
from tests.test_support.retirement import module_is_retired

RUNNER = Path(__file__).resolve().parents[4] / "src/msplatform/applications/resources" / "mirror_fixed_grid_voltage_correction_action.ps1"


class FixedGridVoltageCorrectionTests(unittest.TestCase):
    def test_sampled_mirror_sensitivities_use_the_held_drift_branch_and_authored_stencils(self):
        from msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction import sampled_mirror_sensitivities
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
            AxisFieldResponseBasis, GROUPS, first_mirror_turns, normalized_slopes,
        )
        from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import ResponseBasis
        from msplatform.components.multi_reflection_tof.physical_model import derive_mirror_voltage_bounds
        from msplatform.inputs.mr_physical_model import read_current_physical_model

        model_path = RUNNER.parents[2] / "components/multi_reflection_tof/config/mr_physical_model_v2.json"
        contract = read_current_physical_model(model_path.resolve()).document
        req = contract["mirror"]["theory_requirements"]
        low, high = derive_mirror_voltage_bounds(contract, selected_center_v=4000.)
        voltage = np.array([(a + b) / 2 for a, b in zip(low, high, strict=True)])
        z = np.linspace(-300., 300., 31)
        ez = np.zeros((len(z), 4))
        ez[:, 3] = -z
        axis = AxisFieldResponseBasis(z, ez, 1e4)
        sample = ResponseBasis(np.array([-5., 5.]), z, np.zeros((2, len(z), 4)),
            np.zeros((2, len(z), 4, 3)), np.zeros((2, len(z)), dtype=bool),
            1e4, req["real_3d_l0_voltage_family_profile"]["axis_probe_y_mm"])
        energies = (3900., 4000., 4100.)
        turns = [first_mirror_turns(axis.potential(voltage), energy) for energy in energies]
        fit = dict(energies_v=energies, derivative_step_v=.75, jacobian_relative_step=1e-5,
                   bounds=dict(zip(GROUPS, zip(low, high, strict=True), strict=True)))
        controls = dict(voltages_v=voltage, fit_options=fit, turning_points_mm=turns,
                        turning_bands_mm=((-250., -35.), (35., 250.)))
        observed = []
        coefficient = np.array([1e-6, 2e-6, 3e-6, 4e-6])

        def gamma(basis, volts, **probes):
            self.assertIs(basis, sample)
            self.assertEqual(volts[0], 0.)
            self.assertEqual(probes["nominal_energy_v"], 4000.)
            self.assertEqual(probes["largest_scale"], max(req["l1_screen_profile"]["probe_convergence_scale_factors"]))
            observed.append(np.array(volts[1:]))
            return dict(objective_mean_trace_half=float(np.dot(coefficient, volts[1:])),
                        directional_stability_margin=[.6, .7])

        with patch("msplatform.components.multi_reflection_tof.mirror_sampled_l1._gamma_sample", side_effect=gamma):
            result = sampled_mirror_sensitivities(contract, axis, sample, **controls)
        self.assertEqual(len(observed), 9)
        np.testing.assert_array_equal(observed[0], voltage)
        np.testing.assert_array_equal(np.array(observed[2::2]) - np.array(observed[1::2]), np.eye(4))
        np.testing.assert_allclose(result["gamma_trace_half_gradient_per_v"], coefficient, rtol=1e-9)
        np.testing.assert_allclose(result["slope_jacobian_per_v2"], np.column_stack([
            (np.array(normalized_slopes(axis, voltage + d, energies, .75))
             - np.array(normalized_slopes(axis, voltage - d, energies, .75))) / (2 * d[i])
            for i, d in enumerate(np.diag(1e-5 * np.maximum(np.abs(voltage), 1.)))]), rtol=1e-12)
        with self.assertRaisesRegex(ModelContractError, "matching axial and transverse"):
            sampled_mirror_sensitivities(contract, axis, None, **controls)
        with self.assertRaisesRegex(ModelContractError, "selected drift turns"):
            sampled_mirror_sensitivities(contract, axis, sample, **dict(controls,
                turning_points_mm=[(left - .25, right) for left, right in turns]))
        with self.assertRaisesRegex(ModelContractError, "authored voltage rails"):
            sampled_mirror_sensitivities(contract, axis, sample, **dict(controls, voltages_v=low))
        with (patch("msplatform.components.multi_reflection_tof.mirror_sampled_l1._gamma_sample",
                    return_value=dict(objective_mean_trace_half=0., directional_stability_margin=[0., .7])),
              self.assertRaisesRegex(ModelContractError, "transverse stability margin")):
            sampled_mirror_sensitivities(contract, axis, sample, **controls)

    def test_retired_standalone_modules_are_unavailable(self) -> None:
        for name in ("mirror_fixed_grid_voltage_correction", "mirror_fixed_grid_voltage_point"):
            with self.subTest(name=name):
                self.assertTrue(module_is_retired("msplatform.workflows.mr_design." + name))

    def test_correction_selects_a_unique_manifest_bound_input_without_name_fallback(self) -> None:
        from contextlib import ExitStack
        from msplatform.applications.mr_analysis import _hold_correction_input
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "inputs").mkdir()
            manifest = root / "run_manifest.json"
            current = root / "inputs/mr_physical_model_v2.json"
            recorded = root / "inputs/simion_candidate_two_zone.json"
            basis = root / "inputs/basis.csv"
            current.write_bytes(b"canonical source")
            recorded.write_bytes(b"sealed historical source")
            basis.write_bytes(b"frozen basis")
            inputs = {
                "physical_model": file_record(current, "required_evidence"),
                "frozen_model": file_record(recorded),
                "basis": file_record(basis, "lightweight_optional"),
            }

            def write_manifest():
                manifest.write_text(json.dumps({"inputs": inputs, "outputs": [file_record(basis)]}), encoding="utf-8")

            write_manifest()
            with ExitStack() as holds:
                for name, path in (("physical_model", current), ("frozen_model", recorded)):
                    record = _hold_correction_input(holds, manifest, expected_sha256=inputs[name]["sha256"])
                    self.assertEqual(Path(record["path"]), path)
                    self.assertEqual(record["retention_role"], "required_evidence")
                record = _hold_correction_input(holds, manifest, relative="inputs/../inputs/basis.csv")
                self.assertEqual(Path(record["path"]), basis)
                self.assertEqual(record["retention_role"], "lightweight_optional")

            historical_digest = inputs.pop("frozen_model")["sha256"]
            inputs.pop("basis")
            outside = root / "recorded.json"
            outside.write_bytes(recorded.read_bytes())
            inputs["outside"] = file_record(outside)
            write_manifest()
            for selector in ({"expected_sha256": historical_digest}, {"relative": "inputs/basis.csv"}):
                with self.subTest(selector=selector), ExitStack() as holds:
                    with self.assertRaisesRegex(ValueError, "exactly one manifest-bound"):
                        _hold_correction_input(holds, manifest, **selector)
            self.assertEqual(recorded.read_bytes(), b"sealed historical source")

            other = root / "inputs/another_model.json"
            other.write_bytes(current.read_bytes())
            inputs["unrelated_duplicate"] = file_record(other)
            write_manifest()
            with ExitStack() as holds, self.assertRaisesRegex(ValueError, "exactly one manifest-bound"):
                _hold_correction_input(holds, manifest, expected_sha256=inputs["physical_model"]["sha256"])

            del inputs["unrelated_duplicate"]
            inputs["physical_model"]["retention_role"] = "solver_native_binary"
            write_manifest()
            with ExitStack() as holds, self.assertRaisesRegex(ValueError, "incompatible retention_role"):
                _hold_correction_input(holds, manifest, expected_sha256=inputs["physical_model"]["sha256"])

    def test_application_dispatches_the_bound_fixed_model_and_input_basis(self) -> None:
        from contextlib import contextmanager
        from msplatform.applications import mr_analysis
        from msplatform.inputs.mr_operations import FixedGridVoltageCorrectionRequest
        from msplatform.io.manifest_records import file_record, verify_record

        @contextmanager
        def verified_bytes(path, *, expected_bytes, expected_sha256):
            verify_record("software source", dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256))
            yield

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()

            def make_run(name, inputs, outputs):
                run = root / name
                (run / "inputs").mkdir(parents=True)
                (run / "results").mkdir()
                for path, content in inputs.items():
                    (run / "inputs" / path).write_bytes(content)
                for path, content in outputs.items():
                    (run / "results" / path).write_text(json.dumps(content), encoding="utf-8")
                manifest = run / "run_manifest.json"
                manifest.write_text(json.dumps({
                    "status": "success", "run_id": name,
                    "inputs": {name: file_record(run / "inputs" / name) for name in inputs},
                    "outputs": [file_record(run / "results" / name) for name in outputs],
                }), encoding="utf-8")
                return run, manifest

            coarse, coarse_manifest = make_run("coarse", dict.fromkeys((
                "real_3d_mirror_l0_voltage_family.json", "real_3d_mirror_axis_response_basis.csv",
                "real_3d_mirror_l1_response_basis.csv", "mirror_l1_response_sampling_plan.json",
            ), b"scientific input"), {"real_3d_mirror_l1_continuous_refinement.json": {}})
            fixed_model = b"frozen model bytes, never copied as current"
            from hashlib import sha256
            fixed, _ = make_run("fixed", {"earlier_model.json": fixed_model}, {
                "mirror_period_probe_contract.json": {}, "mirror_real_field_period_comparison.json": {},
                "fixed_operating_field_l1.json": {"inputs": {"project_contract_sha256": sha256(fixed_model).hexdigest()}},
            })
            request = FixedGridVoltageCorrectionRequest(coarse, fixed)
            with patch("msplatform.execution.stage_sources.guarded_file_identity", side_effect=verified_bytes), \
                 patch.object(mr_analysis, "_submit", return_value="submitted") as submit:
                self.assertEqual(mr_analysis.fixed_grid_voltage_correction(request), "submitted")
                _, _, _, arguments, records, _ = submit.call_args.args
                self.assertEqual(Path(arguments["FixedPhysicalModelPath"]), fixed / "inputs/earlier_model.json")
                self.assertEqual(Path(arguments["PhysicalModelPath"]).name, "mr_physical_model_v2.json")
                self.assertTrue(any(Path(item["path"]).name == "real_3d_mirror_l1_response_basis.csv" for item in records))
                self.assertEqual((fixed / "inputs/earlier_model.json").read_bytes(), fixed_model)
                submit.reset_mock()
                manifest = json.loads(coarse_manifest.read_text())
                manifest["outputs"].append(manifest["inputs"].pop("real_3d_mirror_l1_response_basis.csv"))
                coarse_manifest.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "exactly one manifest-bound"):
                    mr_analysis.fixed_grid_voltage_correction(request)
                submit.assert_not_called()

    def test_packaged_correction_uses_bound_models_and_source_result(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertNotIn("simion_candidate_two_zone.json", source)
        for option, binding in (
            ("--fixed-project-contract", "$fixedPhysicalModelPath"),
            ("--secant-project-contract", "$secantPhysicalModelPath"),
            ("--source-correction", "$sourceCorrectionResult"),
            ("--gamma-gradient-source", "$gammaGradientSourcePath"),
        ):
            self.assertIn(f"'{option}', {binding}", source)
        self.assertIn("Join-Path $inputDir 'mr_physical_model_v2.json'", source)
        self.assertIn("physical_model = $contract", source)

    def test_managed_analysis_action_rejects_missing_sources_without_output(self) -> None:
        from msplatform.applications.mr_fixed_grid_correction import execute

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "result.json"
            argv = []
            for name in ("refinement", "family", "axis-basis", "l1-basis", "sampling-plan",
                         "fixed-probe-contract", "fixed-period", "fixed-l1",
                         "fixed-project-contract", "project-contract"):
                argv.extend(["--" + name, str(root / (name + ".json"))])
            argv.extend(["--output", str(output)])
            with self.assertRaises((ModelContractError, FileNotFoundError)):
                execute(argv)
            self.assertFalse(output.exists())

    def test_managed_analysis_action_preserves_proposal_status(self) -> None:
        from msplatform.applications.mr_fixed_grid_correction import execute
        from msplatform.components.multi_reflection_tof import fixed_grid_voltage_correction

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "result.json"
            argv = []
            names = ("refinement", "family", "axis-basis", "l1-basis", "sampling-plan",
                     "fixed-probe-contract", "fixed-period", "fixed-l1",
                     "fixed-project-contract", "project-contract")
            for name in names:
                argv.extend(["--" + name, str(root / (name + ".json"))])
            argv.extend(["--output", str(output)])
            proposal = {"status": "no_local_gamma_bracket__additional_fixed_grid_secant_required",
                        "proposed_mirror_voltages_v": None}
            with patch.object(fixed_grid_voltage_correction, "build_correction_proposal",
                              return_value=proposal) as calculation:
                self.assertEqual(execute(argv), 0)
                self.assertEqual(json.loads(output.read_text(encoding="utf-8")), proposal)
                self.assertNotIn("output_path", calculation.call_args.kwargs)
                self.assertEqual(calculation.call_args.kwargs["refinement_path"], root / "refinement.json")
                original = output.read_bytes()
                with self.assertRaises(FileExistsError):
                    execute(argv)
                self.assertEqual(output.read_bytes(), original)

    def test_runner_is_an_action_without_legacy_run_ownership(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[Parameter(Mandatory)][string]$PackagePath", source)
        for token in (
            "New-RunPackage", "Enter-ArtifactWorkflowCapacitySession",
            "Update-ArtifactWorkflowCapacitySession", "Exit-ArtifactWorkflowCapacitySession",
            "Apply-RunArtifactRetention", "Write-VerifiedRunManifest", "Complete-FailedRun",
        ):
            self.assertNotIn(token, source)

    def test_measured_chord_gamma_root_stays_between_physical_l0_endpoints(self) -> None:
        proposal, slopes, fraction = _measured_chord_gamma_root(
            base_voltages=np.asarray([1.0, 2.0, 3.0, 4.0]),
            secant_voltages=np.asarray([2.0, 4.0, 6.0, 8.0]),
            base_slopes=np.asarray([4e-8, -2e-8, 1e-8]),
            secant_slopes=np.asarray([5e-8, 1e-8, -3e-8]),
            base_gamma=-0.25,
            secant_gamma=0.75,
            slope_gate=5e-8,
            lower_bounds=np.zeros(4),
            upper_bounds=np.full(4, 10.0),
        )
        self.assertEqual(fraction, 0.25)
        np.testing.assert_allclose(proposal, [1.25, 2.5, 3.75, 5.0])
        np.testing.assert_allclose(slopes, [4.25e-8, -1.25e-8, 0.0])

    def test_secant_base_uses_the_source_corrections_frozen_gamma_operator(self) -> None:
        source = {"fixed_grid_mean_directional_trace_half": -4.12e-4}
        self.assertEqual(_source_fixed_grid_gamma_trace(source), -4.12e-4)
        with self.assertRaisesRegex(ModelContractError, "authoritative"):
            _source_fixed_grid_gamma_trace({})

    @staticmethod
    def operator_source(operator: str, *, chord: bool = False) -> dict:
        if chord:
            inputs = {
                "source_correction_sha256": "1" * 64,
                "base_l1_sha256": "2" * 64,
                "secant_l1_sha256": "3" * 64,
                "secant_l1_probe_sha256": "4" * 64 if operator == NATIVE_GAMMA_OPERATOR_ID else None,
            }
            status = "secant_proposal_only__independent_fixed_grid_validation_required"
        else:
            inputs = {"fixed_l1_sha256": "1" * 64}
            if operator == NATIVE_GAMMA_OPERATOR_ID:
                inputs.update(native_l1_sha256="A" * 64, native_l1_probe_sha256="b" * 64)
            status = "no_local_gamma_bracket__additional_fixed_grid_secant_required"
        return {"fixed_grid_gamma_operator_id": operator, "status": status, "inputs": inputs}

    def test_gamma_operator_identity_is_explicit_and_matches_producer_shape(self) -> None:
        for operator in (NATIVE_GAMMA_OPERATOR_ID, SAMPLED_GAMMA_OPERATOR_ID):
            for status in (
                "no_local_gamma_bracket__additional_fixed_grid_secant_required",
                "gamma_root_outside_local_trust_region__additional_fixed_grid_secant_required",
                "proposal_only__independent_fixed_grid_validation_required",
            ):
                source = self.operator_source(operator)
                source["status"] = status
                with self.subTest(operator=operator, status=status):
                    self.assertEqual(_source_gamma_operator_id(source), operator)
            with self.subTest(operator=operator, chord=True):
                self.assertEqual(_source_gamma_operator_id(self.operator_source(operator, chord=True)), operator)

    def test_gamma_operator_rejects_missing_partial_conflicting_and_invalid_identity(self) -> None:
        sampled = self.operator_source(SAMPLED_GAMMA_OPERATOR_ID)
        native = self.operator_source(NATIVE_GAMMA_OPERATOR_ID)
        cases = []
        for value in (None, "unknown", {}, []):
            source = copy.deepcopy(sampled)
            source["fixed_grid_gamma_operator_id"] = value
            cases.append(source)
        source = copy.deepcopy(sampled)
        del source["fixed_grid_gamma_operator_id"]
        cases.extend((source, {"inputs": {}}, {"inputs": {"native_l1_sha256": "A" * 64}}))
        for key in ("native_l1_sha256", "native_l1_probe_sha256"):
            source = copy.deepcopy(native)
            del source["inputs"][key]
            cases.append(source)
            for value in (None, "", "A", "g" * 64, 5):
                source = copy.deepcopy(native)
                source["inputs"][key] = value
                cases.append(source)
            source = copy.deepcopy(sampled)
            source["inputs"][key] = None
            cases.append(source)
        source = copy.deepcopy(native)
        source["fixed_grid_gamma_operator_id"] = SAMPLED_GAMMA_OPERATOR_ID
        cases.append(source)
        for operator, value in ((NATIVE_GAMMA_OPERATOR_ID, None), (SAMPLED_GAMMA_OPERATOR_ID, "A" * 64)):
            source = self.operator_source(operator, chord=True)
            source["inputs"]["secant_l1_probe_sha256"] = value
            cases.append(source)
        source = self.operator_source(SAMPLED_GAMMA_OPERATOR_ID, chord=True)
        del source["inputs"]["secant_l1_probe_sha256"]
        cases.append(source)
        source = self.operator_source(NATIVE_GAMMA_OPERATOR_ID, chord=True)
        source["inputs"]["native_l1_sha256"] = "A" * 64
        cases.append(source)
        for key in ("source_correction_sha256", "base_l1_sha256", "secant_l1_sha256"):
            source = self.operator_source(NATIVE_GAMMA_OPERATOR_ID, chord=True)
            source["inputs"][key] = "not-a-sha256"
            cases.append(source)
        source = copy.deepcopy(sampled)
        source["inputs"]["fixed_l1_sha256"] = None
        cases.append(source)
        source = copy.deepcopy(sampled)
        source["status"] = "unknown"
        cases.append(source)
        for index, source in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ModelContractError):
                _source_gamma_operator_id(source)

    def test_powershell_endpoint_selection_uses_python_classifier_and_propagates_failure(self) -> None:
        repo = RUNNER.parents[4]
        with tempfile.TemporaryDirectory(prefix="gamma-operator-") as directory:
            root = Path(directory)
            results = root / "results"
            results.mkdir()
            for name in ("native_transverse_l1.json", "native_transverse_l1_probe_contract.json",
                         "fixed_operating_field_l1.json"):
                (results / name).write_text("{}", encoding="utf-8")
            invalid = self.operator_source(SAMPLED_GAMMA_OPERATOR_ID)
            del invalid["fixed_grid_gamma_operator_id"]
            partial = self.operator_source(NATIVE_GAMMA_OPERATOR_ID)
            del partial["inputs"]["native_l1_probe_sha256"]
            sources = [self.operator_source(SAMPLED_GAMMA_OPERATOR_ID),
                       self.operator_source(NATIVE_GAMMA_OPERATOR_ID), invalid, partial]
            paths = []
            for index, source in enumerate(sources):
                run = root / f"source_{index}"
                path = run / "results/fixed_grid_multifidelity_voltage_correction.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(source), encoding="utf-8")
                paths.append(str(run))
            request = root / "request.json"
            request.write_text(json.dumps(paths), encoding="utf-8")
            script = root / "select.ps1"
            script.write_text(r'''param($Runner,$Python,$RequestPath,$Secant)
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Runner parse failed'}
$functions=@($ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Resolve-FixedGridSecantL1Inputs'},$true))
if($functions.Count-ne1){throw 'One actual endpoint selector required'}
. ([scriptblock]::Create($functions[0].Extent.Text))
$callers=@($ast.FindAll({param($node) $node -is [System.Management.Automation.Language.IfStatementAst] -and $node.Extent.Text.Contains('$secantInputs = Resolve-FixedGridSecantL1Inputs')},$true))
if($callers.Count-ne1){throw 'One actual selector-to-argv call site required'}
$rows=@(foreach($path in (Get-Content -LiteralPath $RequestPath -Raw|ConvertFrom-Json)){
 $sourceCorrection=$path;$sourceCorrectionResult=Join-Path $path 'results/fixed_grid_multifidelity_voltage_correction.json';$secantFixed=$Secant;$arguments=@('unchanged-prefix')
 try {
  . ([scriptblock]::Create($callers[0].Extent.Text))
  @{ok=$true;arguments=@($arguments)}
 } catch {@{ok=$false;message=$_.Exception.Message;arguments=@($arguments)}}
})
$rows|ConvertTo-Json -Depth 10
''', encoding="utf-8")
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(script), str(RUNNER), sys.executable, str(request), str(root)],
                cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False,
                timeout=120,  # Four pure classifier imports plus one pwsh startup; no solver.

            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(result.stdout)
            self.assertEqual(len(rows), 4)
            for index, filename in ((0, "fixed_operating_field_l1.json"), (1, "native_transverse_l1.json")):
                self.assertTrue(rows[index]["ok"])
                arguments = rows[index]["arguments"]
                self.assertEqual(arguments[0], "unchanged-prefix")
                self.assertEqual(arguments.count("--secant-l1"), 1)
                self.assertEqual(Path(arguments[arguments.index("--secant-l1") + 1]), results / filename)
                self.assertEqual(Path(arguments[arguments.index("--source-correction") + 1]),
                                 Path(paths[index]) / "results/fixed_grid_multifidelity_voltage_correction.json")
            self.assertNotIn("--secant-l1-probe", rows[0]["arguments"])
            native_arguments = rows[1]["arguments"]
            self.assertEqual(native_arguments.count("--secant-l1-probe"), 1)
            self.assertEqual(Path(native_arguments[native_arguments.index("--secant-l1-probe") + 1]),
                             results / "native_transverse_l1_probe_contract.json")
            for row in rows[2:]:
                self.assertFalse(row["ok"])
                self.assertEqual(row["arguments"], ["unchanged-prefix"])
                self.assertIn("Source gamma operator validation failed before endpoint selection", row["message"])

    def test_gamma_operator_classifier_fails_closed_on_mixed_endpoint(self) -> None:
        native = {"role": "mrtof_native_simion_transverse_l1_analysis"}
        sampled = {"role": "mrtof_fixed_operating_field_l1_analysis"}
        self.assertEqual(_l1_gamma_operator_id(native, True), NATIVE_GAMMA_OPERATOR_ID)
        self.assertEqual(_l1_gamma_operator_id(sampled, False), SAMPLED_GAMMA_OPERATOR_ID)
        with self.assertRaisesRegex(ModelContractError, "requires its frozen probe"):
            _l1_gamma_operator_id(native, False)
        with self.assertRaisesRegex(ModelContractError, "cannot carry a native probe"):
            _l1_gamma_operator_id(sampled, True)
        for endpoint in ({}, {"role": "unknown"}):
            for has_probe in (False, True):
                with self.subTest(endpoint=endpoint, has_probe=has_probe), self.assertRaisesRegex(
                    ModelContractError, "role is unsupported",
                ):
                    _l1_gamma_operator_id(endpoint, has_probe)

    def test_diagnostic_secant_shrinks_to_the_physical_l0_gate(self) -> None:
        voltage, slopes, delta_e, shrink_count = _bounded_physical_gate_secant(
            source_voltages=np.zeros(4),
            tangent_per_e=np.asarray([4.0, 0.0, 0.0, 1.0]),
            direction=1.0,
            initial_e_step_v=0.5,
            shrink_factor=0.5,
            maximum_shrinks=3,
            lower_bounds_v=np.full(4, -10.0),
            upper_bounds_v=np.full(4, 10.0),
            maximum_voltage_step_v=10.0,
            slope_gate_per_v=5e-8,
            slope_model=lambda trial: np.asarray([4e-8 + abs(trial[3]) * 4e-8, 0.0, 0.0]),
        )
        self.assertEqual(shrink_count, 1)
        self.assertEqual(delta_e, 0.25)
        np.testing.assert_allclose(voltage, [1.0, 0.0, 0.0, 0.25])
        self.assertAlmostEqual(float(np.max(np.abs(slopes))), 5e-8)

    def test_independent_corrected_l0_slice_closes_three_equations(self) -> None:
        def linear_slopes(_basis, voltages, _energies, _step):
            return np.asarray(voltages[:3], dtype=float) - np.asarray([1.0, -2.0, 3.0])

        with patch(
            "msplatform.components.multi_reflection_tof."
            "mirror_sampled_axis.normalized_slopes",
            side_effect=linear_slopes,
        ):
            trial = solve_sampled_l0_slice(
                object(), (3900.0, 4000.0, 4100.0), 1.0, np.zeros(3),
                np.full(4, -10.0), np.full(4, 10.0), np.zeros(3),
                1e-4, 1e-12, 120, 1e-10, 4.0,
            )
        np.testing.assert_allclose(trial, [1.0, -2.0, 3.0, 4.0], atol=1e-10)

    def test_native_l1_trace_requires_the_frozen_native_probe_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe_path = root / "native_probe.json"
            probe_path.write_text(json.dumps({
                "role": "mrtof_native_simion_transverse_l1_probe",
                "status": "prepared",
                "nominal_energy_ev": 4000.0,
            }), encoding="utf-8")
            probe = json.loads(probe_path.read_text(encoding="utf-8"))
            probe["_path"] = str(probe_path)
            native = {
                "role": "mrtof_native_simion_transverse_l1_analysis",
                "status": "native_l1_diagnostic_complete",
                "source_native_l1_probe_contract_sha256": file_sha256(probe_path),
                "nominal_energy_ev": 4000.0,
                "directions": {
                    "-1": {"stable": True, "trace_half": -0.001},
                    "1": {"stable": True, "trace_half": 0.003},
                },
            }
            self.assertAlmostEqual(_native_gamma_trace(native, probe, 4000.0), 0.001)
            native["source_native_l1_probe_contract_sha256"] = "0" * 64
            with self.assertRaisesRegex(ModelContractError, "identity"):
                _native_gamma_trace(native, probe, 4000.0)

    def test_l0_is_closed_before_l1_moves_along_null_space(self) -> None:
        jacobian = np.array([
            [1.0, 0.0, 0.0, 1.0],
            [0.0, 2.0, 0.0, -1.0],
            [0.0, 0.0, 4.0, 0.5],
        ])
        gamma = np.array([0.5, -0.25, 0.75, 1.0])
        slopes = np.array([0.1, -0.2, 0.3])
        trace = -0.4
        result = decompose_l0_l1_correction(jacobian, gamma, slopes, trace)
        delta = np.asarray(result["voltage_correction_v"])
        np.testing.assert_allclose(slopes + jacobian @ delta, 0.0, atol=1e-12)
        self.assertAlmostEqual(trace + float(gamma @ delta), 0.0, places=12)
        self.assertEqual(result["l0_jacobian_rank"], 3)
        self.assertEqual(result["l0_family_nullity"], 1)
        self.assertEqual(result["augmented_jacobian_rank"], 4)

    def test_rank_deficient_l0_fails_closed(self) -> None:
        with self.assertRaisesRegex(ModelContractError, "rank three"):
            decompose_l0_l1_correction(
                [[1.0, 0.0, 0.0, 0.0]] * 3,
                [0.0, 0.0, 0.0, 1.0],
                [0.0, 0.0, 0.0],
                0.0,
            )

    def test_gamma_stationary_on_l0_family_fails_closed(self) -> None:
        jacobian = np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ])
        with self.assertRaisesRegex(ModelContractError, "stationary"):
            decompose_l0_l1_correction(
                jacobian,
                [1.0, 1.0, 1.0, 0.0],
                [0.0, 0.0, 0.0],
                0.1,
            )

    def test_rank_one_secant_update_satisfies_matrix_chord(self) -> None:
        jacobian = np.array([
            [1.0, 2.0, 0.0, -1.0],
            [0.0, 1.0, 3.0, 0.5],
            [2.0, 0.0, -1.0, 1.0],
        ])
        step = np.array([2.0, -1.0, 0.5, 3.0])
        observed = np.array([0.25, -0.5, 1.5])
        updated = rank_one_secant_update(jacobian, step, observed)
        np.testing.assert_allclose(updated @ step, observed, atol=1e-12)
        self.assertEqual(np.linalg.matrix_rank(updated), 3)

    def test_rank_one_secant_update_supports_gradient(self) -> None:
        gradient = np.array([1.0, -2.0, 0.5, 4.0])
        step = np.array([1.0, 2.0, -1.0, 0.25])
        updated = rank_one_secant_update(gradient, step, np.asarray(0.75))
        self.assertAlmostEqual(float(updated @ step), 0.75, places=12)

    def test_rank_one_secant_update_rejects_zero_chord(self) -> None:
        with self.assertRaisesRegex(ModelContractError, "zero"):
            rank_one_secant_update(np.eye(3, 4), np.zeros(4), np.ones(3))

    def test_constrained_update_preserves_first_chord_and_adds_second(self) -> None:
        jacobian = np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ])
        first = np.array([1.0, 2.0, 0.0, 0.0])
        second = np.array([0.5, -1.0, 2.0, 1.0])
        first_response = jacobian @ first
        second_response = np.array([0.2, -0.3, 0.4])
        updated = constrained_secant_update(
            jacobian, [first], second, second_response,
        )
        np.testing.assert_allclose(updated @ first, first_response, atol=1e-12)
        np.testing.assert_allclose(updated @ second, second_response, atol=1e-12)

    def test_constrained_update_rejects_redundant_direction(self) -> None:
        with self.assertRaisesRegex(ModelContractError, "no independent"):
            constrained_secant_update(
                np.eye(3, 4), [[1.0, 0.0, 0.0, 0.0]],
                [2.0, 0.0, 0.0, 0.0], [1.0, 2.0, 3.0],
            )

    def test_constrained_update_preserves_two_chords_and_adds_third(self) -> None:
        jacobian = np.array([
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ])
        first = np.array([1.0, 0.5, 0.0, 0.0])
        second = np.array([0.0, 1.0, 2.0, 0.0])
        third = np.array([0.25, -0.5, 1.0, 2.0])
        first_response = jacobian @ first
        second_response = jacobian @ second
        third_response = np.array([-0.2, 0.4, 0.7])
        updated = constrained_secant_update(
            jacobian, [first, second], third, third_response,
        )
        np.testing.assert_allclose(updated @ first, first_response, atol=1e-12)
        np.testing.assert_allclose(updated @ second, second_response, atol=1e-12)
        np.testing.assert_allclose(updated @ third, third_response, atol=1e-12)


if __name__ == "__main__":
    unittest.main()
