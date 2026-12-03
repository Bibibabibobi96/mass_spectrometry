from __future__ import annotations

import csv
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import (
    ACCELERATION_MM_US2_PER_V_MM,
    GROUPS,
    CombinedField,
    RealFieldL1Error,
    ResponseBasis,
    l1_probe_at_energy,
)

from msplatform.results.mirror_field_response_samples import (
    MirrorResponseSamplesError, read_mirror_field_response_samples,
)


def harmonic_basis(*, unstable_x: bool = False, electrode_peak: bool = False) -> ResponseBasis:
    mass = 1.0
    charge = 1.0
    acceleration = ACCELERATION_MM_US2_PER_V_MM * charge / mass
    omega_z = 1.0
    omega_x = 0.5
    x = np.linspace(-4.0, 4.0, 33)
    z = np.linspace(-18.0, 18.0, 145)
    potential = np.zeros((len(x), len(z), 4), dtype=float)
    field = np.zeros((len(x), len(z), 4, 3), dtype=float)
    transverse_sign = -1.0 if unstable_x else 1.0
    for ix, xv in enumerate(x):
        for iz, zv in enumerate(z):
            potential[ix, iz, 0] = (
                transverse_sign * omega_x * omega_x * xv * xv + omega_z * omega_z * zv * zv
            ) / (2.0 * acceleration)
            field[ix, iz, 0, 0] = -transverse_sign * omega_x * omega_x * xv / acceleration
            field[ix, iz, 0, 2] = -omega_z * omega_z * zv / acceleration
    mask = np.zeros((len(x), len(z)), dtype=bool)
    if electrode_peak:
        mask[-1, -1] = True
        field[-1, -1, 0, :] = (1.0e6, 1.0e6, 1.0e6)
    return ResponseBasis(x, z, potential, field, mask, 1.0, 280.0)


TRACE = {
    "particle_mass_th": 1.0,
    "particle_charge_e": 1.0,
    "relative_tolerance": 1.0e-9,
    "absolute_tolerance": 1.0e-11,
    "maximum_step_us": 0.02,
    "maximum_leg_time_us": 10.0,
    "central_plane_offset_mm": 1.0e-8,
}


