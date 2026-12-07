"""Tests for reduction of explicitly bound paired field derivatives."""

from __future__ import annotations

import copy
import unittest

from msplatform.assembly.models.oa_tof.real_field_sensitivity import (
    STATE_NAMES,
    evaluate_paired_field_sensitivity,
)


def _observations() -> dict[str, object]:
    return {
        "schema_version": 1,
        "role": "oa_paired_field_observations",
        "source_state": {"path": "source.parquet", "exists": True, "bytes": 1, "sha256": "C" * 64},
        "cohort_salt": "declared", "reference_particle_id": 1, "recorded_instrument_time_us": 1.0,
        "state_units": ["mm", "mm", "mm", "m/s", "m/s", "m/s"],
        "source_id": "s1_terminal_octupole",
        "pool_sha256": "A" * 64,
        "state_names": ["x_mm", "y_mm", "z_mm", "vx_m_per_s", "vy_m_per_s", "vz_m_per_s"],
        "state_steps": [0.1, 0.2, 0.5, 10.0, 20.0, 50.0],
        "numerics": {"path": "numerics.json", "exists": True, "bytes": 1, "sha256": "B" * 64},
        "alternatives": [
            {"field_evidence": {"path": "field.json", "exists": True, "bytes": 1, "sha256": "D" * 64}, "alternative_id": "baseline", "plus_arrival_time_us": [10.2, 10.4, 11.5, 12.0, 14.0, 16.0], "minus_arrival_time_us": [9.8, 9.6, 10.5, 8.0, 6.0, 4.0]},
            {"field_evidence": {"path": "field.json", "exists": True, "bytes": 1, "sha256": "D" * 64}, "alternative_id": "shape_a", "plus_arrival_time_us": [10.1, 10.2, 10.5, 11.0, 12.0, 13.0], "minus_arrival_time_us": [9.9, 9.8, 9.5, 9.0, 8.0, 7.0]},
        ],
    }


class PairedFieldSensitivityTests(unittest.TestCase):
    def test_retired_wire_and_missing_direct_evidence_refuse(self):
        invalid = copy.deepcopy(_observations())
        invalid.pop("schema_version")
        invalid["role"] = "oatof_paper1_real_field_central_difference_observations"
        with self.assertRaisesRegex(ValueError, "current version"):
            evaluate_paired_field_sensitivity(invalid)
        for field in ("numerics", "source_state"):
            invalid = copy.deepcopy(_observations())
            invalid[field].pop("sha256")
            with self.assertRaisesRegex(ValueError, "complete existing file record"):
                evaluate_paired_field_sensitivity(invalid)
        invalid = copy.deepcopy(_observations())
        invalid["alternatives"][0]["field_evidence"].pop("sha256")
        with self.assertRaisesRegex(ValueError, "complete existing file record"):
            evaluate_paired_field_sensitivity(invalid)

    def test_reduces_paired_derivatives_without_detector_metrics(self) -> None:
        receipt = evaluate_paired_field_sensitivity(_observations())
        self.assertEqual(receipt["method"], "paired_central_difference_real_field_v2")
        self.assertEqual(len(receipt["alternatives"][0]["time_gradient_us_per_state"]), 6)
        for actual, expected in zip(receipt["alternatives"][0]["time_gradient_us_per_state"], [2.0, 2.0, 1.0, 0.2, 0.2, 0.12]):
            self.assertAlmostEqual(actual, expected)
        self.assertNotIn("fwhm", receipt)
        self.assertNotIn("role", receipt)
        self.assertEqual(len(receipt["finite_difference_observations_sha256"]), 64)

    def test_pair_order_units_and_identity_are_preserved(self) -> None:
        import hashlib
        import json
        observations = _observations()
        original = copy.deepcopy(observations)
        receipt = evaluate_paired_field_sensitivity(observations)
        self.assertEqual(observations, original)
        self.assertEqual(tuple(receipt["state_names"]), STATE_NAMES)
        self.assertEqual([x["alternative_id"] for x in receipt["alternatives"]], ["baseline", "shape_a"])
        self.assertEqual(receipt["numerics"], observations["numerics"])
        self.assertEqual(receipt["finite_difference_observations_sha256"], hashlib.sha256(
            json.dumps(observations, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest().upper())
        shifted = copy.deepcopy(observations)
        for row in shifted["alternatives"]:
            row["plus_arrival_time_us"], row["minus_arrival_time_us"] = (
                row["minus_arrival_time_us"], row["plus_arrival_time_us"]
            )
        reverse = evaluate_paired_field_sensitivity(shifted)
        for before, after in zip(receipt["alternatives"], reverse["alternatives"], strict=True):
            self.assertEqual(after["time_gradient_us_per_state"], [-x for x in before["time_gradient_us_per_state"]])

    def test_invalid_steps_values_or_detector_fields_refuse(self) -> None:
        for key, value in (("state_steps", [0.0] * 6), ("state_steps", [float("nan")] * 6)):
            invalid = copy.deepcopy(_observations())
            invalid[key] = value
            with self.assertRaisesRegex(ValueError, "positive and finite"):
                evaluate_paired_field_sensitivity(invalid)
        invalid = copy.deepcopy(_observations())
        invalid["alternatives"][0]["plus_arrival_time_us"][2] = float("inf")
        with self.assertRaisesRegex(ValueError, "finite"):
            evaluate_paired_field_sensitivity(invalid)
        invalid = copy.deepcopy(_observations())
        invalid["fwhm"] = 1.0
        with self.assertRaisesRegex(ValueError, "fields or current version differ"):
            evaluate_paired_field_sensitivity(invalid)

    def test_old_module_has_no_alias(self) -> None:
        from importlib import import_module

        with self.assertRaises(ModuleNotFoundError) as missing:
            import_module("msplatform.workflows.oa_tof_design.paper1_j2_real_field_sensitivity")
        self.assertEqual(missing.exception.name, "msplatform.workflows")

    def test_rejects_mismatched_state_or_duplicate_alternative(self) -> None:
        invalid = copy.deepcopy(_observations())
        invalid["state_names"][0] = "z_mm"
        with self.assertRaisesRegex(ValueError, "state order"):
            evaluate_paired_field_sensitivity(invalid)
        invalid = copy.deepcopy(_observations())
        invalid["alternatives"][1]["alternative_id"] = "baseline"
        with self.assertRaisesRegex(ValueError, "unique"):
            evaluate_paired_field_sensitivity(invalid)


if __name__ == "__main__":
    unittest.main()
