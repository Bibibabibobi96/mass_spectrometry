from __future__ import annotations

import json
import unittest
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import (
    accelerator_state,
    linear_phase_space_timing_coefficients,
)
from msplatform.assembly.models.oa_tof.accelerator_reflectron import (
    coupled_normalized_flight_time_mm_sqrt_v,
    derive as derive_coupled,
    solve_coupled_reflectron_from_accelerator_derivatives,
    source_position_samples,
)
from msplatform.components.single_reflection_tof.reflectron_theory import (
    normalized_derivatives,
    normalized_flight_time_mm_sqrt_v,
    solve_reflectron_fields,
)


def _five_point_first(function, x: float, h: float) -> float:
    return (
        function(x - 2.0 * h)
        - 8.0 * function(x - h)
        + 8.0 * function(x + h)
        - function(x + 2.0 * h)
    ) / (12.0 * h)


def _five_point_second(function, x: float, h: float) -> float:
    return (
        -function(x + 2.0 * h)
        + 16.0 * function(x + h)
        - 30.0 * function(x)
        + 16.0 * function(x - h)
        - function(x - 2.0 * h)
    ) / (12.0 * h * h)


def _github_math_blocks(lines: list[str], name: str) -> list[str]:
    """Extract only GitHub math fences; the repository gate owns full Markdown parsing."""
    blocks: list[str] = []
    current: list[str] | None = None
    for line_number, line in enumerate(lines, start=1):
        if current is None:
            if line == "```math":
                current = []
            continue
        if line == "```":
            blocks.append("\n".join(current))
            current = None
        elif line.startswith("```"):
            raise AssertionError(
                f"{name}:{line_number} math fence has an invalid closing delimiter"
            )
        else:
            current.append(line)
    if current is not None:
        raise AssertionError(f"{name} has an unclosed math fence")
    return blocks