class ResponseBasisTests(unittest.TestCase):
    def test_loader_requires_complete_regular_grid(self) -> None:
        columns = ["x_mm", "z_mm", "is_electrode"]
        for group in GROUPS:
            columns += [f"{group}_potential_v", *(f"{group}_e{axis}_v_per_mm" for axis in "xyz")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "basis.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                for x, z in ((0, -1), (0, 1), (1, -1)):  # missing (1, 1)
                    row = {name: 0 for name in columns}
                    row.update({"x_mm": x, "z_mm": z, "is_electrode": 0})
                    writer.writerow(row)
            with self.assertRaisesRegex(MirrorResponseSamplesError, "complete regular"):
                read_mirror_field_response_samples(path, groups=GROUPS)

    def test_recorded_samples_preserve_values_masks_and_explicit_physics(self) -> None:
        columns = ["x_mm", "z_mm", "is_electrode"]
        for group in GROUPS:
            columns += [f"{group}_potential_v", *(f"{group}_e{axis}_v_per_mm" for axis in "xyz")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "basis.csv"
            rows = []
            for x in (1, -1):
                for z in (2, 0, -2):
                    row = {name: index + x + z for index, name in enumerate(columns)}
                    row.update(x_mm=x, z_mm=z, is_electrode=int(x == 1 and z == 2))
                    rows.append(row)
            def write() -> None:
                with path.open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
            write()
            samples = read_mirror_field_response_samples(path, groups=GROUPS)
            basis = ResponseBasis(**samples, normalization_v=100.0, probe_y_mm=-280.0)
            np.testing.assert_array_equal(basis.x_mm, [-1, 1])
            np.testing.assert_array_equal(basis.z_mm, [-2, 0, 2])
            self.assertEqual(basis.potential_v[1, 2, 0], rows[0]["mirror_B_potential_v"])
            self.assertEqual(basis.field_v_per_mm[1, 2, 3, 2], rows[0]["mirror_E_ez_v_per_mm"])
            self.assertTrue(basis.electrode_mask[1, 2])
            self.assertEqual(basis.probe_y_mm, -280.0)
            with self.assertRaisesRegex(RealFieldL1Error, "normalization"):
                ResponseBasis(**samples, normalization_v=0.0, probe_y_mm=-280.0)
            for key, value, message in (
                ("is_electrode", "maybe", "is_electrode"),
                ("mirror_C_ey_v_per_mm", "nan", "non-finite"),
            ):
                original = rows[0][key]
                rows[0][key] = value
                write()
                with self.assertRaisesRegex(MirrorResponseSamplesError, message):
                    read_mirror_field_response_samples(path, groups=GROUPS)
                rows[0][key] = original
            rows.append(rows[0])
            write()
            with self.assertRaisesRegex(MirrorResponseSamplesError, "duplicate"):
                read_mirror_field_response_samples(path, groups=GROUPS)

    def test_retired_workflow_module_is_absent(self) -> None:
        import importlib.util
        self.assertIsNone(importlib.util.find_spec(
            "msplatform.workflows.mr_design.mirror_real_field_l1_screen"
        ))

    def test_response_shape_is_validated(self) -> None:
        with self.assertRaisesRegex(RealFieldL1Error, "do not match"):
            ResponseBasis(
                np.array([-1.0, 1.0]), np.array([-1.0, 0.0, 1.0]),
                np.zeros((2, 3, 3)), np.zeros((2, 3, 4, 3)),
                np.zeros((2, 3), dtype=bool), 1.0, 0.0,
            )

    def test_sampled_peak_excludes_electrode_nodes(self) -> None:
        field = CombinedField(harmonic_basis(electrode_peak=True), (1.0, 0.0, 0.0, 0.0))
        peak = field.sampled_peak_field()
        self.assertEqual(peak["electrode_nodes_excluded"], 1)
        self.assertLess(peak["magnitude_v_per_mm"], 1.0e5)

    def test_electrode_rejection_reports_query_and_sampled_node(self) -> None:
        field = CombinedField(harmonic_basis(electrode_peak=True), (1.0, 0.0, 0.0, 0.0))
        with self.assertRaisesRegex(
            RealFieldL1Error,
            r"query_x_mm=4.*query_z_mm=18.*nearest_x_mm=4.*nearest_z_mm=18.*grid_index=\(32,144\)",
        ):
            field.sample(4.0, 18.0, reject_electrode=True)


class TrajectoryTests(unittest.TestCase):
    def test_l1_probe_reports_failed_probe_identity(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        with patch(
            "msplatform.components.multi_reflection_tof."
            "mirror_sampled_l1.trace_two_mirror_cycle",
            side_effect=RealFieldL1Error("fixture collision"),
        ), self.assertRaisesRegex(
            RealFieldL1Error,
            r"probe=center, energy_per_charge_v=1, launch_direction_z=-1; fixture collision",
        ):
            l1_probe_at_energy(
                field, energy_per_charge_v=1.0, launch_direction=-1,
                position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
            )

    def test_harmonic_field_has_ninety_degree_stable_map(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        result = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        self.assertTrue(result["stable"])
        self.assertAlmostEqual(result["gamma_degrees"], 90.0, delta=0.03)
        self.assertAlmostEqual(result["determinant"], 1.0, delta=2.0e-3)
        self.assertAlmostEqual(result["reversibility_difference"], 0.0, delta=2.0e-3)
        self.assertAlmostEqual(result["full_two_mirror_period_us"], 2.0 * math.pi, delta=2.0e-4)
        self.assertAlmostEqual(result["Tbar_xx_us_per_mm2"], 0.0, delta=2.0e-5)

    def test_positive_and_negative_launches_are_symmetric(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        positive = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        negative = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=-1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        np.testing.assert_allclose(positive["matrix"], negative["matrix"], rtol=0, atol=2.0e-7)
        self.assertAlmostEqual(
            positive["full_two_mirror_period_us"], negative["full_two_mirror_period_us"], delta=1.0e-8,
        )

    def test_inverted_transverse_field_is_unstable(self) -> None:
        field = CombinedField(harmonic_basis(unstable_x=True), (1.0, 0.0, 0.0, 0.0))
        result = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        self.assertFalse(result["stable"])
        self.assertIsNone(result["gamma_degrees"])
        self.assertIsNone(result["Tbar_xx_us_per_mm2"])


if __name__ == "__main__":
    unittest.main()
