"""Preserve OA-MR scalar admission while using its existing neutral owner."""
from __future__ import annotations

import unittest

from msplatform.assembly.models import oa_mr_flight, oa_mr_observations
from msplatform.components.multi_reflection_tof.operating_authority import finite, vector
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value, finite_source_vector


class OaMrNumericBoundaryTests(unittest.TestCase):
    def test_assembly_analysis_uses_the_unique_neutral_scalar_and_preserves_values(self):
        self.assertIs(oa_mr_observations._finite, finite_source_value)
        self.assertIs(oa_mr_flight._finite, finite_source_value)
        self.assertIs(finite, finite_source_value)
        for value in (0, -3, 5, 0., -3.25, 1e100):
            with self.subTest(value=value):
                actual = oa_mr_observations._finite(value, "recorded source time")
                self.assertEqual(actual, finite(value, "recorded source time"))
                self.assertIs(type(actual), float)

    def test_invalid_scalar_retains_exact_exception_and_diagnostic(self):
        class OtherInt(int):
            pass
        for value in (True, False, None, "1", [], {}, OtherInt(1), float("nan"),
                      float("inf"), -float("inf")):
            with self.subTest(value=value):
                for function in (finite, oa_mr_observations._finite):
                    with self.assertRaises(ModelContractError) as caught:
                        function(value, "recorded source time")
                    self.assertIs(type(caught.exception), ModelContractError)
                    self.assertEqual(str(caught.exception), "recorded source time must be finite")
        for function in (finite, oa_mr_observations._finite):
            with self.assertRaises(OverflowError):
                function(10**400, "recorded source time")

    def test_numeric_vector_keeps_list_shape_and_error_contract(self):
        for function in (oa_mr_flight._vector, oa_mr_observations._vector, vector):
            self.assertIs(function, finite_source_vector)
            result = function([2, -3.25, 0], 3, "recorded position")
            self.assertEqual(result, [2.0, -3.25, 0.0])
            self.assertTrue(all(type(value) is float for value in result))
            self.assertEqual(function([1], None, "voltages"), [1.0])
            for value, count, reason in (
                ((1, 2, 3), 3, "must contain 3 values"),
                ([], None, "must contain at least one value"),
                ([1, 2], 3, "must contain 3 values"),
                ([1, True, 3], 3, "must be finite"),
                ([1, float("nan"), 3], 3, "must be finite"),
            ):
                with self.subTest(value=value, count=count), self.assertRaises(ModelContractError) as caught:
                    function(value, count, "recorded position")
                self.assertEqual(str(caught.exception), f"recorded position {reason}")