class OatofLongitudinalTheoryTest(unittest.TestCase):
    def test_independent_three_zone_state_uses_explicit_derivative_boundary(self):
        from msplatform.assembly.models.oa_tof.accelerator_reflectron import (
            solve_coupled_reflectron_fields, PhysicsContractError)
        from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
            AffineSource, OuterGeometry, derive_three_zone_state)
        from msplatform.components.single_reflection_oa_tof.three_zone_ideal_theory import (
            InnerSolution, ReflectronGeometry, compute_time_derivatives)
        source = AffineSource.from_velocity(mass_to_charge_th=100., center_extraction_position_mm=1.498375640839315,
            center_velocity_m_per_s=-2.9323518410018137, velocity_slope_m_per_s_per_mm=228.80604377795845)
        state = derive_three_zone_state(source, OuterGeometry(3.25, 17., .3, 250., 2000.), -1.0391326394637137)
        mirror = ReflectronGeometry(120., 96.1563, 600., 600.)
        derivatives = compute_time_derivatives(source, state, mirror,
            InnerSolution(1701.7426470142593, 9.880402594946794, -1.0391326394637137))
        with self.assertRaisesRegex(PhysicsContractError, "two-zone OA model"):
            solve_coupled_reflectron_fields(state, 120., 600., 600.)
        solution = solve_coupled_reflectron_from_accelerator_derivatives(
            state.center_energy_per_charge_v, 120., 600., 600.,
            *derivatives.accelerator_components[:2],
            accelerator_third_derivative=derivatives.accelerator_components[2])
        self.assertEqual(solution.nominal_energy_per_charge_v, state.center_energy_per_charge_v)
        self.assertLess(abs(solution.total_first_derivative_residual), 1e-14)
        self.assertLess(abs(solution.total_second_derivative_residual), 1e-14)

    def test_old_component_modules_absent_and_three_zone_author_not_reinterpreted_as_two_zone(self):
        import importlib.util
        import copy
        for name in ("oatof_oaaccelerator_coupling", "reflectron_dual_stage_solver"):
            self.assertIsNone(importlib.util.find_spec("msplatform.components.single_reflection_oa_tof." + name))
        contract = json.loads((PROJECT_DIR / "config/candidates/oatof_longitudinal_coupled_reference.json").read_text(encoding="utf-8"))
        changed = copy.deepcopy(contract)
        changed["design"]["oa_accelerator"]["variant_id"] = "three_zone"
        with self.assertRaisesRegex(ValueError, "two-zone OA only"):
            derive_coupled(changed)
        self.assertNotIn("variant_id", contract["design"]["oa_accelerator"])

    def test_linear_phase_space_derivatives_recalculate_reflectron(self) -> None:
        accelerator = accelerator_state(
            2247.5764701146,
            1756.4419427890,
            3.0,
            16.8,
            release_position_mm=1.5122728479,
            require_downstream_focus=False,
        )
        coefficients = linear_phase_space_timing_coefficients(
            accelerator, 100.0, 2.7185555, 154.9992858, 0.129186803
        )
        solution = solve_coupled_reflectron_from_accelerator_derivatives(
            coefficients.actual_energy_per_charge_v,
            120.0,
            600.0,
            600.0,
            coefficients.first_derivative_at_focus,
            coefficients.second_derivative_at_focus,
            energy_min_v=1920.0,
            energy_max_v=2080.0,
        )
        self.assertAlmostEqual(solution.stage1_voltage_drop_v, 1629.5783461, places=6)
        self.assertAlmostEqual(solution.stage2_field_v_per_mm, 9.38952716, places=7)
        self.assertLess(abs(solution.total_first_derivative_residual), 1.0e-15)
        self.assertLess(abs(solution.total_second_derivative_residual), 1.0e-15)

    def test_theory_markdown_uses_github_safe_math_fences(self) -> None:
        theory_dir = PROJECT_DIR / "docs" / "theory"
        accelerator_theory_dir = PROJECT_DIR.parent / "orthogonal_accelerator/docs/theory"
        theory_paths = (
            accelerator_theory_dir / "oaaccelerator_time_focus.md",
            accelerator_theory_dir / "affine_phase_space_time_focus.md",
            theory_dir / "dual_stage_reflectron.md",
            theory_dir / "oatof_oaaccelerator_coupling.md",
            theory_dir / "z_vz_linear_phase_space_coupling.md",
        )
        all_blocks: dict[str, list[str]] = {}
        for path in theory_paths:
            name = path.name
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertFalse(
                any("$$" in line for line in lines),
                msg=f"{name} still uses dollar-delimited display math",
            )
            blocks = _github_math_blocks(lines, name)
            self.assertTrue(blocks, msg=f"{name} has no fenced display math")
            all_blocks[name] = blocks

        accelerator_blocks = all_blocks["oaaccelerator_time_focus.md"]
        self.assertTrue(
            any(
                block
                == "\\rho^*\\equiv\\frac{E_{A1}}{E_{A2}}\n"
                "=\n"
                "\\frac{\\sqrt r}{\\sqrt r-\\sqrt s}."
                for block in accelerator_blocks
            ),
            msg="rho optimum formula is not enclosed by one complete math fence",
        )

        affine_blocks = all_blocks["affine_phase_space_time_focus.md"]
        # Each derivative must remain complete within a math fence, but the two
        # equations may share a fence or use separate fences for readability.
        for derivative in (
            r"B_1=\frac{1}{E_1S_2}"
            r"+\frac{1}{E_2}\left(\frac{1}{S_3}-\frac{1}{S_2}\right)"
            r"-\frac{D_A}{2S_3^3}",
            r"B_2=-\frac{1}{2E_1S_2^3}"
            r"+\frac{1}{2E_2}\left(\frac{1}{S_2^3}-\frac{1}{S_3^3}\right)"
            r"+\frac{3D_A}{4S_3^5}",
        ):
            self.assertTrue(
                any(derivative in "".join(block.split()) for block in affine_blocks),
                msg=f"affine derivative is not complete within a math fence: {derivative}",
            )

    def test_current_baseline_reproduces_uncoupled_reflectron(self) -> None:
        solution = solve_reflectron_fields(
            2000.0,
            120.0,
            upstream_from_accelerator_focus_mm=600.0,
            downstream_to_detector_mm=600.0,
        )
        self.assertAlmostEqual(solution.stage1_voltage_drop_v, 1600.0)
        self.assertAlmostEqual(solution.stage1_field_v_per_mm, 1600.0 / 120.0)
        self.assertAlmostEqual(solution.stage2_field_v_per_mm, 9.213106741667369)
        self.assertAlmostEqual(
            2.0 * solution.nominal_stage2_penetration_mm, 86.83281572999746
        )

    def test_reflectron_derivatives_match_independent_finite_difference(self) -> None:
        solution = solve_reflectron_fields(
            2000.0,
            120.0,
            total_field_free_length_mm=1200.0,
        )
        function = lambda energy: normalized_flight_time_mm_sqrt_v(
            energy,
            solution.total_field_free_length_mm,
            solution.stage1_voltage_drop_v,
            solution.stage1_field_v_per_mm,
            solution.stage2_field_v_per_mm,
        )
        analytic_first, analytic_second = normalized_derivatives(
            2000.0,
            solution.total_field_free_length_mm,
            solution.stage1_voltage_drop_v,
            solution.stage1_field_v_per_mm,
            solution.stage2_field_v_per_mm,
        )
        h = 0.2
        self.assertAlmostEqual(
            analytic_first, _five_point_first(function, 2000.0, h), places=11
        )
        self.assertAlmostEqual(
            analytic_second, _five_point_second(function, 2000.0, h), places=10
        )

    def test_coupled_candidate_is_diagnostic_and_not_baseline_equivalent(self) -> None:
        path = (
            PROJECT_DIR
            / "config"
            / "candidates"
            / "oatof_longitudinal_coupled_reference.json"
        )
        contract = json.loads(path.read_text(encoding="utf-8"))
        result, rows = derive_coupled(contract)
        coupled = result["coupled_reflectron"]
        self.assertAlmostEqual(coupled["stage1_voltage_drop_v"], 1628.8000630464526)
        self.assertNotAlmostEqual(coupled["stage1_voltage_drop_v"], 1600.0)
        self.assertLess(abs(coupled["total_first_derivative_residual"]), 1.0e-15)
        self.assertLess(abs(coupled["total_second_derivative_residual"]), 1.0e-15)
        self.assertFalse(coupled["stage2_depth_pass"])
        self.assertFalse(result["formal_FWHM_eligible"])
        self.assertEqual(len(rows), 101)
        self.assertIsInstance(rows[0]["sample_index"], int)

    def test_coupled_time_retains_accelerator_time(self) -> None:
        accelerator = accelerator_state(2240.0, 1760.0, 3.0, 16.8)
        contract = json.loads(
            (
                PROJECT_DIR
                / "config"
                / "candidates"
                / "oatof_longitudinal_coupled_reference.json"
            ).read_text(encoding="utf-8")
        )
        result, _ = derive_coupled(contract)
        solution = result["coupled_reflectron"]
        reflectron_only = normalized_flight_time_mm_sqrt_v(
            2000.0,
            1200.0,
            solution["stage1_voltage_drop_v"],
            solution["stage1_field_v_per_mm"],
            solution["stage2_field_v_per_mm"],
        )
        total = coupled_normalized_flight_time_mm_sqrt_v(
            2000.0,
            accelerator,
            600.0,
            600.0,
            solution["stage1_voltage_drop_v"],
            solution["stage1_field_v_per_mm"],
            solution["stage2_field_v_per_mm"],
        )
        self.assertGreater(total, reflectron_only)

    def test_sample_count_rejects_fractional_value(self) -> None:
        accelerator = accelerator_state(2240.0, 1760.0, 3.0, 16.8)
        contract = json.loads(
            (
                PROJECT_DIR
                / "config"
                / "candidates"
                / "oatof_longitudinal_coupled_reference.json"
            ).read_text(encoding="utf-8")
        )
        result, _ = derive_coupled(contract)
        coupled_dict = result["coupled_reflectron"]
        from msplatform.assembly.models.oa_tof.accelerator_reflectron import CoupledReflectronSolution

        coupled = CoupledReflectronSolution(
            **{
                key: value
                for key, value in coupled_dict.items()
                if key in CoupledReflectronSolution.__dataclass_fields__
            }
        )
        with self.assertRaisesRegex(ValueError, "integer"):
            source_position_samples(accelerator, coupled, 524.0, 1.0, 10.5)


if __name__ == "__main__":
    unittest.main()
