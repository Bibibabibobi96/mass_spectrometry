from __future__ import annotations
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts

import unittest
import csv
import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np

from msplatform.applications.oa_source_assessment import assess_source, compare_source_conditions
from msplatform.inputs.oa_source_assessment import OaSourceAssessmentRequest, OaSourceConditionComparisonRequest
from msplatform.results.oa_source_assessment import hold_historical_source_receipt, hold_historical_receipt_facts
from msplatform.storage import ArtifactStore
from msplatform.compute.api import calculate
from msplatform.io.manifest_records import file_record
from msplatform.assembly.models.oa_tof.conditional_focusability import (
    FocusabilityProblem,
    assess_source_condition,
    choose_detector_blind_model,
    evaluate_focusability,
    fit_source_condition_model,
    stack_focusability_problems,
)
from msplatform.results.oa_pre_pulse_source import load_frozen_pre_pulse_source

from msplatform.assembly.models.oa_tof.axial_focusability import (
    AxialFocusDesign,
    AxialFocusSource,
    _target_gates,
    evaluate_axial_source_focusability,
)
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource,
    OuterGeometry,
)
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import (
    InnerSolution,
    ReflectronGeometry,
)


class Paper1FocusabilityTest(unittest.TestCase):
    def test_j3_revised_gate_does_not_smuggle_in_failed_j2_comparison(self) -> None:
        base = {
            "independent_g_derivative_le_1_percent": True,
            "G_step_platform_le_1_percent": True,
            "direction_spearman_ge_0p7": True,
            "direction_bootstrap_lower_gt_zero": True,
            "two_zone_is_zero_control_reference": True,
        }
        self.assertTrue(
            all(
                _target_gates(
                    target="additional_control_direction",
                    base_gates=base,
                    source_distribution_beats_simple_baselines=False,
                ).values()
            )
        )
        self.assertFalse(
            all(
                _target_gates(
                    target="source_weighted_focus_prediction",
                    base_gates=base,
                    source_distribution_beats_simple_baselines=False,
                ).values()
            )
        )

    def test_assignment_is_deterministic_and_exhaustive(self) -> None:
        first = assign_detector_blind_cohorts(range(1, 101), salt="paper1-v1")
        second = assign_detector_blind_cohorts(range(1, 101), salt="paper1-v1")
        self.assertEqual(first, second)
        self.assertEqual({item.role for item in first}, {"development", "validation", "optimization", "locked_test"})

    def test_assignment_accepts_an_explicit_detector_blind_partition(self) -> None:
        partition = (
            ("development", 0.40),
            ("validation", 0.55),
            ("optimization", 0.65),
            ("locked_test", 1.00),
        )
        assigned = assign_detector_blind_cohorts(
            range(1, 1001),
            salt="paper1-c1-v2",
            role_upper_bounds=partition,
        )
        counts = {role: sum(item.role == role for item in assigned) for role, _ in partition}
        self.assertEqual(sum(counts.values()), 1000)
        self.assertGreater(counts["locked_test"], counts["optimization"])

    def test_assignment_rejects_non_exhaustive_partition(self) -> None:
        with self.assertRaisesRegex(ValueError, "end at 1.0"):
            assign_detector_blind_cohorts(
                range(1, 10),
                salt="paper1-c1-v2",
                role_upper_bounds=(
                    ("development", 0.5),
                    ("validation", 0.7),
                    ("optimization", 0.85),
                    ("locked_test", 0.99),
                ),
            )

    def test_affine_model_beats_quadratic_overfit_on_affine_validation(self) -> None:
        condition = np.arange(30, dtype=float).reshape(-1, 1)
        state = np.column_stack((2.0 + 3.0 * condition[:, 0], -condition[:, 0]))
        affine = fit_source_condition_model(
            condition[:20], state[:20], condition_names=("z_mm",), state_names=("vz_m_per_s", "x_mm"), degree=1
        )
        quadratic = fit_source_condition_model(
            condition[:20], state[:20], condition_names=("z_mm",), state_names=("vz_m_per_s", "x_mm"), degree=2
        )
        selected = choose_detector_blind_model(condition[20:], state[20:], (affine, quadratic))
        self.assertEqual(selected.degree, 1)
        self.assertLess(selected.tail_fraction, 0.1)

    def test_tail_fraction_is_not_fixed_by_a_sample_quantile(self) -> None:
        condition = np.arange(40, dtype=float).reshape(-1, 1)
        state = np.column_stack((condition[:, 0], condition[:, 0]))
        state[-1, 1] += 100.0
        model = fit_source_condition_model(
            condition,
            state,
            condition_names=("z_mm",),
            state_names=("x_mm", "vx_m_per_s"),
            degree=1,
        )
        self.assertNotAlmostEqual(model.tail_fraction, 0.05, places=3)

    def test_source_assessment_is_detector_blind_and_reports_c1_diagnostics(self) -> None:
        generator = np.random.default_rng(7)
        condition = np.linspace(-2.0, 2.0, 48).reshape(-1, 1)
        state = np.column_stack(
            (
                0.4 * condition[:, 0] + generator.normal(0.0, 0.02, 48),
                4.0 * condition[:, 0] + generator.normal(0.0, 0.2, 48),
                generator.normal(0.0, 0.1, 48),
                generator.normal(0.0, 2.0, 48),
            )
        )
        assessment = assess_source_condition(
            development_condition=condition[:32],
            development_state=state[:32],
            validation_condition=condition[32:],
            validation_state=state[32:],
            condition_names=("z_mm",),
            state_names=("x_mm", "vx_m_per_s", "y_mm", "vy_m_per_s"),
            covariance_bin_count=4,
            bootstrap_replicates=20,
            bootstrap_seed=11,
        )
        self.assertEqual(len(assessment.covariance_bins), 4)
        self.assertEqual(assessment.residual_mode_variance.shape, (4,))
        self.assertGreaterEqual(float(np.min(assessment.residual_mode_bootstrap_alignment)), 0.0)
        self.assertIsNotNone(assessment.selected_model.transverse_emittance_x_mm_m_per_s)

    def test_projector_respects_constraint_and_bound(self) -> None:
        result = evaluate_focusability(
            FocusabilityProblem(
                time_gradient=np.array([2.0, 1.0]),
                design_response=np.array([[1.0, 0.0], [0.0, 1.0]]),
                source_factor=np.eye(2),
                constraint_jacobian=np.array([[1.0, 0.0]]),
                parameter_scale=np.ones(2),
                lower_eta=np.array([-0.5]),
                upper_eta=np.array([0.5]),
                trust_radius=0.5,
            )
        )
        self.assertAlmostEqual(result.constraint_residual_norm, 0.0)
        self.assertLess(result.predicted_conditional_variance, result.initial_conditional_variance)
        self.assertIn("lower", result.active_constraints)

    def test_stacked_bins_preserve_shared_constraints_and_weights(self) -> None:
        bins = tuple(
            FocusabilityProblem(
                time_gradient=np.array([gradient]),
                design_response=np.array([[1.0, 1.0]]),
                source_factor=np.array([[factor]]),
                constraint_jacobian=np.array([[1.0, 0.0]]),
                parameter_scale=np.ones(2),
                rank_relative_tolerance=1e-10,
            )
            for gradient, factor in ((2.0, 1.0), (4.0, 2.0))
        )
        stacked = stack_focusability_problems(bins)
        result = evaluate_focusability(stacked)
        self.assertEqual(result.effective_rank, 1)
        self.assertAlmostEqual(result.constraint_residual_norm, 0.0)
        self.assertLess(result.predicted_conditional_variance, result.initial_conditional_variance)

    def test_fully_constrained_problem_reports_zero_control_not_failure(self) -> None:
        result = evaluate_focusability(
            FocusabilityProblem(
                time_gradient=np.array([1.0]),
                design_response=np.array([[1.0, 2.0]]),
                source_factor=np.eye(1),
                constraint_jacobian=np.eye(2),
                parameter_scale=np.ones(2),
                rank_relative_tolerance=1e-10,
            )
        )
        self.assertEqual(result.eta.size, 0)
        self.assertEqual(result.null_space.shape, (2, 0))
        self.assertAlmostEqual(
            result.predicted_conditional_variance,
            result.initial_conditional_variance,
        )

    def test_rejects_duplicate_particle_identifiers(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique"):
            assign_detector_blind_cohorts((1, 1), salt="paper1-v1")

    def test_pre_pulse_loader_requires_common_checkpoint_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.csv"
            fields = [
                "particle_id",
                "event",
                "instrument_time_us",
                "x_mm",
                "y_mm",
                "z_mm",
                "vx_m_per_s",
                "vy_m_per_s",
                "vz_m_per_s",
                "pulse_eligibility",
            ]
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for identifier in (1, 2, 3):
                    writer.writerow(
                        {
                            "particle_id": identifier,
                            "event": "pre_pulse_state",
                            "instrument_time_us": 1.0,
                            "x_mm": identifier,
                            "y_mm": 0.0,
                            "z_mm": identifier,
                            "vx_m_per_s": 0.0,
                            "vy_m_per_s": 0.0,
                            "vz_m_per_s": 2.0,
                            "pulse_eligibility": "eligible",
                        }
                    )
            source = load_frozen_pre_pulse_source(path)
            self.assertEqual(source.state.shape, (3, 6))
            self.assertTrue(source.pulse_eligibility.all())
            with path.open("a", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writerow(
                    {
                        "particle_id": 4,
                        "event": "rod_exit",
                        "instrument_time_us": 1.0,
                        "x_mm": 4.0,
                        "y_mm": 0.0,
                        "z_mm": 4.0,
                        "vx_m_per_s": 0.0,
                        "vy_m_per_s": 0.0,
                        "vz_m_per_s": 2.0,
                        "pulse_eligibility": "eligible",
                    }
                )
            with self.assertRaisesRegex(ValueError, "OA pre-pulse"):
                load_frozen_pre_pulse_source(path)

    def test_pre_pulse_loader_requires_selected_time_series_checkpoint_and_converts_units(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "time_series.csv"
            fields = [
                "particle_id",
                "event",
                "sample_index",
                "instrument_time_us",
                "x_mm",
                "y_mm",
                "z_mm",
                "vx_mm_per_us",
                "vy_mm_per_us",
                "vz_mm_per_us",
                "survival_status",
            ]
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for identifier in (1, 2, 3):
                    writer.writerow(
                        {
                            "particle_id": identifier,
                            "event": "pre_pulse_time_series_state",
                            "sample_index": 1,
                            "instrument_time_us": 1.0,
                            "x_mm": 0.0,
                            "y_mm": 0.0,
                            "z_mm": identifier,
                            "vx_mm_per_us": 1.25,
                            "vy_mm_per_us": 0.0,
                            "vz_mm_per_us": 2.5,
                            "survival_status": "alive",
                        }
                    )
            with self.assertRaisesRegex(ValueError, "requires one positive sample"):
                load_frozen_pre_pulse_source(path)
            source = load_frozen_pre_pulse_source(path, time_series_sample_index=1)
            self.assertTrue(source.pulse_eligibility.all())
            self.assertTrue(np.allclose(source.state[:, 3], 1250.0))
            self.assertTrue(np.allclose(source.state[:, 5], 2500.0))

    def test_c1_source_analysis_is_detector_blind_and_registers_all_cohorts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.csv"
            fields = [
                "particle_id",
                "event",
                "instrument_time_us",
                "x_mm",
                "y_mm",
                "z_mm",
                "vx_m_per_s",
                "vy_m_per_s",
                "vz_m_per_s",
                "pulse_eligibility",
            ]
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for identifier in range(1, 161):
                    writer.writerow(
                        {
                            "particle_id": identifier,
                            "event": "pre_pulse_state",
                            "instrument_time_us": 1.0,
                            "x_mm": identifier / 100.0,
                            "y_mm": 0.0,
                            "z_mm": identifier / 80.0,
                            "vx_m_per_s": identifier * 2.0,
                            "vy_m_per_s": identifier / 10.0,
                            "vz_m_per_s": 500.0 + identifier,
                            "pulse_eligibility": "eligible",
                        }
                    )
            import subprocess
            import sys

            with tempfile.TemporaryDirectory() as external:
                command = [
                    sys.executable,
                    "-I",
                    "-m",
                    "msplatform.cli",
                    "oa-source-assess",
                    "--state-table",
                    str(path),
                    "--source-id",
                    "test",
                    "--cohort-salt",
                    "c1-test",
                    "--mother-particle-count",
                    "160",
                    "--bootstrap-replicates",
                    "10",
                    "--bootstrap-seed",
                    "7",
                    "--artifact-root",
                    str(Path(directory) / "store"),
                    "--reserve-bytes",
                    "8000000",
                ]
                completed = subprocess.run(command, cwd=external, timeout=30, capture_output=True, text=True, check=False)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                published = json.loads(completed.stdout)
            result = json.loads(Path(published["report_path"]).read_text())
            self.assertEqual(result["qualification"], "DETECTOR_BLIND_SOURCE_ONLY")
            self.assertEqual(result["evidence_tier"], "DEVELOPMENT_ONLY")
            self.assertEqual(sum(result["cohort"]["counts"].values()), 160)
            self.assertEqual(result["cohort"]["model_selection_roles"], ["development", "validation"])
            self.assertIn("locked-test model selection", result["claims_prohibited"])

    def test_c1_observations_and_explicit_pulse_eligibility_are_distinct(self) -> None:
        from msplatform.applications.oa_source_assessment import hold_source_assessment
        from msplatform.cli import main

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "source.csv"
            fields = (
                "particle_id event instrument_time_us x_mm y_mm z_mm "
                "vx_m_per_s vy_m_per_s vz_m_per_s"
            ).split()
            models = []
            for label, explicit_count in (
                ("mixed", 80), ("none", 0), ("alive", None), ("omitted", None), ("blank", None)
            ):
                with self.subTest(label=label):
                    is_series = label == "alive"
                    extra_fields = (
                        ["sample_index", "survival_status"] if is_series
                        else [] if label == "omitted" else ["pulse_eligibility"]
                    )
                    with path.open("w", encoding="utf-8", newline="") as handle:
                        writer = csv.writer(handle)
                        writer.writerow([*fields, *extra_fields])
                        for identifier in range(1, 161):
                            extra = (
                                [1, "alive"] if is_series else [] if label == "omitted" else
                                [""] if label == "blank" else
                                ["eligible" if identifier <= explicit_count else "ineligible"]
                            )
                            writer.writerow([
                                identifier, "pre_pulse_time_series_state" if is_series else "pre_pulse_state",
                                1.0, identifier / 100.0, 0.0, identifier / 80.0, identifier * 2.0,
                                identifier / 10.0, 500.0 + identifier, *extra,
                            ])
                    store_root = root / label
                    args = [
                        "oa-source-assess", "--state-table", str(path), "--source-id", "test",
                        "--cohort-salt", "c1-test", "--mother-particle-count", "200",
                        "--bootstrap-replicates", "10", "--bootstrap-seed", "7",
                        "--artifact-root", str(store_root), "--reserve-bytes", "8000000",
                        *(["--time-series-sample-index", "1"] if is_series else []),
                    ]
                    from contextlib import redirect_stderr, redirect_stdout
                    from io import StringIO
                    stdout, stderr = StringIO(), StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        try:
                            status = main(args)
                        except SystemExit as error:
                            status = error.code
                    if label in ("omitted", "blank"):
                        self.assertEqual(status, 2)
                        self.assertIn(
                            "lacks pulse eligibility" if label == "omitted" else "must be eligible or ineligible",
                            stderr.getvalue(),
                        )
                        self.assertEqual(stdout.getvalue(), "")
                        continue

                    self.assertEqual(status, 0, stderr.getvalue())
                    published = json.loads(stdout.getvalue())
                    with hold_source_assessment(
                        ArtifactStore(store_root), published["store_run_id"]
                    ) as (result, tables, _):
                        self.assertEqual(result["schema_version"], 3)
                        self.assertEqual(result["qualification"], "DETECTOR_BLIND_SOURCE_ONLY")
                        self.assertEqual(result["evidence_tier"], "DEVELOPMENT_ONLY")
                        self.assertEqual(sum(result["cohort"]["counts"].values()), 160)
                        self.assertEqual(result["cohort"]["model_selection_roles"], ["development", "validation"])
                        self.assertIn("locked-test model selection", result["claims_prohibited"])
                        self.assertEqual(result["mother_cohort"]["observed_pre_pulse_fraction"], 0.8)
                        self.assertEqual(result["mother_cohort"]["not_observed_pre_pulse_count"], 40)
                        self.assertEqual(result["mother_cohort"]["pulse_eligibility"], dict(
                            basis="alive_at_selected_checkpoint_only" if is_series else "explicit_particle_flags",
                            explicit_eligible_count=explicit_count,
                            explicit_ineligible_count=None if is_series else 160 - explicit_count,
                            explicit_denominator_count=None if is_series else 160,
                            explicit_fraction_among_observed=None if is_series else explicit_count / 160,
                            observed_alive_count=160 if is_series else None,
                        ))
                        self.assertEqual(tables["state"]["particle_id"].to_pylist(), list(range(1, 161)))
                        self.assertEqual(
                            tables["state"]["pulse_eligibility"].to_pylist(),
                            [is_series or identifier <= explicit_count for identifier in range(1, 161)],
                        )
                        models.append((result["selected_model"], {
                            kind: tables[kind].to_pylist() for kind in ("model", "covariance", "modes")
                        }))
                    self.assertEqual(
                        (Path(published["store_run_path"]) / "inputs" / "source.csv").read_bytes(),
                        path.read_bytes(),
                    )
            self.assertEqual(len(models), 3)
            self.assertEqual(models[0], models[1])
            self.assertEqual(models[0], models[2])

    def test_c1_restart_input_requires_a_detector_blind_materialization_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, receipt = root / "restart.csv", root / "restart_receipt.json"
            fields = [
                "particle_id",
                "instrument_time_us",
                "mass_amu",
                "charge_state",
                "position_x_mm",
                "position_y_mm",
                "position_z_mm",
                "velocity_x_m_s",
                "velocity_y_m_s",
                "velocity_z_m_s",
                "kinetic_energy_eV",
            ]
            with state.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for identifier in range(1, 161):
                    writer.writerow(
                        {
                            "particle_id": identifier,
                            "instrument_time_us": 2.0,
                            "mass_amu": 100,
                            "charge_state": 1,
                            "position_x_mm": 0.0,
                            "position_y_mm": 0.0,
                            "position_z_mm": identifier / 80.0,
                            "velocity_x_m_s": identifier,
                            "velocity_y_m_s": 0.0,
                            "velocity_z_m_s": 1000 + identifier,
                            "kinetic_energy_eV": 10.0,
                        }
                    )
            receipt.write_text(
                json.dumps(
                    {
                        "role": "rf_oatof_manifest_bound_time_series_restart_materialization_receipt",
                        "status": "PASS",
                        "selection": {
                            "selection_uses_detector_outcome": False,
                            "detector_results_used": False,
                            "pulse_disabled": True,
                            "producer_population_denominator_count": 160,
                            "producer_execution_population_count": 160,
                            "producer_particle_count": 160,
                        },
                        "pulse_target_state": {
                            "sha256": hashlib.sha256(state.read_bytes()).hexdigest().upper(),
                            "particle_count": 160,
                            "source_state_epoch": "pulse_effective_time",
                            "clock_basis": "canonical_instrument_time_us",
                            "pulse_effective_time_us": 2.0,
                        },
                        "reuse_scope": {"qualification": "DEVELOPMENT_ONLY"},
                    }
                ),
                encoding="utf-8",
            )
            before = (state.read_bytes(), receipt.read_bytes())
            with hold_historical_source_receipt(
                file_record(receipt), file_record(state), kind="restart", mother_count=160
            ) as result:
                self.assertEqual(result["original_receipt_facts"]["producer_particle_count"], 160)
                self.assertEqual(result["source"].instrument_time_us, 2.0)
                self.assertFalse(result["prospective_authority"])
            with self.assertRaisesRegex(ValueError, "Event-less"):
                assess_source(
                    OaSourceAssessmentRequest(file_record(state), "restart", "restart-c1", 160),
                    artifact_store=ArtifactStore(root / "store"),
                    budget_bytes=8000000,
                )
            self.assertEqual(before, (state.read_bytes(), receipt.read_bytes()))
            stale = file_record(state)
            state.write_text(state.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "byte count"):
                with hold_historical_source_receipt(file_record(receipt), stale, kind="restart", mother_count=160):
                    pass

    def test_c1_receipt_keeps_terminal_handoff_and_mother_denominators_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            states = root / "states.csv"
            receipt = root / "receipt.json"
            states.write_text("particle_id\n1\n", encoding="utf-8")
            receipt.write_text(
                json.dumps(
                    {
                        "role": "rf_oatof_pre_pulse_time_series_screening_receipt",
                        "status": "success",
                        "pulse_disabled": True,
                        "particle_count": 914,
                        "outputs": {"states": {"sha256": hashlib.sha256(states.read_bytes()).hexdigest().upper()}},
                        "sample_census": [{"sample_index": 1, "alive_count": 828, "missing_count": 86}],
                    }
                ),
                encoding="utf-8",
            )
            with hold_historical_receipt_facts(
                file_record(receipt),
                file_record(states),
                kind="time_series",
                sample_index=1,
                mother_count=1000,
                screened_count=914,
            ) as verified:
                self.assertEqual(verified["original_receipt_facts"]["anchor_census"]["alive_count"], 828)
                self.assertFalse(verified["prospective_authority"])
            with self.assertRaisesRegex(ValueError, "screened-population"):
                with hold_historical_receipt_facts(
                    file_record(receipt),
                    file_record(states),
                    kind="time_series",
                    sample_index=1,
                    mother_count=1000,
                    screened_count=1000,
                ):
                    pass

    def test_source_comparison_never_promotes_unproved_prospective_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            runs = []
            generator = np.random.default_rng(413)
            for k in range(2):
                path = root / f"source{k}.csv"
                fields = [
                    "particle_id",
                    "event",
                    "instrument_time_us",
                    "x_mm",
                    "y_mm",
                    "z_mm",
                    "vx_m_per_s",
                    "vy_m_per_s",
                    "vz_m_per_s",
                    "pulse_eligibility",
                ]
                with path.open("w", newline="") as stream:
                    w = csv.DictWriter(stream, fieldnames=fields)
                    w.writeheader()
                    for i in range(1, 241):
                        x, y, vx, vy, vz = generator.normal(size=5) * [0.1, 0.2, 2.0, 4.0, 8.0]
                        w.writerow(
                            dict(
                                particle_id=i,
                                event="pre_pulse_state",
                                instrument_time_us=1.0,
                                x_mm=x,
                                y_mm=y,
                                z_mm=i / 80,
                                vx_m_per_s=vx,
                                vy_m_per_s=vy,
                                vz_m_per_s=vz,
                                pulse_eligibility="eligible",
                            )
                        )
                runs.append(
                    calculate(
                        OaSourceAssessmentRequest(file_record(path), f"S{k}", "fixed", 1000, bootstrap_replicates=10),
                        artifact_store=store,
                        budget_bytes=8000000,
                    )["store_run_id"]
                )
            result = calculate(OaSourceConditionComparisonRequest(*runs), artifact_store=store, budget_bytes=8000000)
            report = json.loads(Path(result["report_path"]).read_text())
            self.assertEqual(report["conclusion"], "INCONCLUSIVE_REVISE")
            self.assertFalse(report["research_authorization"])
            with self.assertRaisesRegex(ValueError, "distinct"):
                compare_source_conditions(
                    OaSourceConditionComparisonRequest(runs[0], runs[0]), artifact_store=store, budget_bytes=8000000
                )
            with self.assertRaises(Exception):
                compare_source_conditions(
                    OaSourceConditionComparisonRequest(*runs),
                    artifact_store=ArtifactStore(root / "foreign"),
                    budget_bytes=8000000,
                )

    def test_c2_axial_screen_uses_only_source_state_and_locked_cohort(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "states.csv"
            fields = [
                "particle_id",
                "event",
                "sample_index",
                "instrument_time_us",
                "x_mm",
                "y_mm",
                "z_mm",
                "vx_mm_per_us",
                "vy_mm_per_us",
                "vz_mm_per_us",
                "kinetic_energy_eV",
                "survival_status",
            ]
            with state_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for identifier in range(1, 241):
                    z = -61.0 + (identifier - 120) / 200.0
                    writer.writerow(
                        {
                            "particle_id": identifier,
                            "event": "pre_pulse_time_series_state",
                            "sample_index": 1,
                            "instrument_time_us": 1.0,
                            "x_mm": 0.0,
                            "y_mm": 0.0,
                            "z_mm": z,
                            "vx_mm_per_us": 4.0,
                            "vy_mm_per_us": 0.0,
                            "vz_mm_per_us": 0.01 + 0.0001 * z + (identifier % 5) * 1e-5,
                            "kinetic_energy_eV": 10.0,
                            "survival_status": "alive",
                        }
                    )
            recorded = load_frozen_pre_pulse_source(state_path, time_series_sample_index=1)
            roles = np.asarray(
                [item.role for item in assign_detector_blind_cohorts(recorded.particle_ids, salt="c2-test")]
            )
            source = AxialFocusSource(
                "synthetic",
                recorded.particle_ids,
                recorded.state[:, 2],
                recorded.state[:, 5],
                roles,
                1,
                100.0,
                1.498375640839315,
            )
            design_source = AffineSource.from_velocity(
                mass_to_charge_th=100.0,
                center_extraction_position_mm=1.498375640839315,
                center_velocity_m_per_s=-2.9,
                velocity_slope_m_per_s_per_mm=228.0,
            )
            design = AxialFocusDesign(
                design_source,
                OuterGeometry(3.25, 17.0, 0.3, 250.0, 2000.0),
                ReflectronGeometry(120.0, 96.1563, 600.0, 600.0),
                InnerSolution(1701.7426470171715, 9.880402594968652, -1.0391326394747527),
                True,
                np.array([50.0, 1.0, 0.2]),
            )
            result = evaluate_axial_source_focusability(source, design)
            self.assertEqual(result["architecture"], "three_zone")
            self.assertGreater(result["locked_test_count"], 0)
            self.assertEqual(
                result["source_distribution_weighted"]["prediction"]["effective_rank"],
                1,
            )
            self.assertEqual(
                set(result)
                & {
                    "nominal",
                    "unweighted",
                    "total_covariance",
                    "source_distribution_weighted",
                },
                {
                    "nominal",
                    "unweighted",
                    "total_covariance",
                    "source_distribution_weighted",
                },
            )
            self.assertEqual(set(result["directions"]), {"improve", "zero", "worsen"})
            self.assertLess(
                max(item["gradient_relative_error"] for item in result["derivative_audits"]),
                1e-4,
            )

    def test_retired_source_entries_cannot_execute(self):
        import subprocess
        import sys
        import importlib.util

        names = (
            "msplatform.workflows.oa_tof_design.analyze_paper1_c1_source",
            "msplatform.workflows.oa_tof_design.analyze_paper1_c1_stage",
            "msplatform.workflows.oa_tof_design.analyze_paper1_c2_stage",
            "msplatform.applications.oa_axial_focusability",
        )
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))
        self.assertIsNone(importlib.util.find_spec("msplatform.applications.oa_axial_focusability"))
        with tempfile.TemporaryDirectory() as temporary:
            for name in names:
                result = subprocess.run(
                    [sys.executable, "-I", "-m", name, "--help"],
                    cwd=temporary,
                    timeout=15, capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                missing = ("No module named 'msplatform.workflows'" if name.startswith("msplatform.workflows.")
                           else f"No module named {name}")
                self.assertIn(missing, result.stderr)

    def test_current_source_digest_fails_before_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "source.csv"
            path.write_text("particle_id\n1\n")
            record = file_record(path)
            path.write_text(path.read_text() + "2\n")
            store = ArtifactStore(root / "store")
            with self.assertRaisesRegex(ValueError, "byte count"):
                assess_source(
                    OaSourceAssessmentRequest(record, "source", "salt", 1000),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
            self.assertFalse(any(store.root.rglob("run_manifest.json")))


if __name__ == "__main__":
    unittest.main()
