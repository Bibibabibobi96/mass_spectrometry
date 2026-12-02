"""Public OA ideal-field tracing checked against independent constant-acceleration algebra."""
from __future__ import annotations

import copy
import math
import unittest

import numpy as np

from msplatform import capabilities as capability_api
from msplatform.components.orthogonal_accelerator.ideal_field import (
    FRAME_ID,
    MODEL_ID,
    two_zone_ideal_field,
)
from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.physics import CONSTANTS, GasEnvironment
from msplatform.tracing import preflight, trace_particles


def analytic_oracle(mass_kg: float) -> dict[str, float]:
    """Solve the three intervals directly from 1-D kinematics, without the tracer."""
    charge = ELEMENTARY_CHARGE_C
    acceleration_1 = charge * 12500.0 / mass_kg
    acceleration_2 = charge * (50.0 / 6.0 * 1000.0) / mass_kg
    velocity_1 = math.sqrt(2.0 * acceleration_1 * 0.003)
    velocity_2 = math.sqrt(velocity_1**2 + 2.0 * acceleration_2 * 0.006)
    time_1 = velocity_1 / acceleration_1
    time_2 = (velocity_2 - velocity_1) / acceleration_2
    drift = 0.002 / velocity_2
    return {"time_1": time_1, "time_2": time_2, "drift": drift,
            "total": time_1 + time_2 + drift, "velocity_1": velocity_1, "velocity_2": velocity_2}


def case():
    field = two_zone_ideal_field(repeller_v=100.0, intermediate_v=50.0, exit_v=0.0,
                                 gap_1_mm=4.0, gap_2_mm=6.0, release_position_mm=1.0)
    mass = 100.0 * AMU_KG
    expected = analytic_oracle(mass)
    recipe = {"schema_version": 3, "frame_id": FRAME_ID,
              "assembly": {"component_ids": ["orthogonal_accelerator"]},
              "clock": {"basis": "experiment_relative", "unit": "s"}, "constants": dict(CONSTANTS),
              "gas_environment": GasEnvironment("vacuum").to_dict(), "field_source": field.to_dict(),
              "particle_tracer": "scipy_dop853",
              "species": [{"species_id": "ion", "species_kind": "ion", "mass_kg": mass,
                           "charge_state": 1, "charge_c": ELEMENTARY_CHARGE_C}],
              "initial_states": [{"particle_id": 41, "species_id": "ion", "position_m": [0.0, 0.0, 0.001],
                                  "velocity_m_s": [0.0, 0.0, 0.0], "time_s": 0.0, "mass_kg": mass,
                                  "charge_state": 1, "charge_c": ELEMENTARY_CHARGE_C, "weight": 1.0,
                                  "parent_particle_id": None, "lineage_status": "unavailable_initial_snapshot"}],
              "numerics": {"end_time_s": expected["total"] * 1.01, "rtol": 1e-11,
                           "position_atol_m": 1e-13, "velocity_atol_m_s": 1e-7,
                           "max_step_s": expected["total"] / 500.0, "sample_count": 101},
              "surfaces": [
                  {"surface_id": "grid1", "component_id": "orthogonal_accelerator", "electrode_id": None,
                   "axis": 2, "position_m": 0.004, "kind": "observation"},
                  {"surface_id": "exit", "component_id": "orthogonal_accelerator", "electrode_id": None,
                   "axis": 2, "position_m": 0.010, "kind": "observation"},
                  {"surface_id": "detector", "component_id": "orthogonal_accelerator", "electrode_id": None,
                   "axis": 2, "position_m": 0.012, "kind": "detector"}],
              "recording": {"trajectory": "sampled"}}
    return field, recipe, expected


class IdealFieldTracingTests(unittest.TestCase):
    def test_public_provider_drives_dop853_and_matches_independent_oracle(self) -> None:
        field, recipe, expected = case()
        result = trace_particles(recipe, field_provider=field)
        self.assertEqual(result.execution_status, "succeeded")
        terminal = result.terminal_states[0]
        self.assertEqual(terminal["particle_id"], 41)
        self.assertEqual(terminal["physical_outcome"], "detected")
        self.assertEqual(terminal["stop_reason"], "normal")
        self.assertAlmostEqual(terminal["time_s"], expected["total"], delta=2e-10)
        self.assertAlmostEqual(terminal["velocity_m_s"][2], expected["velocity_2"], delta=2e-4)
        self.assertEqual([row["surface_id"] for row in result.events], ["grid1", "exit", "detector"])
        self.assertAlmostEqual(result.events[0]["time_s"], expected["time_1"], delta=2e-10)
        self.assertAlmostEqual(result.events[1]["time_s"], expected["time_1"] + expected["time_2"], delta=2e-10)
        np.testing.assert_allclose(terminal["position_m"], [0.0, 0.0, 0.012], atol=1e-12, rtol=0)
        without_injection = trace_particles(recipe)
        self.assertEqual(without_injection.terminal_states, [terminal])

    def test_boundaries_outside_field_and_source_mismatch_are_explicit(self) -> None:
        field, recipe, _ = case()
        for z, expected in ((0.001, 12500.0), (0.003999, 12500.0),
                            (0.004, 50.0 / 6.0 * 1000.0), (0.010, 0.0), (0.012, 0.0)):
            with self.subTest(z=z):
                electric, magnetic = field.sample(np.array([0.0, 0.0, z]), 0.0)
                self.assertAlmostEqual(electric[2], expected, delta=1e-9)
                np.testing.assert_array_equal(magnetic, [0.0, 0.0, 0.0])
        other = two_zone_ideal_field(repeller_v=101.0, intermediate_v=50.0, exit_v=0.0,
                                     gap_1_mm=4.0, gap_2_mm=6.0, release_position_mm=1.0)
        with self.assertRaisesRegex(ValueError, "injected FieldProvider differs"):
            preflight(recipe, field_provider=other)
        invalid = copy.deepcopy(recipe)
        invalid["field_source"]["regions"] = []
        with self.assertRaisesRegex(ValueError, "regions"):
            preflight(invalid)

    def test_capability_view_comes_from_the_same_real_preflight(self) -> None:
        _, recipe, _ = case()
        result = capability_api.capabilities(dict(schema_version=1, operation="trace_reference",
                                                  arguments=dict(recipe=recipe)))
        self.assertEqual(result["contract_status"], "accepted", result)
        view = result["component_views"][0]
        self.assertEqual((view["component_id"], view["variant_id"], view["model_id"]),
                         ("orthogonal_accelerator", "two_zone", MODEL_ID))
        self.assertEqual(result["combination"]["field_source"], "piecewise_uniform")
        self.assertEqual(result["combination"]["particle_tracer"], "scipy_dop853")
        self.assertEqual(result["environment_status"], "not_supplied")
        self.assertEqual(result["native_qualification"], "not_granted")


if __name__ == "__main__":
    unittest.main()
