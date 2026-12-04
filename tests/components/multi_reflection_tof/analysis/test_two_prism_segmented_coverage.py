from __future__ import annotations
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority

from types import SimpleNamespace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.components.multi_reflection_tof.segmented_transport import (
    TransportNumerics,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.prism_voltage_coverage import deterministic_sobol_voltage_pairs
from msplatform.applications.mr_prism_coverage import (
    load_segmented_operating_authority,
    run_coverage,
    validate_accelerator_exit_source_binding,
)
from msplatform.io.file_identity import file_sha256


class TwoPrismSegmentedCoverageTests(unittest.TestCase):
    def test_worker_admission_preserves_actual_native_profile_guard_before_science(self):
        from msplatform.applications import mr_prism_coverage as application
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        path = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
        contract = read_current_physical_model(path).document
        authority = geometry_authority(path)
        authority["geometry_profile"] = {}
        context = dict(contract=contract, accelerator_geometry_authority=authority)
        original_context = {"admission": "unchanged"}
        with patch.object(application, "_WORKER_CONTEXT", original_context), \
                patch("msplatform.components.multi_reflection_tof.prism_voltage_coverage.evaluate_two_prism_segmented_voltage_pair") as evaluate:
            with self.assertRaises(ValueError):
                application._initialize_worker(context)
            self.assertIs(application._WORKER_CONTEXT, original_context)
            evaluate.assert_not_called()

    def test_fixed_grid_stripe_target_k_must_match_downstream_contract(self) -> None:
        fixed = SimpleNamespace(
            contract={"nominal": {"target_drift_period_ratio": 24.5}},
            target_period_ratio=25.5,
        )
        with patch(
            "msplatform.applications."
            "mr_prism_coverage.load_fixed_mirror_stripe_operating_point",
            return_value=fixed,
        ):
            with self.assertRaisesRegex(ModelContractError, "target K differs"):
                load_segmented_operating_authority(
                    contract_path=Path("contract.json"),
                    fixed_mirror_stripe_manifest_path=Path("stripe.json"),
                )

    def test_unscrambled_sobol_is_deterministic_and_domain_bound(self) -> None:
        first = deterministic_sobol_voltage_pairs(
            p1_bounds_v=(120.0, 280.0), p2_bounds_v=(-150.0, 400.0), sample_count=8,
        )
        second = deterministic_sobol_voltage_pairs(
            p1_bounds_v=(120.0, 280.0), p2_bounds_v=(-150.0, 400.0), sample_count=8,
        )
        self.assertEqual(first, second)
        self.assertEqual(first[0], (120.0, -150.0))
        self.assertTrue(all(120.0 <= p1 < 280.0 and -150.0 <= p2 < 400.0 for p1, p2 in first))

    def test_non_power_of_two_and_invalid_domain_fail_closed(self) -> None:
        with self.assertRaisesRegex(ModelContractError, "power of two"):
            deterministic_sobol_voltage_pairs(
                p1_bounds_v=(0.0, 1.0), p2_bounds_v=(0.0, 1.0), sample_count=3,
            )
        with self.assertRaisesRegex(ModelContractError, "positive width"):
            deterministic_sobol_voltage_pairs(
                p1_bounds_v=(1.0, 1.0), p2_bounds_v=(0.0, 1.0), sample_count=2,
            )

    @staticmethod
    def _context() -> dict:
        return {
            "contract": {}, "source": object(), "mass": 524.0, "charge": 1,
            "mirror_design": object(), "axial_energy": 4198.0, "slow_energy": 5.0,
            "target_tangent_ratio": 0.05,
            "stripe_biases": (-25.0, 50.0), "prism_ids": (16, 17),
            "numerics": TransportNumerics(1e-7, 1e-9, 0.1, 6, 1e-9, 1e-7, 1e-8, 1e-8, 30000),
            "stage_a": 10.0, "stage_b": 40.0, "residual_scales": (340.0, 0.05),
        }

    def test_branch_counts_ranges_and_independent_zero_enclosure(self) -> None:
        def evaluate(_contract, **kwargs):
            p1 = kwargs["prism_bias_v_by_electrode_id"][16]
            p2 = kwargs["prism_bias_v_by_electrode_id"][17]
            if p1 == 3.0:
                raise ModelContractError("deliberate topology rejection")
            return SimpleNamespace(voltage_residuals=(
                ("P1_P2_positive_mirror_turn_y_mm", p1 - 1.5),
                ("P1_P2_P2_shield_low_field_signed_vy_over_vz", p2 - 1.5),
            ))

        with (
            patch("msplatform.applications.mr_prism_coverage._resolve_native_geometry"),
            patch("msplatform.components.multi_reflection_tof.prism_voltage_coverage.evaluate_two_prism_segmented_voltage_pair", side_effect=evaluate),
            patch("msplatform.components.multi_reflection_tof.prism_voltage_coverage.two_prism_topology_signature", return_value=("branch",)),
            patch("msplatform.components.multi_reflection_tof.prism_voltage_coverage.two_prism_legacy_topology_signature", return_value=("legacy-branch",)),
            patch("msplatform.components.multi_reflection_tof.prism_voltage_coverage.selected_positive_mirror_turn_identity", return_value=("turn-branch",)),
        ):
            result = run_coverage(
                context=self._context(),
                sobol_pairs=((1.0, 1.0), (2.0, 2.0), (3.0, 2.0)),
                local_pairs=((1.0, 2.0),), worker_count=1,
            accelerator_geometry_authority=geometry_authority(Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"))
        self.assertEqual(result["sobol"]["legal_topology_count"], 2)
        self.assertEqual(result["sobol"]["invalid_topology_count"], 1)
        self.assertEqual(result["combined"]["sample_count"], 4)
        branch = result["combined"]["branches"][0]
        self.assertTrue(branch["both_residual_ranges_enclose_zero"])
        self.assertEqual(
            branch["residual_ranges"]["P1_P2_positive_mirror_turn_y_mm"],
            [-0.5, 0.5],
        )
        self.assertEqual(
            result["sobol"]["failure_counts_by_message"],
            {"deliberate topology rejection": 1},
        )

    def test_unexpected_evaluator_failure_is_not_classified_as_topology(self) -> None:
        with patch("msplatform.applications.mr_prism_coverage._resolve_native_geometry"), patch(
            "msplatform.components.multi_reflection_tof.prism_voltage_coverage.evaluate_two_prism_segmented_voltage_pair",
            side_effect=RuntimeError("programming fault"),
        ):
            with self.assertRaisesRegex(RuntimeError, "programming fault"):
                run_coverage(
                    context=self._context(), sobol_pairs=((1.0, 1.0),),
                    local_pairs=(), worker_count=1,
                accelerator_geometry_authority=geometry_authority(Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"))

    def test_exit_source_receipt_is_bound_to_observation_and_exact_k_energy(self) -> None:
        value = {
            "schema_version": 1,
            "role": "mrtof_accelerator_exit_center_source",
            "status": "materialized",
            "qualification": "source_to_accelerator_exit_diagnostic_input_only",
            "particle_mass_th": 524.0,
            "charge_state": 1,
            "selected_axial_energy_per_charge_v": 4198.0,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "accelerator_exit_source_receipt.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            handoff = {
                "particle_mass_th": 524.0,
                "charge_state": 1,
                "position_mm": [0.0, 0.0, -5.0],
                "kinetic_energy_components_ev": {"z": 4197.5},
                "input": {"accelerator_exit_observation": {
                    "source_receipt_sha256": file_sha256(path).lower(),
                }},
            }
            with patch(
                "msplatform.applications."
                "mr_prism_coverage.axial_potential_v",
                return_value=0.25,
            ):
                result = validate_accelerator_exit_source_binding(
                    source_receipt_path=path, source_handoff_receipt=handoff,
                    managed=SimpleNamespace(axial_energy_per_charge_v=4198.0, design=object()),
                )
            self.assertEqual(result["selected_axial_energy_per_charge_v"], 4198.0)
            self.assertEqual(result["measured_axial_hamiltonian_per_charge_v"], 4197.75)
            self.assertEqual(result["measured_minus_selected_axial_energy_v"], -0.25)
            with self.assertRaisesRegex(ModelContractError, "differs from exact-K"):
                validate_accelerator_exit_source_binding(
                    source_receipt_path=path, source_handoff_receipt=handoff,
                    managed=SimpleNamespace(axial_energy_per_charge_v=4198.1, design=object()),
                )
            handoff["input"]["accelerator_exit_observation"]["source_receipt_sha256"] = "0" * 64
            with self.assertRaisesRegex(ModelContractError, "does not identify"):
                validate_accelerator_exit_source_binding(
                    source_receipt_path=path, source_handoff_receipt=handoff,
                    managed=SimpleNamespace(axial_energy_per_charge_v=4198.0, design=object()),
                )

    def test_fixed_grid_exit_source_is_bound_to_k_slow_energy_and_y_anchor(self) -> None:
        receipt = {
            "schema_version": 1,
            "role": "mrtof_finite_3d_two_prism_voltage_trial",
            "status": "materialized",
            "qualification": "single_center_trial__not_an_operating_point",
            "particle_mass_th": 524.0,
            "charge_state": 1,
            "selected_axial_energy_per_charge_v": 4372.0,
            "source_slow_kinetic_energy_per_charge_v": 5.375,
            "target_drift_period_ratio": 24.5,
            "source_position_project_mm": [0.0, -46.7, 32.0],
            "source_y_offset_from_accelerator_axis_mm": -1.7,
        }
        observation = {
            "source_release_state": {
                "position_mm": [0.0, -46.7, 32.0],
                "kinetic_energy_per_charge_v": 5.375,
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt_path = root / "two_prism_trial_materialization.json"
            observation_path = root / "two_prism_trial_observation.json"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            observation_path.write_text(json.dumps(observation), encoding="utf-8")
            handoff = {
                "particle_mass_th": 524.0,
                "charge_state": 1,
                "position_mm": [0.0, -45.0, -6.0],
                "kinetic_energy_components_ev": {"y": 2.75, "z": 4371.75},
                "input": {"accelerator_exit_observation": {
                    "source_receipt_sha256": file_sha256(receipt_path).lower(),
                }},
            }
            arguments = dict(
                source_receipt_path=receipt_path,
                source_handoff_receipt=handoff,
                managed=SimpleNamespace(axial_energy_per_charge_v=4372.0, design=object()),
                observation_path=observation_path,
                expected_slow_energy_per_charge_v=5.375,
                expected_target_k=24.5,
                expected_accelerator_y_anchor_mm=-45.0,
            )
            with patch(
                "msplatform.applications."
                "mr_prism_coverage.axial_potential_v",
                return_value=0.25,
            ):
                result = validate_accelerator_exit_source_binding(**arguments)
                self.assertEqual(result["pair_identity"]["target_drift_period_ratio"], 24.5)
                self.assertEqual(
                    result["exit_slow_energy_diagnostic"],
                    {
                        "measured_exit_slow_kinetic_energy_per_charge_v": 2.75,
                        "theoretical_release_slow_energy_seed_per_charge_v": 5.375,
                        "measured_exit_minus_release_seed_v": -2.625,
                        "qualification": "diagnostic_only__no_user_authorized_acceptance_tolerance",
                    },
                )
                receipt["source_slow_kinetic_energy_per_charge_v"] = 4.961
                receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
                handoff["input"]["accelerator_exit_observation"]["source_receipt_sha256"] = file_sha256(receipt_path).lower()
                with self.assertRaisesRegex(ModelContractError, "K/slow-energy authority"):
                    validate_accelerator_exit_source_binding(**arguments)


if __name__ == "__main__":
    unittest.main()
