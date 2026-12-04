"""Preserve OA-MR scalar admission while using its existing neutral owner."""
from __future__ import annotations

import unittest

from msplatform.analysis import oa_mr_trial
from msplatform.components.multi_reflection_tof.operating_authority import finite
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value


class OaMrNumericBoundaryTests(unittest.TestCase):
    def test_analysis_uses_the_unique_neutral_scalar_and_preserves_values(self):
        self.assertIs(oa_mr_trial._finite, finite_source_value)
        for value in (0, -3, 5, 0., -3.25, 1e100):
            with self.subTest(value=value):
                actual = oa_mr_trial._finite(value, "recorded source time")
                self.assertEqual(actual, finite(value, "recorded source time"))
                self.assertIs(type(actual), float)

    def test_invalid_scalar_retains_exact_exception_and_diagnostic(self):
        class OtherInt(int):
            pass
        for value in (True, False, None, "1", [], {}, OtherInt(1), float("nan"),
                      float("inf"), -float("inf")):
            with self.subTest(value=value):
                for function in (finite, oa_mr_trial._finite):
                    with self.assertRaises(ModelContractError) as caught:
                        function(value, "recorded source time")
                    self.assertIs(type(caught.exception), ModelContractError)
                    self.assertEqual(str(caught.exception), "recorded source time must be finite")
        for function in (finite, oa_mr_trial._finite):
            with self.assertRaises(OverflowError):
                function(10**400, "recorded source time")
